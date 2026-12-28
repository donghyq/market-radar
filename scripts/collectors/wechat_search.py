"""Search public WeChat subscription metadata and keep its provenance distinct from direct reads."""
from collections import Counter
from datetime import timedelta
from email.utils import parsedate_to_datetime
import json
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET

import radar_cli
from collection_audit import decode_response, error_code, pause_source, source_paused
from collectors.institution_http import AccessPaused, client
from collectors.public_feeds import article_status, wechat_links
from collectors.wechat_quality import article_rules, assessment, excluded_title, select_excerpt
from evidence.record_identity import signal_origin
from signal_time import MARKET_TIMEZONE, market_now


PROVIDERS = {
    "xlab": "https://wechat2rss.xlab.app/feed/",
    "bestblogs": "https://wechat2rss.bestblogs.dev/feed/",
}
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


def read_index(url):
    return decode_response(client.fetch(url, follow_redirects=False), limit=10 * 1024 * 1024)


def index_url(account):
    if not re.fullmatch("[0-9a-f]{40}", account["feed"]):
        raise ValueError("无效订阅编号")
    provider = PROVIDERS.get(account.get("provider", "xlab"))
    if not provider:
        raise ValueError("未知公开订阅站点")
    return provider + account["feed"] + ".xml"


def subscription_queries(root, config):
    """Team watch terms are matched locally, without sending them to a search provider."""
    watch = root / "config/watch_keywords.json"
    shared = json.loads(watch.read_text(encoding="utf-8")) if watch.is_file() else {}
    return [*config.get("wechat", []), *shared.get("wechat_queries", [])]


def search_terms(queries):
    """Compile literal terms. English identifiers may touch Chinese text, but not other tokens."""
    patterns = {}
    for _, query in queries:
        parts = unicodedata.normalize("NFKC", query).casefold().split()
        if not parts:
            continue
        patterns[query] = [
            re.compile((r"(?<![a-z0-9])" if re.match("[a-z0-9]", word) else "") + re.escape(word)
                       + (r"(?![a-z0-9])" if re.search("[a-z0-9]$", word) else ""))
            for word in dict.fromkeys(parts)]
    return patterns


def best_match(patterns, title, description):
    """Prefer matches in the title, then the more specific query. Require all search terms."""
    head, body = (unicodedata.normalize("NFKC", text).casefold() for text in (title, description))
    matches = []
    for query, terms in patterns.items():
        if all(term.search(head) or term.search(body) for term in terms):
            matches.append((sum(bool(term.search(head)) for term in terms), len(terms), len(query), query))
    return max(matches)[-1] if matches else ""


def index_items(raw, account):
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("不支持带实体定义的订阅")
    channel = ET.fromstring(raw).find("channel")
    if (channel is None or channel.findtext("title") != account["name"]
            or channel.findtext("link") != index_url(account)):
        raise ValueError("订阅账号不符")
    return channel.findall("item")


def account_link(link, biz):
    parsed = urlsplit(link)
    if parsed.scheme != "https" or parsed.netloc != "mp.weixin.qq.com" or parsed.path != "/s":
        raise ValueError("不是公众号文章地址")
    urls = list(wechat_links(link))
    if len(urls) != 1 or parse_qs(urlsplit(urls[0]).query).get("__biz") != [biz]:
        raise ValueError("公众号文章标识不符")
    return urls[0]


def parse_item(item, account):
    url = account_link((item.findtext("link") or "").strip(), account["biz"])
    title = radar_cli.strip_html(item.findtext("title") or "")
    published = parsedate_to_datetime(item.findtext("pubDate") or "")
    if not title or not published.tzinfo:
        raise ValueError("缺少标题或带时区的发布时间")
    # The provider's first paragraph carries the article's Beijing publication minute.
    # Never use channel build times or the time the RSS was fetched.
    heading = (item.findtext(CONTENT) or "")[:512].partition("</p>")[0]
    minute = re.search(r"<span\b[^>]*>\s*(\d{4}-\d\d-\d\d \d\d:\d\d)\s*</span>", heading)
    if not minute or minute[1] != published.astimezone(MARKET_TIMEZONE).strftime("%Y-%m-%d %H:%M"):
        raise ValueError("正文标注时间与订阅时间不一致")
    description = radar_cli.strip_html(item.findtext("description") or "")[:200]
    return url, title, description, published


