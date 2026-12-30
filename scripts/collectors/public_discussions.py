"""Public, recent software needs from Ask HN, Stack Overflow and GitHub Issues."""
import datetime as dt
import json
import os
import re
from time import monotonic
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import radar_cli
from collection_audit import error_code, decode_response, source_paused
from evidence_rules import default_rules
from evidence.user_comments import save_comment
from collectors.github_issue_comments import collect_issue_comments
from signal_time import market_now, source_time, epoch_time

TOPICS = ("productivity", "workflow", "automation", "note taking", "desktop", "accessibility")


def fetch_json(url):
    headers = {"User-Agent": "MarketRadar/0.3.6"}
    req = Request(url, headers=headers)
    if url.startswith("https://api.github.com/") and os.getenv("GITHUB_TOKEN"):
        req.add_unredirected_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
    with urlopen(req, timeout=10) as response:
        return json.loads(decode_response(response.read(4_000_001), limit=4_000_000))


def stack_questions(fetch, start, report, *, pages=1):
    # Each result needs only one monitored tag. Stop pagination on backoff or quota exhaustion.
    tags = default_rules().stack_tags
    rows = {}
    report["requests"] = 0
    for page in range(1, pages + 1):
        params = dict(site="stackoverflow", pagesize=100, page=page, sort="creation",
                      order="desc", fromdate=int(start.timestamp()))
        report["requests"] += 1
        try:
            payload = fetch("https://api.stackexchange.com/2.3/questions?" + urlencode(params))
            items = payload.get("items")
            if not isinstance(items, list):
                raise ValueError("Stack Overflow 返回格式异常")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            report["status"] = error_code(exc)
            break
        report["successful_requests"] += 1
        before = len(rows)
        for row in items:
            if not isinstance(row, dict) or row.get("closed_date") or not tags.intersection(row.get("tags") or []):
                continue
            rows[row.get("question_id") or row.get("link")] = dict(
                created_at=epoch_time(row.get("creation_date")), title=row.get("title"), link=row.get("link"),
                author=(row.get("owner") or {}).get("display_name", ""),
                story_text=" · ".join(row["tags"]), num_comments=row.get("answer_count", 0))
        if payload.get("backoff") or payload.get("quota_remaining") == 0:
            report["backoff"] = payload.get("backoff", 0)
            break
        if not items or not payload.get("has_more") or (before and len(rows) == before):
            break
    return list(rows.values())


def hn_replies(conn, parent, sample, fetch):
    story = parent.rsplit("=", 1)[-1]
    url = "https://hn.algolia.com/api/v1/search_by_date?" + urlencode(
        dict(tags="comment,story_" + story, hitsPerPage=40))
    rows = []
    for hit in fetch(url)["hits"]:
        ident = str(hit.get("objectID", ""))
        text = radar_cli.strip_html(hit.get("comment_text") or "")
        if not ident.isdigit() or not text or str(hit.get("story_id")) != story:
            continue
        rows.append(dict(channel="Hacker News", comment_id=ident, parent_url=parent, thread_id=story,
                         source_url=f"https://news.ycombinator.com/item?id={ident}", content=text,
                         author_or_app=hit.get("author") or "", commented_at=hit.get("created_at") or "",
                         comment_time_source="hn_comment_created"))
    with conn:
        return sum(save_comment(conn, row) for row in sample(rows))


def collect_discussions(conn, gaps, sample, *, fetch=fetch_json):
    now = market_now()
    start = now - dt.timedelta(hours=72)
    slot = now.date().toordinal()*3 + (0 if now.hour < 13 else 1 if now.hour < 17 else 2)
    result = {}
    for platform in sorted(("Hacker News", "GitHub", "Stack Overflow"), key=lambda s: -gaps[s]):
        started = monotonic()
        github = platform == "GitHub"
        if github and source_paused(radar_cli.BASE_WORKSPACE, "GitHub"):
            result[platform] = dict(requests=0, successful_requests=0, new_signals=0, review_rows_added=0,
                                    status="cooldown", seconds=0)
            continue
        stack = platform == "Stack Overflow"
        term = TOPICS[slot % len(TOPICS)]
        if github:
            params = dict(q=f'is:issue is:open is:public label:enhancement "{term}" in:title,body created:>={start.date()}',
                          sort="comments", order="desc", per_page=40)
            url = "https://api.github.com/search/issues?" + urlencode(params)
        else:
            params = dict(tags="ask_hn", numericFilters=f"created_at_i>={int(start.timestamp())}", hitsPerPage=80)
            url = "https://hn.algolia.com/api/v1/search_by_date?" + urlencode(params)
        report = result[platform] = dict(requests=1, successful_requests=0, new_signals=0, review_rows_added=0,
                                         eligible=0, already_collected=0)
        try:
            if stack:
                rows = stack_questions(fetch, start, report, pages=3 if gaps[platform] else 1)
            else:
                rows = fetch(url)["items" if github else "hits"]
                report["successful_requests"] = 1
            if not isinstance(rows, list):
                raise ValueError("invalid results")
            report["parsed"] = len(rows)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report["status"] = error_code(exc)
            report["seconds"] = round(monotonic() - started, 2)
            continue
        threads = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            published, precision = source_time(row.get("created_at"))
            if precision != "timestamp" or not start <= dt.datetime.fromisoformat(published) <= now:
                continue
            title = radar_cli.strip_html(row.get("title") or "")
            body = radar_cli.strip_html(row.get("body" if github else "story_text") or "")
            if not title or (not github and not stack and not default_rules().discovery["discussion"].search(title + " " + body[:300])):
                continue
            if stack:
                link = row.get("link") or ""
                if not re.fullmatch(r"https://stackoverflow\.com/questions/\d+/[^?#]+", link):
                    continue
                author = row["author"]
                comments = 0
            elif github:
                if "pull_request" in row or (row.get("user") or {}).get("type") == "Bot":
                    continue
                link = row.get("html_url") or ""
                if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/issues/\d+", link):
                    continue
                author = (row.get("user") or {}).get("login", "")
                comments = row.get("comments") or 0
            else:
                if not str(row.get("objectID", "")).isdigit():
                    continue
                link = "https://news.ycombinator.com/item?id=" + str(row["objectID"])
                author = row.get("author") or ""
                comments = row.get("num_comments") or 0
            report["eligible"] += 1
            added = radar_cli.insert_signal(
                conn, "GitHub Issues" if github else platform, "公开讨论", "公开求助",
                term if github else "办公自动化" if stack else "Ask HN", title, body or title, author,
                f"{row['num_comments']} 条回答" if stack else f"{comments} 条讨论", "", "",
                link, source_published_at=published, published_time_source=(
                    "github_issue_created" if github else "stack_question_created" if stack else "hn_created"))
            report["new_signals"] += int(added)
            report["already_collected"] += int(not added)
            if comments:
                threads.append((not added, link))
        conn.commit()
        report.setdefault("status", "read" if report["new_signals"] else "duplicate" if report["eligible"] else "empty")
        for _, link in sorted(threads, key=lambda row: row[0])[:8]:
            try:
                if github:
                    report["review_rows_added"] += collect_issue_comments(
                        conn, link, user_agent=radar_cli.USER_AGENT, review_sample=sample("GitHub"))
                else:
                    report["review_rows_added"] += hn_replies(conn, link, sample("Hacker News"), fetch)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                report["comment_error"] = error_code(exc)
                break
        report["seconds"] = round(monotonic() - started, 2)
    return result
