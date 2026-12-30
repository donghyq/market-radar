"""Discover timestamped software articles and independently verify public WeChat originals."""

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import radar_cli
from collection_audit import decode_response, error_code, pause_source, source_paused
from collectors.feed_registry import COMMUNITIES, FEEDS
from collectors import forum_feedback, wechat_directory, wechat_quality
from evidence.record_identity import signal_origin
from collectors.institution_http import AccessPaused, client
from collectors.v2ex_comments import CHANNEL as V2EX_CHANNEL
from evidence_rules import default_rules
from rules.classification import default_classifier
from signal_time import epoch_time, market_now, source_day

# Keep the identity of the publisher independent of the discovery entry point.
V2EX_TABS = ("tech", "qna", "creative")
WECHAT = re.compile(r"""https://mp\.weixin\.qq\.com/s/[\w-]{10,80}(?=[?"'&<>\s#]|$)""", re.ASCII)


WECHAT_QUERY = re.compile(r"""https://mp\.weixin\.qq\.com/s\?[^<>"'\s#]{1,1024}""")
WECHAT_FIELDS = {"__biz": r"[\w+/=-]{4,100}", "mid": r"\d{1,20}", "idx": r"\d{1,4}", "sn": r"[a-fA-F0-9]{32}"}


def wechat_links(content):
    """Keep public article identifiers only. Never forward copied session or tracking parameters."""
    raw = html.unescape(content)
    yield from WECHAT.findall(raw)
    for match in WECHAT_QUERY.finditer(raw):
        query = parse_qs(urlsplit(match[0]).query, keep_blank_values=True)
        if all(len(query.get(key, [])) == 1 and re.fullmatch(pattern, query[key][0], re.ASCII)
               for key, pattern in WECHAT_FIELDS.items()):
            yield "https://mp.weixin.qq.com/s?" + urlencode({k: query[k][0] for k in WECHAT_FIELDS})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_public(url):
    limit = 4_000_000
    if urlsplit(url).hostname == "mp.weixin.qq.com":
        raw = client.fetch(url, follow_redirects=False)
        return decode_response(raw, limit=12 * 1024 * 1024)[:1_000_000]
    request = Request(url, headers={"User-Agent": radar_cli.USER_AGENT})
    with build_opener(NoRedirect).open(request, timeout=10) as response:
        return decode_response(response.read(limit + 1), limit=limit)


class ArticleMeta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "meta" and data.get("property") in ("og:title", "og:description"):
            self.fields[data["property"]] = data.get("content", "")


def wechat_article(page):
    if any(marker in page[:20000] for marker in ("环境异常", "访问过于频繁", "wappoc_appmsgcaptcha", "请输入验证码")):
        raise PermissionError("restricted")
    meta = ArticleMeta()
    meta.feed(page.partition("</head>")[0])
    stamp = re.search(r"""\b(?:create_timestamp|create_time)\s*[:=]\s*['"](\d{10})['"]""", page)
    title = meta.fields.get("og:title")
    if not title or not stamp or not (published := epoch_time(stamp[1])):
        raise ValueError("公众号原文缺少标题或发布时间")
    return title, meta.fields.get("og:description", ""), datetime.fromisoformat(published)


def article_status(conn, name, url, title, body, published, now, *, account="", query="", excerpt=False,
                   via=""):
    if not title or not published.tzinfo:
        return "invalid"
    if not now - timedelta(hours=72) <= published <= now:
        return "outside_window"
    body = body[:600]
    if name == wechat_quality.CHANNEL:
        origin = signal_origin(name, url)
        if not origin or next(wechat_links(url), None) != url:
            return "invalid"
        if conn.execute("SELECT 1 FROM raw_signals WHERE origin_key=?", (origin,)).fetchone():
            return "already_collected"
        rejected, category = wechat_quality.assessment(title, body, url, query=query, excerpt=excerpt)
        if rejected:
            return rejected
        if duplicate := wechat_quality.duplicate_reason(conn, title, account, body):
            return duplicate
        metric = wechat_quality.METRIC
        if via == "search":
            tier, secondary, source = "公众号公开检索", "搜索摘要", "sogou_article_time"
        elif via == "original" or not account:
            tier, source = "公开文章", "wechat_create_time"
            secondary = "原文摘录" if excerpt else "原文摘要"
        else:
            tier, source = "公众号公开订阅", "wechat_rss_pubdate"
            secondary = "公开订阅 · 正文摘录" if excerpt else "公开订阅索引"
    else:
        rules = default_rules()
        text = f"{title}\n{body[:200]}"
        if rules.discovery["article_exclude"].search(text) or not (query or excerpt or rules.discovery["article"].search(text)):
            return "irrelevant"
        record = dict(channel=name, title=title, content=body, source_url=url)
        classifier = default_classifier()
        topic, _ = classifier.category(record)
        evidence = rules.evaluate(record)
        if topic == "unclassified" or evidence["is_noise"] or evidence["evidence_status"] == "unverified":
            return "irrelevant"
        category = classifier.topic_labels[topic]
        metric, tier, secondary, source = "公开软件资讯", "公开文章", "", "rss_pubdate"
    with conn:
        added = radar_cli.insert_signal(
            conn, name, tier, category, query or "公开软件动态", title, body or title, account, metric,
            secondary, "", url, source_published_at=published.isoformat(), published_time_source=source,
        )
    return "new_signals" if added else "already_collected"


