"""Fill verified historical WeChat titles from a publisher's open Markdown archive."""
from datetime import datetime
from html import escape
import json
import re

from collection_audit import error_code
from collectors.institution_http import AccessPaused
from collectors.wechat_quality import article_rules, excluded_title, passage_used, select_excerpt


def original(link, biz):
    from collectors.wechat_directory import SHORT_LINK
    from collectors.wechat_search import account_link
    return link if SHORT_LINK.fullmatch(link) else account_link(link, biz)


def candidates(conn, account, spec, raw, today):
    # IDs and filenames in an external index must never choose an arbitrary request path.
    known = {(link, title, day): (ident, content) for ident, link, title, day, content in conn.execute(
        "SELECT id,source_url,title,source_published_at,content FROM raw_signals "
        "WHERE channel='微信公众号' AND author_or_app=? AND source_tier='公众号历史索引' "
        "AND published_time_source='wechat_author_date'", (account,))}
    matches = {}
    for row in json.loads(raw):
        try:
            archive_id = row["id"]
            if not isinstance(archive_id, str) or not re.fullmatch(r"[0-9]{12}", archive_id):
                continue
            day = datetime.strptime(archive_id, "%Y%m%d%H%M").date()
            if day > today or day.isoformat() != row["date"]:
                continue
            path = f"articles/{day.year}/{day}-{archive_id[-4:]}.md"
            if path != row["article_path"]:
                continue
            key = (original(row["source_url"], spec["biz"]), row["title"], row["date"])
            if key in known and not excluded_title(row["title"]):
                ident, content = known[key]
                matches[ident] = (archive_id, path, key, ident, bool(content))
        except (ValueError, AttributeError, TypeError, KeyError):
            continue
    return sorted(matches.values(), reverse=True)


def excerpt(markdown, account, spec, archive_id, key):
    url, title, day = key
    raw = markdown.replace("\r\n", "\n")
    metadata, sep, body = raw[4:].partition("\n---\n")
    if not raw.startswith("---\n") or not sep or len(metadata) > 4096:
        return ""
    fields = {}
    for line in metadata.splitlines():
        name, _, value = line.partition(": ")
        if name in fields:
            return ""
        fields[name] = json.loads(value)
    if (fields.get("status") != "published" or fields.get("archive_id") != archive_id
            or fields.get("account") != account or fields.get("title") != title or fields.get("date") != day
            or original(fields.get("source_url", ""), spec["biz"]) != url):
        return ""
    return markdown_excerpt(body, title, url)


def markdown_paragraphs(body):
    """Keep soft wraps within prose. Never bridge blocks, links or fenced code."""
    lines, fence = [], ""
    for line in body[:100_000].splitlines():
        text = line.strip()
        marker = re.match(r"^(?:\x60{3,}|~{3,})", text)
        if fence:
            if text.rstrip(fence[0]) == "" and len(text) >= len(fence):
                fence = ""
            continue
        if marker:
            fence = marker[0]
        skip = (marker or not text or line.startswith(("    ", "\t"))
                or text.startswith(("#", ">", "!", "|", "["))
                or re.search(r"https?://|[<>\x60]|\]\(", text, re.I))
        if skip or re.match(r"^(?:[-+*]|\d+[.)、])\s+", text):
            if lines:
                yield " ".join(lines)
                lines.clear()
            if skip:
                continue
        lines.append(text)
        if line.endswith(("  ", "\\")):
            yield " ".join(lines)
            lines.clear()
    if lines:
        yield " ".join(lines)


def markdown_excerpt(body, title, url):
    rules = article_rules()
    paragraphs = []
    for paragraph in markdown_paragraphs(body):
        text = " ".join(paragraph.replace("**", "").split())
        if (len(text) > 1600 or rules["author_exclude"].search(text)
                or rules["archive_exclude"].search(text)):
            continue
        paragraphs.append(escape(text))
    passage, _ = select_excerpt("\n".join(paragraphs), title, "", author_url=url)
    return passage


def enrich(conn, account, spec, raw, now, fetch, *, batch_size=8):
    rows = [row for row in candidates(conn, account, spec, raw, now.date()) if not row[-1]]
    report = dict(requests=0, read=0, history_enriched=0, rejected=0)
    if not rows:
        return report
    # Rotate unresolved entries so failed attempts cannot consume every subsequent window.
    start = now.date().toordinal() % ((len(rows) + batch_size - 1) // batch_size) * batch_size
    for archive_id, path, key, ident, _ in rows[start:start + batch_size]:
        try:
            report["requests"] += 1
            raw_article = fetch(f"https://raw.githubusercontent.com/{spec['repo']}/main/{path}")
            report["read"] += 1
            passage = excerpt(raw_article, account, spec, archive_id, key)
        except AccessPaused:
            report["requests"] -= 1
            report["status"] = "cooldown"
            break
        except OSError as exc:
            report["status"] = error_code(exc)
            break
        except (ValueError, TypeError, AttributeError):
            passage = ""
        if not passage or passage_used(conn, ident, passage):
            report["rejected"] += 1
            continue
        with conn:
            updated = conn.execute(
                "UPDATE raw_signals SET content=?,metric_secondary='历史回补 · 作者公开摘录' "
                "WHERE id=? AND source_url=? AND title=? AND source_published_at=? AND content=''",
                (passage, ident, *key))
        report["history_enriched"] += updated.rowcount
    return report
