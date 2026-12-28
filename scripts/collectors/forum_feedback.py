"""Collect public Discourse replies only to RSS topics accepted by the demand rules."""
from datetime import datetime, timedelta
import json
import re
from urllib.parse import urlsplit

from collection_audit import decode_response, error_code, pause_source, source_paused
from collectors.appinn_collector import post_text
from collectors.feed_registry import COMMUNITIES, FEEDS
from collectors.institution_http import AccessPaused, client
from evidence.record_identity import normalized_text
from evidence.user_comments import sample_daily_reviews, save_comment
from evidence_rules import default_rules
from signal_time import source_time


CONTACT = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.I)
SECRET = re.compile(
    r"""(?i)\b(?:api[_-]?key|authorization|password|access[_-]?token)["']?\s*[:=]\s*"""
    r"""(?:bearer\s+)?(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)|\b(?:ghp_|sk-|AKIA)[a-z0-9_-]{20,}""")


def public_text(text):
    return SECRET.sub("[已隐藏凭据字段]", CONTACT.sub("[已隐藏邮箱]", text))


def fetch_topic(url):
    return json.loads(decode_response(client.fetch(url, follow_redirects=False), limit=4_000_000))


def replies(payload, name, parent, ident, title, published):
    # The feed's ID, publication time and title must identify the same visible thread.
    stamp, precision = source_time(payload.get("created_at"))
    expected, resolution = source_time(published)
    if (payload.get("id") != int(ident) or payload.get("visible") is not True
            or payload.get("archetype") != "regular" or payload.get("deleted_at")
            or normalized_text(public_text(payload.get("title") or "")) != normalized_text(title)
            or precision != "timestamp" or resolution != "timestamp"
            # RSS timestamps are rounded down to the second.
            or datetime.fromisoformat(stamp).replace(microsecond=0) != datetime.fromisoformat(expected)):
        raise ValueError("主题与公开订阅不一致")
    posts = payload["post_stream"]["posts"]
    visible = {}
    for post in posts:
        number = post.get("post_number")
        if (post.get("topic_id") != int(ident) or post.get("post_type") != 1
                or post.get("hidden") is not False or post.get("deleted_at") or post.get("user_deleted")
                or type(post.get("id")) is not int or post["id"] <= 0
                or type(number) is not int or number <= 0):
            continue
        if number in visible:
            raise ValueError("重复的楼层")
        visible[number] = post
    if 1 not in visible:
        raise ValueError("缺少公开首帖")
    rules = default_rules()
    result = []
    for number, post in visible.items():
        if number == 1 or source_time(post.get("created_at"))[1] != "timestamp":
            continue
        text = "\n".join(line for line in post_text(post.get("cooked")).splitlines()
                         if not line.startswith(">")).strip()
        text = public_text(text)
        if (len(normalized_text(text)) < 12 or rules.discovery["community_promotion"].search(text)
                or not re.search(r"\w", re.sub(r"https?://\S+", "", text))):
            continue
        reply = post.get("reply_to_post_number")
        row = dict(channel=name, comment_id=str(post["id"]), parent_url=parent,
                   source_url=parent.rstrip("/") + "/" + str(number), content=text,
                   thread_id=ident, author_or_app=post.get("username") or "",
                   reply_to_id=str(visible[reply]["id"]) if reply in visible and reply != 1 else "",
                   commented_at=post["created_at"], comment_time_source="forum_post_created",
                   source_updated_at=post.get("updated_at") or "")
        if not rules.evaluate(row)["is_noise"]:
            result.append(row)
    return result


def collect(conn, root, name, now, report, *, fetch=fetch_topic):
    if source_paused(root, name, check_backoff=True):
        report["reply_status"] = "cooldown"
        return
    host, _ = COMMUNITIES[name]
    topics = conn.execute("""
        SELECT source_url, title, source_published_at FROM raw_signals
        WHERE channel=? AND source_tier='公开产品社区' AND published_time_source='forum_rss_pubdate'
        ORDER BY source_published_at DESC, id DESC
    """, (name,)).fetchall()
    report.update(reply_requests=0, reply_read=0, reply_rejected=0)
    for parent, title, published in topics:
        stamp, precision = source_time(published)
        if precision != "timestamp" or not now - timedelta(hours=72) <= datetime.fromisoformat(stamp) <= now:
            continue
        link = urlsplit(parent)
        if (link.scheme != "https" or link.netloc != host or link.query or link.fragment
                or not re.fullmatch(FEEDS[name][1], link.path)):
            continue
        ident = link.path.rstrip("/").rsplit("/", 1)[1]
        if report["reply_requests"] >= 8:
            break
        try:
            report["reply_requests"] += 1
            payload = fetch(f"https://{host}/t/{ident}.json")
            rows = replies(payload, name, parent, ident, title, published)
            fresh, counts = sample_daily_reviews(conn, rows, as_of=now)
            for key, count in counts.items():
                report[key] = report.get(key, 0) + count
            with conn:
                report["review_rows_added"] += sum(save_comment(conn, row, refresh=True) for row in fresh)
            report["reply_read"] += 1
        except AccessPaused:
            report["reply_requests"] -= 1
            report["reply_status"] = "cooldown"
            break
        except OSError as exc:
            report["reply_status"] = error_code(exc)
            if getattr(exc, "code", None) in (401, 403, 429) or isinstance(exc, PermissionError):
                pause_source(root, name, report["reply_status"], retry_seconds=86400)
            break
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            report["reply_rejected"] += 1