def community_status(conn, name, url, title, body, section, published, now):
    if not title or not published.tzinfo:
        return "invalid"
    if not now - timedelta(hours=72) <= published <= now:
        return "outside_window"
    rules = default_rules()
    title, body = forum_feedback.public_text(title), forum_feedback.public_text(body)[:950]
    if rules.discovery["community_exclude"].search(section) or rules.discovery["community_promotion"].search(
            title + " " + body):
        return "irrelevant"
    record = dict(channel=name, title=title, content=body, source_url=url, source_tier="公开产品社区")
    if not rules.evaluate(record)["counts_as_demand"]:
        return "irrelevant"
    topic = default_classifier().topic_labels[COMMUNITIES[name][1]]
    with conn:
        added = radar_cli.insert_signal(
            conn, name, record["source_tier"], topic, section, title, body or title, "", "", "", "", url,
            source_published_at=published.isoformat(), published_time_source="forum_rss_pubdate")
    return "new_signals" if added else "already_collected"


def read_feed(conn, name, raw, now, originals, report):
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("不支持带实体定义的 RSS")
    feed_url, path = FEEDS[name]
    host = urlsplit(feed_url).netloc
    channel = ET.fromstring(raw).find("./channel")
    if channel is None:
        raise ValueError("没有 RSS 频道")
    items = channel.findall("./item")
    report.update(parsed=len(items), status="read" if items else "empty", successful_requests=1)
    for item in items:
        try:
            link = urlsplit((item.findtext("link") or "").strip())
            if link.scheme != "https" or link.netloc != host or not re.fullmatch(path, link.path):
                raise ValueError("非本站文章")
            url = urlunsplit(("https", host, link.path, "", ""))
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            title = radar_cli.strip_html(item.findtext("title") or "")
            content = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or item.findtext("description") or ""
            if published.tzinfo and now - timedelta(hours=72) <= published <= now:
                originals.update(wechat_links(content))
            body = radar_cli.strip_html(content)
            if name in COMMUNITIES:
                section = (item.findtext("category") or "").strip()
                status = community_status(conn, name, url, title, body, section, published, now)
            else:
                status = article_status(conn, name, url, title, body, published, now)
        except (ValueError, TypeError, OverflowError):
            status = "invalid"
        report[status] = report.get(status, 0) + 1
    if items and report.get("invalid") == len(items):
        report.update(status="parse_error", successful_requests=0)


def read_v2ex(conn, raw, now, originals, report):
    """Atom feeds include bumped threads. Only the original publication counts."""
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("不支持带实体定义的 Atom")
    tree = ET.fromstring(raw)
    if tree.tag != "{http://www.w3.org/2005/Atom}feed":
        raise ValueError("没有 Atom 频道")
    entries = tree.findall("{*}entry")
    report.update(parsed=len(entries), status="read" if entries else "empty", successful_requests=1)
    for item in entries:
        link = item.find("{*}link[@rel='alternate']")
        url = (link.get("href") if link is not None else "") or ""
        match = re.fullmatch(r"https://www\.v2ex\.com/t/(\d+)(?:#reply\d+)?", url)
        title = radar_cli.strip_html(item.findtext("{*}title") or "")
        try:
            stamp = datetime.fromisoformat(item.findtext("{*}published") or "")
        except ValueError:
            stamp = None
        if not match or not title or not stamp or not stamp.tzinfo:
            status = "invalid"
        elif not now - timedelta(hours=72) <= stamp <= now:
            status = "outside_window"
        else:
            url = "https://www.v2ex.com/t/" + match[1]
            body = item.findtext("{*}content") or ""
            originals.update(wechat_links(body))
            text = radar_cli.strip_html(body)[:500]
            evidence = default_rules().evaluate(dict(channel=V2EX_CHANNEL, title=title, content=text, source_url=url))
            if not evidence["counts_as_demand"]:
                status = "irrelevant"
            else:
                with conn:
                    added = radar_cli.insert_signal(
                        conn, V2EX_CHANNEL, "公开讨论", "独立开发与新工具发现", "V2EX Atom", title, text or title,
                        item.findtext("{*}author/{*}name") or "", "", "", "", url,
                        source_published_at=stamp.isoformat(), published_time_source="v2ex_atom_published")
                status = "new_signals" if added else "already_collected"
        report[status] = report.get(status, 0) + 1
    if entries and report.get("invalid") == len(entries):
        report.update(status="parse_error", successful_requests=0)


