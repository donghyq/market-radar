"""Collect public software-help discussions from the Appinn forum."""

import json
import time
from datetime import datetime, timedelta
from html.parser import HTMLParser

import radar_cli
from collection_audit import decode_response, error_code, pause_source, source_paused
from collectors.institution_http import AccessPaused, client, retry_delay
from evidence_rules import default_rules
from signal_time import market_now, newest_results, source_time
from evidence.user_comments import save_comment


BASE_URL = "https://meta.appinn.net"
CHANNEL = "小众软件论坛"
ASK_PATH = "/c/wen-ti-qiu-zhu/7/l/latest.json"
SECTIONS = {7: ("公开求助", "问题求助"), 10: ("新工具发现", "发现频道"), 6: ("公开讨论", "讨论分享")}


class PostText(HTMLParser):
    """Convert Discourse HTML to plain text while marking quoted material."""

    blocks = {"aside", "blockquote", "br", "div", "h1", "h2", "h3", "li", "p", "pre"}

    def __init__(self):
        super().__init__()
        self.quote_depth = 0
        self.asides = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.blocks:
            self.parts.append("\n")
        if tag == "blockquote":
            self.quote_depth += 1
        if tag == "aside":
            quoted = "quote" in (dict(attrs).get("class") or "").split()
            self.asides.append(quoted)
            self.quote_depth += quoted

    def handle_endtag(self, tag):
        if tag == "blockquote":
            self.quote_depth = max(0, self.quote_depth - 1)
        if tag == "aside" and self.asides:
            self.quote_depth -= self.asides.pop()
        if tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.quote_depth:
            self.parts.extend(f"\n> {line.strip()}\n" for line in data.splitlines() if line.strip())
        else:
            self.parts.append(data)

    def text(self):
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def post_text(html):
    parser = PostText()
    parser.feed(html or "")
    parser.close()
    return parser.text()


def normalize_topic(payload, *, reply_limit=None):
    topic_id = str(payload.get("id") or "")
    posts = (payload.get("post_stream") or {}).get("posts") or []
    root = next((post for post in posts if post.get("post_number") == 1), None)
    title = (payload.get("title") or "").strip()
    if not topic_id.isdigit() or not root or not title or root.get("hidden") or root.get("deleted_at"):
        raise ValueError("missing public topic or opening post")

    parent_url = f"{BASE_URL}/t/topic/{topic_id}"
    topic = {
        "id": f"appinn:{topic_id}", "channel": CHANNEL, "title": title, "content": post_text(root.get("cooked")),
        "thread_id": topic_id, "source_url": parent_url, "author_or_app": root.get("username") or "",
        "author_id": str(root.get("user_id") or ""), "source_published_at": root.get("created_at") or "",
    }
    reply_ids = {post.get("post_number"): str(post.get("id") or "") for post in posts}
    replies = []
    for post in posts:
        if reply_limit is not None and len(replies) >= reply_limit:
            break
        number = post.get("post_number")
        comment_id = reply_ids.get(number)
        if type(number) is not int or number <= 1 or not comment_id or post.get("hidden") or post.get("deleted_at"):
            continue
        if post.get("post_type", 1) != 1:
            continue
        content = post_text(post.get("cooked"))
        if content:
            parent_number = post.get("reply_to_post_number")
            replies.append({
                "channel": CHANNEL, "comment_id": comment_id, "thread_id": topic_id,
                "parent_url": parent_url, "source_url": f"{parent_url}/{number}", "content": content,
                "author_or_app": post.get("username") or "", "author_id": str(post.get("user_id") or ""),
                "reply_to_id": reply_ids.get(parent_number, "") if parent_number != 1 else "",
                "commented_at": post.get("created_at") or "", "comment_time_source": "appinn_post_created",
                "source_updated_at": post.get("updated_at") or "",
            })
    return topic, replies


def fetch_json(path):
    raw = client.fetch(BASE_URL + path, headers={"Accept": "application/json"}, follow_redirects=False)
    return json.loads(decode_response(raw, limit=4 * 1024 * 1024))