def matching_excerpt(item, title, summary, patterns):
    html = (item.findtext(CONTENT) or "").partition("</p>")[2]
    return select_excerpt(html, title, summary, lambda passage: best_match(patterns, title, passage))


def article_text(item, title, body, patterns, *, url=None):
    query = best_match(patterns, title, body)
    excerpt, extra_query = matching_excerpt(item, title, body, patterns)
    if excerpt and (len(body) < 32 or body == title or (extra_query and not query)):
        selected = excerpt, query or extra_query, True
    elif excerpt and not query:
        selected = body[:72] + " … " + excerpt, query, True
    else:
        selected = body, query, False
    # Only try a second passage when the description or first passage is too weak.
    rules = article_rules()
    if (not url or excluded_title(title) or rules["generic"].search(body)
            or not assessment(title, selected[0], url, query=selected[1], excerpt=selected[2])[0]):
        return selected
    html = (item.findtext(CONTENT) or "").partition("</p>")[2]
    passage, term = select_excerpt(html, title, body, lambda text: best_match(patterns, title, text),
                                  author_url=url)
    if passage and not rules["archive_exclude"].search(passage):
        return passage, term, True
    return selected


def strengthen_excerpt(conn, item, url, title, summary, existing):
    """Keep the original summary and add one independent, verifiable usage detail at most once."""
    ident, old, tier = existing
    if old and not assessment(title, old, url, excerpt=True)[0]:
        return False
    html = (item.findtext(CONTENT) or "").partition("</p>")[2]
    passage, _ = select_excerpt(html, title, summary, author_url=url)
    if not passage or passage in old:
        return False
    combined = old + " … " + passage if old else passage
    if len(combined) > 200 or assessment(title, combined, url, excerpt=True)[0]:
        return False
    prefix = "历史回补" if tier == "公众号历史索引" else "公开订阅"
    with conn:
        result = conn.execute("UPDATE raw_signals SET content=?, metric_secondary=? "
                              "WHERE id=? AND source_url=? AND content=?",
                              (combined, prefix + " · 正文摘录", ident, url, old))
    return bool(result.rowcount)