def historical_originals(conn, slot, limit):
    """Rotate across publishers, using only canonical links from dated archive entries."""
    if limit <= 0:
        return {}
    rows = conn.execute("""
        SELECT source_url, id, title, source_published_at FROM raw_signals
        WHERE channel='微信公众号' AND source_tier='公众号历史索引' AND content=''
          AND published_time_source IN ('wechat_archive_pubdate','wechat_rss_pubdate','wechat_author_date')
        ORDER BY ROW_NUMBER() OVER (PARTITION BY author_or_app ORDER BY id), author_or_app, id
    """).fetchall()
    # Shift the first two positions on each pass so busy windows still visit every title.
    width = min(limit, len(rows))
    cycle = max(1, (len(rows) + limit - 1) // limit)
    offset = (slot % cycle * width + slot // cycle * 2) % max(1, len(rows))
    selected = {}
    for url, ident, title, stamp in rows[offset:] + rows[:offset]:
        if next(wechat_links(url), "") == url and not wechat_quality.excluded_title(title):
            selected[url] = (ident, title, stamp)
            if len(selected) >= limit:
                break
    return selected


def restore_original(conn, item, url, page, title, published, *, summary=""):
    ident, indexed, stamp = item
    if wechat_quality.title_key(indexed) != wechat_quality.title_key(title):
        return "title_mismatch"
    if not source_day(stamp) or source_day(stamp) != source_day(published.isoformat()):
        return "date_mismatch"
    if (next(wechat_links(url), None) != url or wechat_quality.excluded_title(title)
            or wechat_quality.article_rules()["generic"].search(summary)):
        return "irrelevant"
    # Prefer visible original text. Short descriptions from the very same page
    # may qualify independently, but are always identified as summaries.
    passage, _ = wechat_quality.select_excerpt(page, title, "", original=True, author_url=url)
    if not passage:
        passage, _ = wechat_quality.select_excerpt(page, title, "", original=True)
    reason = "insufficient_detail"
    if passage:
        reason, _ = wechat_quality.assessment(title, passage, url, excerpt=True)
    kind = "原文摘录"
    if reason:
        if not summary or len(summary) > 200:
            return reason
        reason, _ = wechat_quality.assessment(title, summary, url)
        if reason:
            return reason
        passage, kind = summary, "原文摘要"
    if wechat_quality.passage_used(conn, ident, passage):
        return "duplicate_passage"
    with conn:
        result = conn.execute(
            "UPDATE raw_signals SET content=?, metric_secondary=? "
            "WHERE id=? AND source_url=? AND title=? AND source_published_at=? AND content='' "
            "AND channel=? AND source_tier='公众号历史索引'",
            (passage, "历史回补 · " + kind, ident, url, indexed, stamp, wechat_quality.CHANNEL))
    return "history_enriched" if result.rowcount else "already_collected"


def collect_public_feeds(conn, feeds, gaps, *, fetch=fetch_public, v2ex_tabs=(), directories=None,
                         forum_replies=False, originals=None, feeds_only=False, directory_result=None):
    now, result = market_now(), {}
    originals = set() if originals is None else originals
    for name in sorted(feeds, key=lambda key: -gaps.get(key, 0)):
        url, _ = FEEDS[name]
        report = result[name] = dict(requests=1, successful_requests=0, new_signals=0, review_rows_added=0)
        try:
            if name in COMMUNITIES and forum_replies:
                if source_paused(radar_cli.BASE_WORKSPACE, name, check_backoff=True):
                    report.update(status="cooldown", requests=0)
                    continue
                if fetch is fetch_public:
                    raw = decode_response(client.fetch(url, follow_redirects=False), limit=4_000_000)
                else:
                    raw = fetch(url)
                read_feed(conn, name, raw, now, originals, report)
                if report.get("status") == "read":
                    forum_feedback.collect(conn, radar_cli.BASE_WORKSPACE, name, now, report)
            else:
                read_feed(conn, name, fetch(url), now, originals, report)
        except AccessPaused:
            report.update(requests=0, status="cooldown")
        except (OSError, ValueError, ET.ParseError) as exc:
            report["status"] = error_code(exc)
            if name in COMMUNITIES and forum_replies and getattr(exc, "code", None) in (401, 403, 429):
                pause_source(radar_cli.BASE_WORKSPACE, name, report["status"], retry_seconds=86400)
    if feeds_only:
        return result
    for tab in v2ex_tabs:
        started = monotonic()
        if tab not in V2EX_TABS:
            raise ValueError("未知的 V2EX 订阅源")
        report = result["V2EX " + tab] = dict(requests=1, successful_requests=0, new_signals=0, review_rows_added=0)
        try:
            read_v2ex(conn, fetch(f"https://www.v2ex.com/feed/tab/{tab}.xml"), now, originals, report)
        except (OSError, ValueError, ET.ParseError) as exc:
            report["status"] = error_code(exc)
            if getattr(exc, "code", None) in (401, 403, 429):
                break
        finally:
            report["seconds"] = round(monotonic() - started, 2)
    queue = {}
    root = radar_cli.BASE_WORKSPACE
    if directory_result is not None:
        queue, result["微信公众号目录"] = directory_result
    elif directories is not None:
        started = monotonic()
        queue, result["微信公众号目录"] = wechat_directory.collect(root, directories, now, conn=conn)
        result["微信公众号目录"]["seconds"] = round(monotonic() - started, 2)
    slot = now.date().toordinal() * 3 + int(now.hour >= 13) + int(now.hour >= 17)
    history = historical_originals(conn, slot, 10) if directories else {}
    if queue or history or (originals and gaps.get("微信公众号")):
        started = monotonic()
        report = result["微信公众号原文"] = dict(requests=0, successful_requests=0, new_signals=0,
                                              review_rows_added=0, targets=[])
        report["discovered"] = len(originals | queue.keys())
        for url in originals | queue.keys():
            if conn.execute("SELECT 1 FROM raw_signals WHERE source_url=?", (url,)).fetchone():
                queue.pop(url, None)
                originals.discard(url)
        urls = sorted(originals - queue.keys())
        report["already_collected"] = report["discovered"] - len(urls) - len(queue)
        start = slot * 4 % max(1, len(urls))
        priority = wechat_directory.prioritize(queue, urls[start:] + urls[:start])
        # New articles first. Use spare positions for older links, at most 30 checks
        # across the three daily windows and subject to the shared host budget.
        priority = priority[:8 if queue else 4]
        supplemental = list(history)[:10 - len(priority)]
        priority.extend(supplemental)
        report["history_candidates"] = len(supplemental)
        if priority and source_paused(root, "微信公众号原文", check_backoff=True):
            report["status"] = "cooldown"
            priority = []
        for url in priority:
            report["requests"] += 1
            try:
                page = fetch(url)
                title, body, published = wechat_article(page)
                hint = queue.pop(url, None)
                if url in history:
                    status = restore_original(conn, history[url], url, page, title, published, summary=body)
                elif hint and not wechat_directory.same_title(title, hint["title"]):
                    status = "title_mismatch"
                elif hint and hint.get("day") and hint["day"] != source_day(published.isoformat()):
                    status = "date_mismatch"
                else:
                    account = hint["account"] if hint else ""
                    status = article_status(conn, "微信公众号", url, title, body, published, now,
                                            account=account, via="original")
                    if ((status in ("insufficient_detail", "no_action") or (status == "irrelevant" and not body))
                            and not wechat_quality.excluded_title(title)
                            and not wechat_quality.article_rules()["generic"].search(body)):
                        excerpt, _ = wechat_quality.select_excerpt(page, title, body, original=True)
                        if excerpt:
                            status = article_status(conn, "微信公众号", url, title, excerpt, published, now,
                                                    account=account, via="original", excerpt=True)
                            if status == "new_signals":
                                report["with_excerpt"] = report.get("with_excerpt", 0) + 1
                report[status] = report.get(status, 0) + 1
                report["successful_requests"] += 1
                report["targets"].append(dict(status="read", result=status, published_at=published.isoformat()))
            except AccessPaused:
                report["requests"] -= 1
                report["status"] = "cooldown"
                break
            except (OSError, ValueError) as exc:
                code = getattr(exc, "code", None)
                if code in (404, 410) or isinstance(exc, ValueError):
                    queue.pop(url, None)
                redirect = getattr(exc, "headers", None) or {}
                restricted = isinstance(exc, PermissionError) or "captcha" in redirect.get("Location", "").lower()
                reason = "restricted" if restricted else error_code(exc)
                report["targets"].append(dict(status=reason))
                if restricted or code in (401, 403, 429):
                    pause_source(root, "微信公众号原文", reason, retry_seconds=86400)
                    break
        report["seconds"] = round(monotonic() - started, 2)
    if directories is not None:
        wechat_directory.save_queue(root, queue, result["微信公众号目录"], now)
    return result
