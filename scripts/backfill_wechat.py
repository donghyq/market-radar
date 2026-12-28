"""Offline WeChat history backfill. Never request originals or charge the live collection window."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import radar_cli
from collab_utils import atomic_text, dump_db_to_jsonl, sync_db_from_jsonl
from collection_audit import write_collection_coverage
from collectors import wechat_markdown, wechat_search as wx
from collectors.consumer_sources import consumer_queries
from collectors.public_feeds import WECHAT, wechat_links
from collectors.wechat_quality import CHANNEL, METRIC, assessment, passage_key, title_key, truncated, verified_ids
from evidence.record_identity import signal_origin
from signal_time import MARKET_TIMEZONE, market_now, observed_now, source_day


ROOT = Path(__file__).resolve().parents[1]
TIER = "公众号历史索引"


@dataclass(frozen=True)
class Article:
    name: str
    url: str
    title: str
    stamp: str
    source: str
    body: str = ""
    query: str = ""
    excerpt: bool = False


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def clean_title(title):
    return re.sub(r"[\u200b\ufeff]", "", radar_cli.strip_html(title)).strip()


def subscriptions(folder, accounts, patterns, rejected):
    for account in accounts:
        path = folder / (account["feed"] + ".xml")
        if not path.is_file():
            continue
        raw = path.read_text(encoding="utf-8")
        for item in wx.index_items(raw, account):
            try:
                url, title, summary, published = wx.parse_item(item, account)
            except (ValueError, TypeError, OverflowError):
                rejected["invalid"] += 1
                continue
            if wx.excluded_title(title) or wx.article_rules()["generic"].search(summary):
                rejected["excluded_subscription"] += 1
                continue
            body, query, excerpt = wx.article_text(item, title, summary, patterns, url=url)
            yield Article(account["name"], url, clean_title(title), published.isoformat(), "wechat_rss_pubdate",
                          "" if body == title else body, query, excerpt)


def archive_items(path, config, rejected):
    """Only read configured RSS members. A batch may contain multiple idx values under one mid."""
    revision = config["w_rss_revision"]
    batches = defaultdict(set)
    rows = []
    with ZipFile(path) as archive:
        if archive.comment.decode("ascii") != revision:
            raise ValueError("W-RSS 快照版本不符")
        for name, biz in config["w_rss_accounts"].items():
            member = archive.getinfo(f"mp_rss-{revision}/rss/{name}")
            if member.file_size > 10 * 1024 * 1024:
                raise ValueError("订阅文件过大")
            raw = archive.read(member).decode("utf-8-sig")
            if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
                raise ValueError("不支持带实体定义的订阅")
            channel = ET.fromstring(raw).find("channel")
            if (channel is None or channel.findtext("title") != name or
                    channel.findtext("link", "").rstrip("/") != "https://github.com/Aceysx/mp_rss"):
                raise ValueError("历史订阅账号不符")
            for item in channel.findall("item"):
                try:
                    url = wx.account_link(item.findtext("link", "").strip(), biz)
                    stamp = parsedate_to_datetime(item.findtext("pubDate", ""))
                    dc_date = item.findtext("{http://purl.org/dc/elements/1.1/}date")
                    if not stamp.tzinfo or (dc_date and datetime.fromisoformat(dc_date) != stamp):
                        raise ValueError("无效的订阅时间")
                except (ValueError, TypeError, OverflowError):
                    rejected["invalid"] += 1
                    continue
                batches[stamp].add(signal_origin(CHANNEL, url).rsplit(":", 1)[0])
                rows.append((stamp, name, url, item.findtext("title", "")))
    for stamp, name, url, title in rows:
        if len(batches[stamp]) > 1:
            rejected["ambiguous_batch_time"] += 1
            continue
        yield Article(name, url, clean_title(title), stamp.isoformat(), "wechat_archive_pubdate")


def author_items(path, account, rejected):
    # The publisher's dated index includes short links without a biz field. Pin the entire index.
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != account["sha256"]:
        raise ValueError("作者文章目录校验失败")
    for row in json.loads(data):
        try:
            url = row["source_url"]
            if not WECHAT.fullmatch(url):
                url = wx.account_link(url, account["biz"])
            day = date.fromisoformat(row["date"])
            title = clean_title(row["title"])
        except (KeyError, TypeError, ValueError):
            rejected["invalid"] += 1
            continue
        yield Article(account["name"], url, title, day.isoformat(), "wechat_author_date")


def history(folder, config, rejected):
    watch = consumer_queries()
    patterns = wx.search_terms(wx.subscription_queries(ROOT, watch))
    yield from subscriptions(folder / "feeds", watch["wechat_accounts"], patterns, rejected)
    for spec in config.get("markdown_archives", []):
        directory = folder / spec["directory"]
        if directory.is_dir():
            for url, title, day, excerpt in wechat_markdown.entries(directory, spec, rejected):
                yield Article(spec["name"], url, title, day, "wechat_markdown_date", excerpt, excerpt=True)
    if (folder / "articles.json").is_file():
        yield from author_items(folder / "articles.json", config["author_index"], rejected)
    if (folder / "source.zip").is_file():
        yield from archive_items(folder / "source.zip", config, rejected)


def candidates(articles, cutoff, rejected):
    for row in articles:
        # For a date-only source, even the end of the day must precede the live window.
        day = source_day(row.stamp)
        if not day or day < "2023-01-01":
            rejected["invalid_or_old"] += 1
            continue
        if len(row.stamp) == 10:
            recent = day >= cutoff.date().isoformat()
        else:
            recent = datetime.fromisoformat(row.stamp) >= cutoff
        if recent:
            rejected["live_or_future"] += 1
            continue
        if not row.body:
            rejected["title_only"] += 1
            continue
        _, category = assessment(row.title, row.body, row.url, query=row.query, excerpt=row.excerpt)
        if not category:
            rejected["irrelevant"] += 1
            continue
        yield row, category


def balanced(rows):
    """Prefer recent publication years, rotating accounts within each year."""
    groups = defaultdict(list)
    for row, category in rows:
        groups[(source_day(row.stamp)[:4], row.name)].append((row, category))
    ranked = []
    for (year, name), items in groups.items():
        items.sort(key=lambda pair: (source_day(pair[0].stamp), pair[0].stamp, pair[0].url), reverse=True)
        for index, pair in enumerate(items):
            ranked.append(((-int(year), index, name), pair))
    for _, pair in sorted(ranked):
        yield pair


def inventory(conn):
    origins, titles, direct_titles, known = set(), set(), set(), set()
    account_titles = defaultdict(set)
    for title, url, noise, author in conn.execute(
            "SELECT title, source_url, is_noise, author_or_app FROM raw_signals WHERE channel=? ORDER BY id",
            (CHANNEL,)):
        origin = signal_origin(CHANNEL, url)
        key = title_key(title)
        if origin:
            known.add(origin)
        if (origin and key and not noise and key not in direct_titles and origin not in origins
                and next(wechat_links(url), None) == url):
            origins.add(origin)
            direct_titles.add(key)
        titles.add(key)
        account_titles[author].add(key)
    return origins, titles, account_titles, known


def qualified_count(conn):
    """Measure the same quality threshold for existing and incoming articles."""
    return len(verified_ids(conn))


def backfill(conn, folder, target=1000):
    if target < 1:
        raise ValueError("目标数量必须大于零")
    origins, titles, account_titles, seen_origins = inventory(conn)
    before = len(origins)
    qualified = qualified_count(conn)
    passages = {passage_key(body) for body, in conn.execute(
        "SELECT content FROM raw_signals WHERE channel=? AND content<>''", (CHANNEL,))}
    rejected, sources, authors, years, formats = (Counter() for _ in range(5))
    config = read_json(ROOT / "config/wechat_history.json")
    stamp = observed_now()
    cutoff = min(market_now(), datetime.fromisoformat(stamp).astimezone(MARKET_TIMEZONE)) - timedelta(hours=72)
    added = []
    if qualified < target:
        items = candidates(history(folder, config, rejected), cutoff, rejected)
        with conn:
            for row, category in balanced(items):
                origin, key = signal_origin(CHANNEL, row.url), title_key(row.title)
                duplicate = (not origin or origin in seen_origins or key in titles
                             or truncated(key, account_titles[row.name]))
                seen_origins.add(origin)
                if duplicate:
                    rejected["duplicate"] += 1
                    continue
                passage = passage_key(row.body)
                if not passage or passage in passages:
                    rejected["duplicate_passage"] += 1
                    continue
                kind = "正文摘录" if row.excerpt else "订阅摘要"
                day = source_day(row.stamp)
                if not radar_cli.insert_signal(
                        conn, CHANNEL, TIER, category, row.query or "公开软件动态", row.title, row.body,
                        row.name, METRIC, "历史回补 · " + kind, "", row.url, published_at=day,
                        source_published_at=row.stamp, published_time_source=row.source, observed_at=stamp):
                    rejected["duplicate"] += 1
                    continue
                origins.add(origin)
                passages.add(passage)
                titles.add(key)
                account_titles[row.name].add(key)
                added.append(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                authors[row.name] += 1
                years[day[:4]] += 1
                sources[row.source] += 1
                formats[kind] += 1
                if qualified + len(added) >= target:
                    break
    return dict(scope="wechat_history", target=target, direct_before=before, direct_after=len(origins),
                count_basis="verified_excerpt",
                counted_before=qualified, counted_after=qualified + len(added),
                history_added=len(added), live_cutoff=cutoff.isoformat(), by_source=sources,
                by_account=authors, by_year=years, by_format=formats, rejected=rejected, signal_ids=added,
                w_rss_revision=config["w_rss_revision"], author_revision=config["author_index"]["revision"])


def save_preview(conn, root, output, report, *, report_name="wechat-history"):
    # Reassessing older rows can regenerate unrelated tags. Preserve all pre-existing records.
    master = Path("data/signals/signals_master.jsonl")
    original = (root / master).read_text(encoding="utf-8").splitlines()
    dump_db_to_jsonl(conn, output)
    saved = (output / master).read_text(encoding="utf-8").splitlines()
    before = [json.loads(line)["id"] for line in original if line.strip()]
    if [json.loads(line)["id"] for line in saved] != before + report["signal_ids"]:
        raise ValueError("主库与预览记录编号不一致")
    with atomic_text(output / master) as stream:
        for line in original + saved[len(before):]:
            stream.write(line + "\n")
    write_collection_coverage(output, report_name, report)


def main():
    parser = argparse.ArgumentParser(description="从公开订阅快照离线回补公众号历史文章，写到独立预览目录")
    parser.add_argument("folder", type=Path, help="包含公开订阅、作者 Markdown 快照或历史索引的目录")
    parser.add_argument("--target", type=int, default=1000)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() == ROOT or not args.folder.is_dir():
        parser.error("请指定有效的快照目录和独立的输出目录")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    radar_cli.init_db(conn)
    sync_db_from_jsonl(conn, ROOT, radar_cli.insert_signal)
    report = backfill(conn, args.folder, args.target)
    if report["history_added"]:
        radar_cli.clean_and_tag_signals(conn)
        if len(inventory(conn)[0]) != report["direct_after"] or qualified_count(conn) != report["counted_after"]:
            raise ValueError("清洗后的有效原文计数不符")
        save_preview(conn, ROOT, args.output, report)
    print(json.dumps({k: v for k, v in report.items() if k not in ("signal_ids", "by_account")}, ensure_ascii=False))
    return int(report["counted_after"] < args.target)


if __name__ == "__main__":
    raise SystemExit(main())