def search_account(conn, items, account, patterns, now, report):
    # A historical record can only gain an excerpt from its own verified subscription.
    history = {(origin, title, stamp): (ident, old, tier)
               for ident, origin, title, stamp, old, tier in conn.execute(
        "SELECT id, origin_key, title, source_published_at, content, source_tier FROM raw_signals "
        "WHERE channel='微信公众号' AND source_tier IN ('公众号历史索引','公众号公开订阅') AND author_or_app=? "
        "AND published_time_source='wechat_rss_pubdate'", (account["name"],))}
    candidates = []
    counts, hits = Counter(), Counter()
    for item in items:
        try:
            url, title, body, published = parse_item(item, account)
        except (ValueError, TypeError, OverflowError):
            counts["invalid"] += 1
            continue
        key = (signal_origin("微信公众号", url), title, published.isoformat())
        in_window = now - timedelta(hours=72) <= published <= now
        stored = history.get(key)
        if (stored and published <= now and not excluded_title(title)
                and not article_rules()["generic"].search(body)
                and strengthen_excerpt(conn, item, url, title, body, stored)):
            counts["history_enriched" if stored[2] == "公众号历史索引" else "enriched"] += 1
            counts["already_collected" if in_window else "outside_window"] += 1
            continue
        if not in_window or (stored and stored[2] == "公众号历史索引"):
            counts["already_collected" if in_window else "outside_window"] += 1
            if (published <= now and stored and not stored[1] and stored[2] == "公众号历史索引" and not excluded_title(title)
                    and not article_rules()["generic"].search(body)):
                excerpt, query = matching_excerpt(item, title, body, patterns)
                if excerpt and not assessment(title, excerpt, url, query=query, excerpt=True)[0]:
                    with conn:
                        updated = conn.execute("UPDATE raw_signals SET content=?, metric_secondary=? "
                                               "WHERE id=? AND content=''",
                                               (excerpt, "历史回补 · 正文摘录", history.pop(key)[0]))
                    counts["history_enriched"] += updated.rowcount
            continue
        if excluded_title(title) or article_rules()["generic"].search(body):
            counts["irrelevant"] += 1
            continue
        body, query, excerpt = article_text(item, title, body, patterns, url=url)
        if query:
            hits[query] += 1
        candidates.append((url, title, body, published, query, excerpt))
    # Prefer complete headlines. The shared title check also sees previous daily windows.
    candidates.sort(key=lambda row: (len(row[1]), row[3]), reverse=True)
    for url, title, body, published, query, excerpt in candidates:
        origin = signal_origin("微信公众号", url)
        existing = conn.execute("SELECT id, title, content, published_time_source, author_or_app, source_published_at, source_tier "
                                "FROM raw_signals "
                                "WHERE origin_key=?", (origin,)).fetchone()
        if existing:
            ident, old_title, old_body, kind, name, old_stamp, tier = existing
            if (excerpt and tier == "公众号公开订阅" and kind == "wechat_rss_pubdate"
                    and old_title == title and name == account["name"]
                    and published.isoformat() == old_stamp
                    and not assessment(title, body, url, query=query, excerpt=True)[0]
                    and (old_body == title or len(old_body) < 32) and old_body != body
                    and len(body) > len(old_body if old_body != title else "")):
                with conn:
                    conn.execute("UPDATE raw_signals SET content=?,metric_secondary=? WHERE id=?",
                                 (body, "公开订阅 · 正文摘录", ident))
                counts["enriched"] += 1
            counts["already_collected"] += 1
            continue
        status = article_status(conn, "微信公众号", url, title, body, published, now,
                                account=account["name"], query=query, excerpt=excerpt)
        if status == "new_signals" and excerpt:
            counts["with_excerpt"] += 1
        counts[status] += 1
    report.update(status="read" if items else "empty", parsed=len(items),
                  in_window=len(items) - counts["invalid"] - counts["outside_window"],
                  query_hits=dict(hits), **counts)
    if items and counts["invalid"] == len(items):
        report["status"] = "parse_error"


def collect_subscriptions(conn, accounts, queries, *, fetch=read_index):
    """Search every eligible item in the assigned public indexes, including manual runs."""
    now = market_now()
    patterns = search_terms(queries)
    targets = []
    paused, checked = set(), set()
    for account in accounts:
        provider = account.get("provider", "xlab")
        if provider in paused:
            continue
        report = dict(account=account["name"], provider=provider)
        targets.append(report)
        try:
            url = index_url(account)
            source = "微信公众号订阅-" + provider
            if provider not in checked:
                checked.add(provider)
                if source_paused(radar_cli.BASE_WORKSPACE, source, check_backoff=True):
                    raise AccessPaused(source)
            raw = fetch(url)
            head = raw[:8192]
            if (not re.search(r"<rss\b", head, re.I)
                    and re.search(r"captcha|安全验证|访问过于频繁|人机验证|verify you are human", head, re.I)):
                pause_source(radar_cli.BASE_WORKSPACE, source, "restricted", retry_seconds=86400)
                paused.add(provider)
                report["status"] = "restricted"
                continue
            items = index_items(raw, account)
            search_account(conn, items, account, patterns, now, report)
        except AccessPaused:
            report["status"] = "cooldown"
            paused.add(provider)
        except (ValueError, OSError, ET.ParseError) as exc:
            report["status"] = error_code(exc)
            if getattr(exc, "code", None) in (401, 403, 429, 503):
                paused.add(provider)
    totals = {key: sum(t.get(key, 0) for t in targets) for key in (
        "parsed", "invalid", "outside_window", "in_window", "irrelevant", "duplicate_title", "duplicate_passage",
        "insufficient_detail", "no_action", "already_collected", "enriched", "history_enriched", "with_excerpt", "new_signals")}
    return dict(targets=targets, assigned=len(accounts), deferred=len(accounts) - len(targets),
                requests=sum(t["status"] != "cooldown" for t in targets),
                successful_requests=sum(t["status"] in ("read", "empty") for t in targets),
                queries=len(patterns), review_rows_added=0, **totals)