def collect_appinn(conn, *, limit=4, review_sample=None, daily=False, audit=None, root=None):
    def refused(exc):
        if isinstance(exc, AccessPaused):
            return True
        if getattr(exc, "code", None) not in (401, 403, 429):
            return False
        if daily and root is not None:
            header = (getattr(exc, "headers", None) or {}).get("Retry-After")
            seconds = retry_delay(header, time.time()) if header else (6 if exc.code == 429 else 24) * 3600
            pause_source(root, CHANNEL, error_code(exc), retry_seconds=seconds)
        return True

    if daily and root is not None and source_paused(root, CHANNEL, check_backoff=True):
        if audit is not None:
            audit.append(dict(status="cooldown"))
        return 0, 0
    try:
        payload = fetch_json(ASK_PATH)
        topics = payload["topic_list"]["topics"]
        if not isinstance(topics, list):
            raise ValueError("expected a public topic list")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        if audit is not None:
            audit.append(dict(status="cooldown" if isinstance(exc, AccessPaused) else error_code(exc)))
        refused(exc)
        print(f"[WARN] 小众软件论坛列表采集跳过: {exc}")
        return 0, 0

    def candidates(rows):
        return [(topic, source_time(topic.get("created_at") or "")[0]) for topic in rows
                if isinstance(topic, dict) and not topic.get("pinned")]
    if audit is not None:
        list_report = dict(status="read" if topics else "empty", parsed=len(topics))
        audit.append(list_report)
    added_topics = added_replies = 0
    ranked = newest_results(candidates(topics), len(topics))
    if daily:
        known = {url: stamp for url, stamp in conn.execute(
            "SELECT source_url, observed_at FROM raw_signals WHERE channel=?", (CHANNEL,))}
        # SQLite returns the commented_at belonging to the row with the latest instant.
        last_reply = {url: datetime.fromisoformat(stamp) for url, stamp, _ in conn.execute(
            "SELECT parent_url, commented_at, MAX(julianday(commented_at)) FROM raw_comments "
            "WHERE channel=? AND comment_time_precision='timestamp' GROUP BY parent_url", (CHANNEL,))}
        # The latest list also includes very old bumped topics. Keep new posts and
        # already known threads with recent replies ahead of historical backfill.
        now = market_now()
        lower = now - timedelta(hours=72)
        def priority(pair):
            item, created = pair
            url = f"{BASE_URL}/t/topic/{item.get('id')}"
            saved = url in known
            if not saved and source_time(created)[1] == "timestamp" and lower <= datetime.fromisoformat(created) <= now:
                return 0
            if not saved:
                return 2
            last, precision = source_time(item.get("last_posted_at") or "")
            observed, prior_precision = source_time(known[url])
            if precision == "timestamp":
                latest = datetime.fromisoformat(last)
                if (not lower <= latest <= now or item.get("posts_count") == 1
                        or (prior_precision == "timestamp" and latest <= datetime.fromisoformat(observed))
                        or (url in last_reply and latest <= last_reply[url])):
                    return 2
                return 1
            return 2 if item.get("posts_count") == 1 else 1

        if sum(priority(pair) == 0 for pair in ranked) < limit:
            try:
                recent = fetch_json("/latest.json")["topic_list"]["topics"]
                if not isinstance(recent, list):
                    raise ValueError("expected a public topic list")
                seen = {item.get("id") for item, _ in ranked}
                extra = [pair for pair in candidates(recent) if pair[0].get("id") not in seen
                         and pair[0].get("category_id") in SECTIONS]
                ranked.extend(newest_results(extra, len(extra)))
                if audit is not None:
                    audit.append(dict(status="read" if recent else "empty", target="latest", parsed=len(extra)))
            except (OSError, KeyError, TypeError, ValueError) as exc:
                if audit is not None:
                    audit.append(dict(status="cooldown" if isinstance(exc, AccessPaused) else error_code(exc), target="latest"))
                if refused(exc):
                    return 0, 0
        def rank(pair):
            title = pair[0].get("title") or ""
            match = default_rules().evaluate({"channel": CHANNEL, "title": title})
            return priority(pair), not match["counts_as_demand"]

        ranked.sort(key=rank)
        ranked = [pair for pair in ranked if priority(pair) < 2]
        if audit is not None:
            list_report["eligible_details"] = len(ranked)
    # Bound the detail pages across both lists to avoid exhausting the shared host limit.
    for item, _ in ranked[:min(limit, 4)]:
        topic_id = str(item.get("id") or "")
        if not topic_id.isdigit():
            continue
        try:
            payload = fetch_json(f"/t/topic/{topic_id}.json")
            if review_sample is None:
                topic, replies = normalize_topic(payload)
            else:
                topic, replies = normalize_topic(payload, reply_limit=None)
                replies = review_sample(replies)
            category, query = SECTIONS.get(item.get("category_id"), SECTIONS[7])
            with conn:
                added = radar_cli.insert_signal(
                    conn, CHANNEL, "公开论坛", category, query, topic["title"], topic["content"],
                    topic["author_or_app"], f"{max(0, (item.get('posts_count') or 1) - 1)} 条回复", "", "",
                    topic["source_url"], source_published_at=topic["source_published_at"],
                    published_time_source="appinn_topic_created",
                )
                saved = sum(save_comment(conn, reply, refresh=True) for reply in replies)
            added_topics += int(added)
            added_replies += saved
            if audit is not None:
                audit.append(dict(status="read", target=topic_id, new_signals=int(added), comments=saved))
        except (OSError, TypeError, ValueError, AttributeError) as exc:
            if audit is not None:
                audit.append(dict(status="cooldown" if isinstance(exc, AccessPaused) else error_code(exc), target=topic_id))
            print(f"[WARN] 小众软件论坛主题采集跳过 ({topic_id}): {exc}")
            if refused(exc):
                break
    return added_topics, added_replies
