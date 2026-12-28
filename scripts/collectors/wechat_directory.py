"""Public link-only indexes. A directory update is never an article publication time."""
from datetime import date, datetime, timedelta
import json
import re
import xml.etree.ElementTree as ET

from collection_audit import decode_response, error_code, write_collection_coverage
from collectors.institution_http import AccessPaused, client
from evidence.record_identity import normalized_text
from evidence_rules import default_rules
from collectors import wechat_author
from collectors.wechat_quality import excluded_title


DIRECTORY = "https://decemberpei.cyou/rssbox/wechat-"
SHORT_LINK = re.compile(r"https://mp\.weixin\.qq\.com/s/[\w-]{10,80}", re.ASCII)
QUEUE = "wechat-pending"


def read_index(url):
    return decode_response(client.fetch(url, follow_redirects=False), limit=1024 * 1024)


def links(raw, account):
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("不支持带实体定义的订阅")
    channel = ET.fromstring(raw).find("channel")
    if (channel is None or channel.findtext("title") != "微信公众号-" + account
            or channel.findtext("link") != "https://www.decemberpei.cyou/rssbox/"):
        raise ValueError("目录账号不符")
    found = {}
    for item in channel.findall("item"):
        url = (item.findtext("link") or "").strip().split("?", 1)[0].split("#", 1)[0]
        title = " ".join((item.findtext("title") or "").split())
        if SHORT_LINK.fullmatch(url) and title and len(title) <= 200:
            found[url] = dict(account=account, title=title)
    if not found and channel.find("item") is not None:
        raise ValueError("目录没有有效公众号文章链接")
    return found


def author_links(raw, account, biz, now):
    """Publisher metadata supplies candidates. Original pages must still verify title, time and content."""
    from collectors.wechat_search import account_link

    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("作者目录格式错误")
    found = {}
    for row in rows:
        try:
            day = date.fromisoformat(row["date"])
            if not (now - timedelta(hours=72)).date() <= day <= now.date():
                continue
            title = " ".join(row["title"].split())
            link = row["source_url"]
            if not SHORT_LINK.fullmatch(link):
                link = account_link(link, biz)
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
        if title and len(title) <= 200:
            found[link] = dict(account=account, title=title, day=day.isoformat())
    return found


def valid_link(url):
    from collectors.public_feeds import wechat_links
    return next(wechat_links(url), None) == url


def recent_queue(root, now):
    for offset in range(4):
        path = root / "data/coverage" / (now.date() - timedelta(days=offset)).isoformat() / (QUEUE + ".json")
        if not path.exists():
            continue
        history = json.loads(path.read_text(encoding="utf-8"))
        return {url: row for url, row in history["articles"].items()
                if valid_link(url) and not excluded_title(row["title"])
                and now - timedelta(hours=72) <= datetime.fromisoformat(row["seen"]) <= now
                and (not row.get("day") or row["day"] >= (now - timedelta(hours=72)).date().isoformat())}
    return {}


def collect(root, directories, now, *, fetch=None, conn=None):
    fetch = fetch or read_index
    queue = recent_queue(root, now)
    targets = []
    paused = set()
    for account, slug in directories:
        report = dict(account=account)
        targets.append(report)
        provider = "author" if isinstance(slug, dict) else "rss"
        if provider in paused:
            report["status"] = "cooldown"
            continue
        try:
            if provider == "author":
                repo = slug.get("repo", "")
                if not re.fullmatch(r"[\w-]+/[\w-]+", repo, re.ASCII) or not slug.get("biz"):
                    raise ValueError("无效作者目录")
                raw = fetch(f"https://raw.githubusercontent.com/{repo}/main/metadata/articles.json")
                articles = author_links(raw, account, slug["biz"], now)
                if conn is not None and slug.get("public_markdown") is True:
                    archive = wechat_author.enrich(conn, account, slug, raw, now, fetch)
                    report["archive"] = archive
                    if archive.get("status"):
                        paused.add(provider)
            else:
                if not re.fullmatch("[a-z0-9_-]+", slug):
                    raise ValueError("无效目录")
                articles = links(fetch(DIRECTORY + slug + ".xml"), account)
            rejected = 0
            for url, article in articles.items():
                if excluded_title(article["title"]):
                    rejected += 1
                    continue
                queue.setdefault(url, dict(article, seen=now.isoformat(timespec="seconds")))
            report.update(status="read" if articles else "empty", discovered=len(articles), irrelevant=rejected)
        except AccessPaused:
            report["status"] = "cooldown"
            paused.add(provider)
        except (OSError, ET.ParseError, ValueError) as exc:
            report["status"] = error_code(exc)
            if getattr(exc, "code", None) in (401, 403, 429):
                paused.add(provider)
    report = dict(targets=targets, assigned=len(directories), pending=len(queue),
                  discovered=sum(t.get("discovered", 0) for t in targets),
                  irrelevant=sum(t.get("irrelevant", 0) for t in targets),
                  history_enriched=sum(t.get("archive", {}).get("history_enriched", 0) for t in targets),
                  requests=sum((t["status"] != "cooldown") + t.get("archive", {}).get("requests", 0) for t in targets),
                  successful_requests=sum((t["status"] in ("read", "empty")) + t.get("archive", {}).get("read", 0)
                                          for t in targets),
                  new_signals=0, review_rows_added=0)
    return queue, report


def save_queue(root, queue, report, now):
    report["pending"] = len(queue)
    write_collection_coverage(root, QUEUE, {"articles": queue}, day=now.date())


def prioritize(queue, other):
    """Take the strongest headline from each account first, including other public referrals."""
    patterns = default_rules().discovery
    def score(url):
        text = queue[url]["title"]
        relevant = any(patterns[k].search(text) for k in ("wechat_feature", "wechat_article", "article"))
        return (not relevant, queue[url]["seen"], url)

    by_account = {}
    for url in sorted(queue, key=score):
        by_account.setdefault(queue[url]["account"], []).append(url)
    groups = [*by_account.values(), list(other)]
    return [group[i] for i in range(max(map(len, groups))) for group in groups if i < len(group)]


def same_title(original, indexed):
    def clean(value):
        return re.sub(r"[\W_]+", "", normalized_text(value))
    full, hint = clean(original), clean(indexed)
    return bool(hint) and (full == hint or (len(hint) >= 12 and full.startswith(hint)))
