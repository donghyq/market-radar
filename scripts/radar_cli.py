#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Market Radar CLI (中国互联网真实商机挖掘与AI锐评立项评估引擎)
支持：
1. 线上免反爬真实信号采集：
   - Apple 中国区 App Store 应用和各星级公开评价 RSS
   - Bilibili 真实视频热度、收藏比（Favorites/Play）与高赞评论痛点
   - 搜狗微信公众号真实商业拆解与实战痛点文章检索
2. 本地 inbox/ CSV 报表导入（兼容蝉妈妈、闲鱼、小红书导出表）
3. 硬规则清洗去噪（剔除导流软文、低互动水贴、重复 URL）
4. “AI锐评”五维立项打分（对团队既有想法做诊断改造 + 挖掘高确定性新方向）
5. 导出双击即开的本地交互式 HTML 商机工作台与 CSV 报表
"""

import argparse
import csv
import datetime
import html
import http.cookiejar
import json
import os
import pathlib
import re
import sqlite3
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from urllib.error import HTTPError
from typing import Any, Dict, List, Optional, Tuple

from evidence.evidence_cache import init_evidence_cache, update_signal_assessments
from database_paths import database_path
from evidence.record_identity import appstore_id, duplicate_legacy_review, init_record_identity, normalized_text, signal_origin
from evidence.user_comments import DAILY_REVIEW_WINDOW_HOURS, assess_comments, load_comments, sample_public_reviews, save_comment
from collection_audit import pause_source, source_paused
from signal_time import epoch_time, market_now, market_today, newest_results, observed_now, source_day, source_time

BASE_WORKSPACE = pathlib.Path(__file__).resolve().parent.parent
DB_PATH = BASE_WORKSPACE / "db" / "market.db"
INBOX_DIR = BASE_WORKSPACE / "inbox"
EXPORT_DIR = BASE_WORKSPACE / "exports"
HTML_PATH = BASE_WORKSPACE / "index.html"
APPSTORE_DAILY_REVIEW_PAGES = 6

SSL_CTX = ssl._create_unverified_context()
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_conn(db_path: pathlib.Path = DB_PATH) -> sqlite3.Connection:
    if db_path.name in ("radar.db", "market.db"):
        root = db_path.parent.parent if db_path.parent.name == "db" else db_path.parent
        db_path = database_path(root, "market")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS raw_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel TEXT NOT NULL,
            source_tier TEXT NOT NULL,
            category TEXT NOT NULL,
            query_term TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            author_or_app TEXT DEFAULT '',
            metric_primary TEXT DEFAULT '',
            metric_secondary TEXT DEFAULT '',
            rating_or_price TEXT DEFAULT '',
            source_url TEXT DEFAULT '',
            pain_tags TEXT DEFAULT '',
            is_noise INTEGER DEFAULT 0,
            noise_reason TEXT DEFAULT '',
            collected_at TEXT NOT NULL,
            published_at TEXT DEFAULT '',
            freshness_tier TEXT DEFAULT '30d_active',
            audience_tag TEXT DEFAULT '',
            persona_note TEXT DEFAULT '',
            UNIQUE(channel, title, author_or_app)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS opportunities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            group_type TEXT NOT NULL,
            title TEXT NOT NULL,
            status_badge TEXT NOT NULL,
            one_liner TEXT NOT NULL,
            origin_context TEXT NOT NULL,
            target_buyer TEXT NOT NULL,
            current_workaround TEXT NOT NULL,
            product_form TEXT NOT NULL,
            pricing_model TEXT NOT NULL,
            score_payment INTEGER NOT NULL,
            score_acquisition INTEGER NOT NULL,
            score_delivery INTEGER NOT NULL,
            score_competition INTEGER NOT NULL,
            score_validation INTEGER NOT NULL,
            total_score INTEGER NOT NULL,
            bear_case_risks TEXT NOT NULL,
            pivot_advice TEXT NOT NULL,
            validation_48h_plan TEXT NOT NULL,
            match_categories TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    from persona_and_freshness import ensure_columns
    from evidence.user_comments import init_comments
    init_comments(conn)
    init_evidence_cache(conn)
    ensure_columns(conn)
    init_record_identity(conn)


def strip_html(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", "", text)
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def insert_signal(
    conn: sqlite3.Connection,
    channel: str,
    source_tier: str,
    category: str,
    query_term: str,
    title: str,
    content: str,
    author_or_app: str,
    metric_primary: str,
    metric_secondary: str,
    rating_or_price: str,
    source_url: str,
    published_at: str = "",
    collected_at: str = "",
    *,
    source_published_at: str = "",
    published_time_source: str = "",
    observed_at: Optional[str] = None,
    signal_id: Optional[int] = None,
) -> bool:
    raw_time, precision = source_time(source_published_at)
    live = observed_at is None and signal_id is None and source_tier != "本地导表导入"
    observed_at = observed_now() if observed_at is None else observed_at
    author = author_or_app[:100]
    title = title[:200]
    origin = signal_origin(channel, source_url[:500])
    signal_id = signal_id if type(signal_id) is int and signal_id > 0 else None
    if channel.startswith("AppStore中国区差评"):
        # Routine subprocesses restore the same archive. Check the indexed identity
        # before comparing a historical review with the entire comments table.
        if conn.execute("SELECT 1 FROM raw_signals WHERE channel=? AND title=? AND author_or_app=?",
                        (channel, title, author)).fetchone():
            return False
        if duplicate_legacy_review(conn, channel, source_url, content):
            return False
    cur = conn.cursor()
    # Skip known duplicates before SQLite allocates an AUTOINCREMENT value.
    cur.execute(
        """
        INSERT OR IGNORE INTO raw_signals (
            id, channel, source_tier, category, query_term, title, content,
            author_or_app, metric_primary, metric_secondary, rating_or_price,
            source_url, collected_at, published_at, source_published_at,
            published_time_source, published_time_precision, observed_at, origin_key
        ) SELECT
            CASE WHEN EXISTS (SELECT 1 FROM raw_signals WHERE id = ?)
                       OR EXISTS (SELECT 1 FROM retired_signal_ids WHERE id = ?) THEN NULL ELSE ? END,
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        WHERE NOT EXISTS (
            SELECT 1 FROM raw_signals WHERE channel=? AND title=? AND author_or_app=?
        ) AND (?='' OR NOT EXISTS (
            SELECT 1 FROM raw_signals WHERE origin_key=? AND origin_key<>''
        ))
        """,
        (
            signal_id, signal_id, signal_id, channel,
            source_tier,
            category,
            query_term,
            title,
            content[:1000],
            author,
            metric_primary[:80],
            metric_secondary[:80],
            rating_or_price[:80],
            source_url[:500],
            collected_at or now_str(),
            (published_at or raw_time or (collected_at or now_str())[:10])[:10],
            raw_time,
            published_time_source if raw_time else "",
            precision,
            observed_at,
            origin,
            channel, title, author, origin, origin,
        ),
    )
    added = cur.rowcount > 0
    if live and added:
        from collection_audit import record_insert
        record_insert(conn, "signal", cur.lastrowid, channel, observed_at)
    if not added and origin and observed_at:
        cur.execute(
            """UPDATE raw_signals SET metric_primary=?, metric_secondary=?, rating_or_price=?, observed_at=?
               WHERE id=(SELECT MIN(id) FROM raw_signals WHERE origin_key=? AND origin_key<>'')
                 AND (julianday(observed_at) IS NULL OR julianday(observed_at)<julianday(?))""",
            (metric_primary[:80], metric_secondary[:80], rating_or_price[:80], observed_at, origin, observed_at),
        )
    if not added and raw_time:
        recovered_issue = content[:1000] if origin.startswith("github-issue:") and precision == "timestamp" else ""
        cur.execute(
            """UPDATE raw_signals SET
               content=CASE WHEN origin_key=? AND ?<>'' AND COALESCE(source_published_at, '')=''
                            THEN ? ELSE content END,
               source_published_at=?, published_time_source=?,
               published_time_precision=?, observed_at=COALESCE(NULLIF(observed_at, ''), ?)
               WHERE channel=? AND title=? AND author_or_app=?
                 AND (COALESCE(source_published_at, '')='' OR
                      (published_time_precision='date' AND ?='timestamp'))""",
            (origin, recovered_issue, recovered_issue, raw_time, published_time_source, precision,
             observed_at, channel, title, author, precision),
        )
    return added


def appstore_review_comment(entry, app_id):
    review_id = str((entry.get("id") or {}).get("label") or "").strip()
    content = (entry.get("content") or {}).get("label") or ""
    if not review_id or not content.strip():
        return None
    title = ((entry.get("title") or {}).get("label") or "").strip()
    author = entry.get("author") or {}
    reviewer = author.get("name") or {}
    author_url = (author.get("uri") or {}).get("label") or ""
    author_id = re.fullmatch(r"https://itunes\.apple\.com/[a-z]{2}/reviews/id(\d+)/?", author_url)
    rating = (entry.get("im:rating") or {}).get("label") or ""
    updated = (entry.get("updated") or {}).get("label") or ""
    return {
        "channel": "App Store",
        "comment_id": review_id,
        "parent_url": f"https://apps.apple.com/cn/app/id{app_id}",
        "thread_id": str(app_id),
        "content": f"{title}\n{content}" if title and title != content.strip() else content,
        "author_or_app": reviewer.get("label", ""),
        "author_id": author_id[1] if author_id else "",
        "app_version": (entry.get("im:version") or {}).get("label") or "",
        "commented_at": updated,
        "source_updated_at": updated,
        "comment_time_source": "appstore_review_updated",
        "source_metric": f"{rating} 星" if rating else "",
    }


def save_appstore_reviews(conn, app_id, reviews):
    legacy_reviews = {
        normalized_text(strip_html(row["content"])).strip("。.!！")
        for row in conn.execute("SELECT source_url,content FROM raw_signals WHERE channel LIKE 'AppStore中国区差评%'")
        if appstore_id(row["source_url"]) == str(app_id)
    }
    added = 0
    for comment in reviews:
        text = comment["content"]
        full, body = (normalized_text(strip_html(value)).strip("。.!！") for value in (text, text.split("\n", 1)[-1]))
        if (full and full in legacy_reviews) or (len(body) >= 16 and body in legacy_reviews):
            continue
        added += save_comment(conn, comment, refresh=True)
    return added


def save_appstore_feedback(conn, app, category, term, reviews, *, include_comment_count=False):
    app_id = app["trackId"]
    channel = "AppStore应用(实时API)"
    parent_url = f"https://apps.apple.com/cn/app/id{app_id}"
    existing = conn.execute(
        "SELECT id FROM raw_signals WHERE channel=? AND source_url=?", (channel, parent_url)
    ).fetchone()
    added = False
    rating_count = app.get("userRatingCount") or 0
    average = round(float(app.get("averageUserRating") or 0), 2)
    if existing is None:
        name = app.get("trackName") or f"App Store 应用 {app_id}"
        added = insert_signal(
            conn=conn, channel=channel, source_tier="实时API抓取", category=category, query_term=term,
            title=name, content=strip_html(app.get("description") or "") or f"App Store 应用：{name}",
            author_or_app=f"App Store #{app_id}", metric_primary=f"App总评 {rating_count} 条",
            metric_secondary=f"均分 {average}" if reviews else "评论未获取", rating_or_price="",
            source_url=parent_url, source_published_at=app.get("releaseDate") or "",
            published_time_source="appstore_release_date",
        )
    elif reviews:
        conn.execute("UPDATE raw_signals SET metric_primary=?,metric_secondary=? WHERE id=? AND metric_secondary=?",
                     (f"App总评 {rating_count} 条", f"均分 {average}", existing[0], "评论未获取"))
    comments = save_appstore_reviews(conn, app_id, reviews)
    return (int(added), comments) if include_comment_count else int(added)


def fetch_appstore_reviews(app_id, *, page_limit=6, review_sample=sample_public_reviews, strict=False, cursor=None):
    """Read a bounded window from the latest public review feed."""
    reviews = {}
    cutoff = market_now() - datetime.timedelta(hours=DAILY_REVIEW_WINDOW_HOURS)
    for page in range(1, page_limit + 1):
        if source_paused(BASE_WORKSPACE, "App Store"):
            if cursor:
                cursor.valid = False
            break
        rss_url = f"https://itunes.apple.com/cn/rss/customerreviews/page={page}/id={app_id}/sortby=mostrecent/json"
        request = urllib.request.Request(rss_url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                entries = (json.load(response).get("feed") or {}).get("entry") or []
        except HTTPError as exc:
            if cursor:
                cursor.valid = False
            if exc.code in (401, 403, 429):
                pause_source(BASE_WORKSPACE, "App Store", f"http_{exc.code}")
            if not reviews and (strict or exc.code in (401, 403, 429)):
                raise
            print(f"[WARN] App Store 评价分页结束 ({app_id}, HTTP {exc.code})")
            break
        except (OSError, ValueError):
            if cursor:
                cursor.valid = False
            if strict and not reviews:
                raise
            print(f"[WARN] App Store 评价页未获取 ({app_id}, 第 {page} 页)")
            break
        if isinstance(entries, dict):
            entries = [entries]
        previous_count = len(reviews)
        for entry in entries:
            rating = (entry.get("im:rating") or {}).get("label")
            if rating in ("1", "2", "3", "4", "5") and (comment := appstore_review_comment(entry, app_id)):
                reviews.setdefault(comment["comment_id"], comment)
        page_rows = list(reviews.values())[previous_count:]
        if cursor and cursor.page(page_rows, len(entries)):
            break
        if len(reviews) == previous_count or len(entries) < 50:
            break
        # The public feed is newest first. Keep paging while the current page
        # still contains recent records, subject to the existing request ceiling.
        if strict and page_limit == APPSTORE_DAILY_REVIEW_PAGES:
            stamps = [source_time(row.get("commented_at", "")) for row in page_rows]
            if all(precision == "timestamp" and datetime.datetime.fromisoformat(ts) < cutoff
                   for ts, precision in stamps):
                break
    return review_sample(reviews.values())


def appstore_candidates(apps):
    """Give low-volume apps exposure within each keyword's returned search candidates."""
    valid = [app for app in apps if str(app.get("trackId") or "").isdecimal()]
    tiers = {}
    for app in valid:
        count = int(app.get("userRatingCount") or 0)
        tiers.setdefault(0 if count < 100 else 1 if count < 5000 else 2, app)
    priority = {app["trackId"]: app for app in (*tiers.values(), *valid)}
    return list(priority.values())


def collect_appstore(conn: sqlite3.Connection, custom_queries: Optional[List[Tuple[str, str]]] = None,
                     *, fetch_reviews=fetch_appstore_reviews, exclude_reviews=(), include_comment_count=False,
                     history=None):
    """Collect Chinese App Store listings and reviews from their public feeds."""
    queries = custom_queries or [
        ("教培与督学工具", "错题 试卷"),
        ("教培与督学工具", "学习计划 考研 打卡"),
        ("知识视频与口播工具", "提词器 字幕 视频剪辑"),
        ("垂直B端与效率工具", "扫描 合同 报价 开单"),
    ]
    added = comments_added = 0
    seen = set()
    reviews_blocked = False
    for category, term in queries:
        if source_paused(BASE_WORKSPACE, "App Store"):
            break
        try:
            search_url = "https://itunes.apple.com/search?" + urllib.parse.urlencode(
                {"term": term, "country": "cn", "entity": "software", "limit": 6}
            )
            req = urllib.request.Request(search_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            for app in appstore_candidates(data.get("results", [])):
                track_id = str(app["trackId"])
                if track_id in seen:
                    continue
                seen.add(track_id)
                reviews = []
                cursor = None
                if track_id not in exclude_reviews and not reviews_blocked and not source_paused(BASE_WORKSPACE, "App Store"):
                    try:
                        cursor = history.start(track_id) if history else None
                        reviews = fetch_reviews(track_id, cursor=cursor) if cursor else fetch_reviews(track_id)
                    except (OSError, ValueError) as exc:
                        cursor = None
                        print(f"[WARN] App Store 评价未获取 ({track_id}): {exc}")
                        reviews_blocked = isinstance(exc, HTTPError) and exc.code in (401, 403, 429)
                # Release SQLite's writer lock before fetching the next review page.
                with conn:
                    signals, comments = save_appstore_feedback(conn, app, category, term, reviews, include_comment_count=True)
                if cursor:
                    cursor.committed()
                added += signals
                comments_added += comments
        except HTTPError as exc:
            print(f"[WARN] App Store 采集异常 ({term}, HTTP {exc.code})")
            if exc.code in (401, 403, 429):
                pause_source(BASE_WORKSPACE, "App Store", f"http_{exc.code}")
                break
        except Exception as exc:
            print(f"[WARN] AppStore采集异常 ({term}): {exc}")
    conn.commit()
    return (added, comments_added) if include_comment_count else added


def collect_bilibili_replies(conn, opener, aid, parent_url, *, limit=None, page_size=5, review_sample=None):
    if not aid or source_paused(BASE_WORKSPACE, "B站"):
        return
    rep_url = f"https://api.bilibili.com/x/v2/reply?type=1&oid={aid}&sort=1&ps={page_size}"
    try:
        response = opener.open(rep_url, timeout=6).read().decode("utf-8", errors="ignore")
        payload = json.loads(response)
        if payload.get("code") in (-101, -111, -352, -412, -509):
            pause_source(BASE_WORKSPACE, "B站", "restricted")
            return
        replies = (payload.get("data") or {}).get("replies") or []
    except Exception as exc:
        if getattr(exc, "code", None) in (401, 403, 429):
            pause_source(BASE_WORKSPACE, "B站", f"http_{exc.code}")
        print(f"[WARN] B站评论采集跳过 ({aid}): {exc}")
        return
    rows = []
    for reply in replies[:limit]:
        reply_id = str(reply.get("rpid_str") or reply.get("rpid") or "").strip()
        content = (reply.get("content") or {}).get("message") or ""
        if not reply_id or not content.strip():
            continue
        likes = reply.get("like")
        rows.append({
            "channel": "B站",
            "comment_id": reply_id,
            "parent_url": parent_url,
            "content": content,
            "author_or_app": (reply.get("member") or {}).get("uname", ""),
            "commented_at": epoch_time(reply.get("ctime")),
            "comment_time_source": "bilibili_reply_ctime",
            "source_metric": f"{likes} 赞" if type(likes) is int and likes >= 0 else "",
        })
    if review_sample:
        rows = review_sample(rows)
    return sum(save_comment(conn, row) for row in rows)


def collect_bilibili(conn: sqlite3.Connection, custom_queries: Optional[List[Tuple[str, str]]] = None) -> int:
    """采集 B 站真实视频播放量、收藏率（高收藏比代表强工具/干货需求）及热门评论"""
    queries = custom_queries or [
        ("知识可视化与Vibe视频", "Claude Remotion 知识动画"),
        ("知识可视化与Vibe视频", "Manim 知识动画 教程 制作"),
        ("AI直播与整活工具", "AI 无人直播 虚拟主播 搭建 弹幕"),
        ("教培与督学工具", "考研 规划 督学 艾宾浩斯 模板"),
        ("闲鱼与虚拟变现闭环", "闲鱼 虚拟 自动发货 实操 工具"),
        ("垂直B端与效率工具", "DeepSeek 工作流 变现 实操"),
    ]
    added = 0
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=SSL_CTX),
        urllib.request.HTTPCookieProcessor(cj),
    )
    opener.addheaders = [
        ("User-Agent", USER_AGENT),
        ("Referer", "https://www.bilibili.com/"),
    ]
    try:
        opener.open("https://www.bilibili.com/", timeout=8).read()
    except Exception as exc:
        print(f"[WARN] B站预热Cookie失败: {exc}")

    for category, term in queries:
        try:
            url = "https://api.bilibili.com/x/web-interface/search/type?" + urllib.parse.urlencode(
                {"search_type": "video", "keyword": term}
            )
            raw = opener.open(url, timeout=10).read().decode("utf-8", errors="ignore")
            res = json.loads(raw)
            items = res.get("data", {}).get("result", []) or []
            candidates = ((item, epoch_time(item.get("pubdate"))) for item in items)
            for item, published in newest_results(candidates, len(items)):
                title = strip_html(item.get("title", ""))
                desc = strip_html(item.get("description", ""))
                play = int(item.get("play") or 0)
                fav = int(item.get("favorites") or 0)
                danmaku = int(item.get("video_review") or 0)
                author = item.get("author", "")
                pub_dt = source_day(published)
                if pub_dt and (market_today() - datetime.date.fromisoformat(pub_dt)).days > 180:
                    continue
                bvid = item.get("bvid", "")
                if not bvid:
                    continue
                aid = item.get("aid")
                fav_ratio = round((fav / play * 100), 1) if play > 0 else 0.0
                video_url = f"https://www.bilibili.com/video/{bvid}"
                ok = insert_signal(
                    conn=conn,
                    channel="B站视频与评论(实时API)",
                    source_tier="实时API抓取",
                    category=category,
                    query_term=term,
                    title=title,
                    content=f"视频简介: {desc[:160] if desc else '无'}",
                    author_or_app=f"UP主: {author}",
                    metric_primary=f"{play} 播放 / {fav} 收藏",
                    metric_secondary=f"收藏率 {fav_ratio}% / {danmaku} 弹幕",
                    rating_or_price="高收藏干货" if fav_ratio >= 5.0 else "常规视频",
                    source_url=video_url,
                    published_at=pub_dt,
                    source_published_at=published,
                    published_time_source="bilibili_video_pubdate",
                )
                if ok:
                    added += 1
                collect_bilibili_replies(conn, opener, aid, video_url)
        except Exception as exc:
            print(f"[WARN] B站采集异常 ({term}): {exc}")
    conn.commit()
    return added


def collect_wechat_sogou(conn: sqlite3.Connection, custom_queries: Optional[List[Tuple[str, str]]] = None, *, audit=None) -> int:
    """通过搜狗微信搜索实时抓取微信公众号实战拆解与行业痛点文章"""
    queries = custom_queries if custom_queries is not None else [
        ("闲鱼与虚拟变现闭环", "闲鱼 虚拟 痛点 自动发货 变现"),
        ("教培与督学工具", "教培机构 续费 招生 学情 工具 痛点"),
        ("知识可视化与Vibe视频", "知识可视化 动画 视频 变现 AI"),
        ("垂直B端与效率工具", "小红书 获客 工具 痛点 平替 变现"),
    ]
    added = 0
    from collection_audit import decode_response, error_code
    from collectors.public_feeds import NoRedirect, WECHAT, WECHAT_QUERY, article_status, wechat_links
    now = market_now()
    opener = urllib.request.build_opener(NoRedirect())
    for category, term in queries:
        if source_paused(BASE_WORKSPACE, "微信公众号检索", check_backoff=True):
            if audit is not None:
                audit.append({"status": "cooldown"})
            break
        check = {"status": "empty", "query": term, "category": category, "new_signals": 0}
        if audit is not None:
            audit.append(check)
        try:
            url = "https://www.sogou.com/iweixin?" + urllib.parse.urlencode(
                {"tab": "weixin_vertical", "query": term, "s_from": "result_up"})
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener.open(req, timeout=10) as resp:
                page = decode_response(resp.read())
            if not page.strip() or any(word in page for word in ("请输入验证码", "访问过于频繁", "/captcha/", "搜狗搜索验证")):
                check["status"] = "empty_response" if not page.strip() else "restricted"
                pause_source(BASE_WORKSPACE, "微信公众号检索", check["status"],
                             retry_seconds=86400 if check["status"] == "restricted" else 3600)
                break
            blocks = re.split(r'<div\b[^>]*class=["\x27][^"\x27]*\btxt-box\b[^"\x27]*["\x27][^>]*>', page, flags=re.I)[1:]
            check.update(parsed=len(blocks), status="read" if blocks else "empty" if "没有找到" in page else "parse_error")
            candidates = []
            for blk in blocks:
                ts_match = re.search(r"""(?:timeConvert\(\s*['"]?|data-time=['"])(\d{10})""", blk)
                candidates.append((blk, epoch_time(ts_match.group(1)) if ts_match else ""))
            for blk, published in newest_results(candidates, len(candidates)):
                t_match = re.search(r"""<h3[^>]*>\s*<a[^>]*href=['"]([^'"]+)['"][^>]*>(.*?)</a>\s*</h3>""", blk, re.S)
                p_match = re.search(r'<p class="txt-info"[^>]*>(.*?)</p>', blk, re.S)
                a_match = re.search(r'<span class="all-time-y2">(.*?)</span>', blk, re.S)
                if not published:
                    result = "unknown_time"
                elif not datetime.timedelta() <= now - datetime.datetime.fromisoformat(published) <= datetime.timedelta(hours=72):
                    result = "outside_window"
                elif not t_match:
                    result = "invalid"
                else:
                    href = html.unescape(t_match.group(1))
                    link = next(wechat_links(href), "") if WECHAT.match(href) or WECHAT_QUERY.match(href) else ""
                    if not link:
                        result = "unverified_link"
                    else:
                        result = article_status(
                            conn, "微信公众号", link, strip_html(t_match.group(2)),
                            strip_html(p_match.group(1)) if p_match else "",
                            datetime.datetime.fromisoformat(published), now,
                            account=strip_html(a_match.group(1)) if a_match else "", via="search")
                check[result] = check.get(result, 0) + 1
                added += int(result == "new_signals")
        except (OSError, ValueError) as exc:
            headers = getattr(exc, "headers", None) or {}
            restricted = "captcha" in headers.get("Location", "").lower()
            check["status"] = "restricted" if restricted else error_code(exc)
            print(f"[WARN] 微信公众号检索 ({term}) {check['status']}")
            if restricted or getattr(exc, "code", None) in (401, 403, 429):
                pause_source(BASE_WORKSPACE, "微信公众号检索", check["status"], retry_seconds=86400)
                break
    conn.commit()
    return added


def ingest_inbox_csv(conn: sqlite3.Connection, inbox_dir: pathlib.Path = INBOX_DIR) -> int:
    """导入既有信号表和显式标记为 comment 的评论行。"""
    added = 0
    if not inbox_dir.exists():
        return 0
    for csv_file in sorted(inbox_dir.glob("*.csv")):
        try:
            with csv_file.open("r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if (row.get("record_type") or "").strip().lower() == "comment":
                        try:
                            row["comment_time_source"] = row.get("comment_time_source") or csv_file.name
                            added += save_comment(conn, row, imported=True)
                        except ValueError as exc:
                            print(f"[WARN] 跳过评论 ({csv_file.name}:{reader.line_num}): {exc}")
                        continue
                    ok = insert_signal(
                        conn=conn,
                        channel=row.get("channel", "本地CSV导入"),
                        source_tier="本地导表导入",
                        category=row.get("category", "未分类"),
                        query_term=row.get("query_term", csv_file.stem),
                        title=row.get("title", ""),
                        content=row.get("content", ""),
                        author_or_app=row.get("author_or_app", ""),
                        metric_primary=row.get("metric_primary", ""),
                        metric_secondary=row.get("metric_secondary", ""),
                        rating_or_price=row.get("rating_or_price", ""),
                        source_url=row.get("source_url", ""),
                        source_published_at=row.get("source_published_at") or "",
                        published_time_source=row.get("published_time_source") or csv_file.name,
                    )
                    if ok:
                        added += 1
        except Exception as exc:
            print(f"[WARN] 导入 CSV 失败 ({csv_file}): {exc}")
    conn.commit()
    return added


def clean_and_tag_signals(conn: sqlite3.Connection) -> Dict[str, int]:
    """Apply the local evidence rules and update the existing signal fields."""
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        update_signal_assessments(conn)
        assess_comments(conn, load_comments(conn))
    from persona_and_freshness import enrich_all_signals
    enrich_all_signals(conn)
    total, noise_count = conn.execute("SELECT COUNT(*), COALESCE(SUM(is_noise), 0) FROM raw_signals").fetchone()
    return {"total": total, "valid": total - noise_count, "noise": noise_count}


def load_opportunities_seed() -> List[Dict[str, Any]]:
    json_path = pathlib.Path(__file__).parent / "opportunities_seed.json"
    if not json_path.exists():
        return []
    return json.loads(json_path.read_text(encoding="utf-8"))


def evaluate_opportunities(conn: sqlite3.Connection) -> int:
    cur = conn.cursor()
    items = load_opportunities_seed()
    count = 0
    for it in items:
        total = (
            it["score_payment"]
            + it["score_acquisition"]
            + it["score_delivery"]
            + it["score_competition"]
            + it["score_validation"]
        )
        cur.execute(
            """
            INSERT OR REPLACE INTO opportunities (
                code, group_type, title, status_badge, one_liner, origin_context,
                target_buyer, current_workaround, product_form, pricing_model,
                score_payment, score_acquisition, score_delivery, score_competition,
                score_validation, total_score, bear_case_risks, pivot_advice,
                validation_48h_plan, match_categories, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                it["code"],
                it["group_type"],
                it["title"],
                it["status_badge"],
                it["one_liner"],
                it["origin_context"],
                it["target_buyer"],
                it["current_workaround"],
                it["product_form"],
                it["pricing_model"],
                it["score_payment"],
                it["score_acquisition"],
                it["score_delivery"],
                it["score_competition"],
                it["score_validation"],
                total,
                it["bear_case_risks"],
                it["pivot_advice"],
                it["validation_48h_plan"],
                it["match_categories"],
                now_str(),
            ),
        )
        count += 1
    conn.commit()
    return count


def collect_public_comments(conn):
    from collectors.github_issue_comments import collect_issue_comments
    from collectors.v2ex_comments import TOPIC_URL, collect_replies
    from evidence_rules import GITHUB_ISSUE_URL

    topics = {}
    issues = {}
    for (url,) in conn.execute("SELECT source_url FROM raw_signals WHERE source_url <> '' ORDER BY id DESC"):
        if match := TOPIC_URL.fullmatch(url):
            topics.setdefault(match[1], url)
        elif match := GITHUB_ISSUE_URL.fullmatch(url):
            issues.setdefault((match["repo"].lower(), match["number"]), url)

    print(f"[COMMENTS] V2EX 主题={len(topics)}，GitHub Issues={len(issues)}", flush=True)
    v2ex_count = sum(collect_replies(conn, topic, url, user_agent=USER_AGENT) for topic, url in topics.items())
    github_count = sum(collect_issue_comments(conn, url, user_agent=USER_AGENT) for url in issues.values())
    return v2ex_count, github_count


def main() -> None:
    parser = argparse.ArgumentParser(description="Market Radar CLI (多渠道采集 + AI锐评评估 + 团队人脉提报)")
    parser.add_argument("action", choices=["run-all", "update-market", "collect", "collect-comments", "collect-consumer-reviews", "collect-product-feedback", "import-csv", "clean",
                                           "evaluate", "export", "restore-published-comments", "submit-idea"], default="run-all", nargs="?")
    parser.add_argument("--title", default="", help="人脉新方向标题")
    parser.add_argument("--proposer", default="团队成员", help="提报人姓名/人脉来源")
    parser.add_argument("--what", default="", help="一句话说明具体做什么产品")
    parser.add_argument("--buyer", default="", help="卖给谁、怎么收费")
    parser.add_argument("--evidence", default="", help="人脉或市场验证证据")
    parser.add_argument("--channel", default="人脉私域+小红书/闲鱼", help="首批客户获客渠道")
    parser.add_argument("--mvp-days", type=int, default=7, help="预计最小可用产品研发天数")
    parser.add_argument("--unpaid", action="store_true", help="若仅有口头意向尚无付费验证则加上此参数")
    comment_mode = parser.add_mutually_exclusive_group()
    comment_mode.add_argument("--with-comments", action="store_true", help="本地导出信号、评论和标签到 .market-radar")
    comment_mode.add_argument("--publish-comments", action="store_true", help="用当前托管库更新公开评论归档")
    parser.add_argument("--daily-sample", action="store_true", help="按日常采集窗口采样评价")
    args = parser.parse_args()
    if (args.with_comments or args.publish_comments) and args.action != "export":
        parser.error("--with-comments 和 --publish-comments 仅适用于 export")
    if args.daily_sample and args.action not in ("update-market", "collect-product-feedback"):
        parser.error("--daily-sample 仅适用于 update-market 和 collect-product-feedback")
    if args.action == "run-all":
        return subprocess.run([sys.executable, "-X", "utf8", str(BASE_WORKSPACE / "run_radar.py"), "run-all"],
                              cwd=BASE_WORKSPACE).returncode

    conn = get_conn()
    init_db(conn)
    from collab_utils import sync_db_from_jsonl, dump_db_to_jsonl, submit_custom_idea
    from evidence.user_comments import archive_comments, archive_published_comments, restore_comments, restore_published_comments
    sync_db_from_jsonl(conn, BASE_WORKSPACE, insert_signal)
    if args.action == "restore-published-comments":
        total = restore_published_comments(conn, BASE_WORKSPACE)
        print(f"[COMMENTS] 已恢复公开评论 {total} 条")
        return
    if args.action != "export" or args.with_comments:
        restore_comments(conn, BASE_WORKSPACE)
    if args.with_comments:
        restore_published_comments(conn, BASE_WORKSPACE)

    if args.action == "submit-idea":
        if not args.title or not args.what:
            print("[ERROR] 提报新方向需提供 --title 与 --what 参数")
            return
        out = submit_custom_idea(
            base_dir=BASE_WORKSPACE,
            title=args.title,
            proposer=args.proposer,
            what_to_do=args.what,
            buyer_and_price=args.buyer or "待定定价（建议99~299元测款）",
            evidence_desc=args.evidence or "团队内部人脉一线反馈",
            acquisition_channel=args.channel,
            mvp_days=args.mvp_days,
            has_paid_proof=not args.unpaid,
        )
        print(f"[SUBMIT-IDEA] 已完成立项评估并入库: {out}")
        from export_dashboard import export_all
        export_all(conn, BASE_WORKSPACE)
        print(f"[EXPORT] 看板已自动刷新: {HTML_PATH}")
        return

    if args.action == "import-csv":
        c_csv = ingest_inbox_csv(conn)
        archive_comments(conn, BASE_WORKSPACE)
        clean_and_tag_signals(conn)
        dump_db_to_jsonl(conn, BASE_WORKSPACE)
        print(f"[IMPORT-CSV] 新增信号与评论: {c_csv}")
        return

    if args.action == "collect-comments":
        v2ex_count, github_count = collect_public_comments(conn)
        archive_comments(conn, BASE_WORKSPACE)
        print(f"[COMMENTS] 新增评论: V2EX={v2ex_count}，GitHub={github_count}")
        return

    if args.action == "collect-consumer-reviews":
        from discovery_scanner import collect_known_consumer_reviews
        from export_dashboard import export_all

        totals = collect_known_consumer_reviews(conn)
        archive_comments(conn, BASE_WORKSPACE)
        dump_db_to_jsonl(conn, BASE_WORKSPACE)
        export_all(conn, BASE_WORKSPACE, with_comments=True)
        print(f"[COMMENTS] 公开消费品评价补采: {totals}")
        return

    if args.action == "collect-product-feedback":
        from collectors.product_feedback import collect_feedback
        from domain_libraries import domain_snapshot
        from signal_time import observed_now

        releases, totals = collect_feedback(conn, BASE_WORKSPACE, daily=market_now() if args.daily_sample else None)
        if totals["signals"]:
            clean_and_tag_signals(conn)
        dump_db_to_jsonl(conn, BASE_WORKSPACE)
        archive_comments(conn, BASE_WORKSPACE)
        if releases:
            domain_snapshot(BASE_WORKSPACE, "enterprise", [("research_directions", releases, None, observed_now())])
        print(f"[产品反响] {totals}，获取版本公告 {len(releases)} 条")
        return int(bool(totals["failures"]))

    failed_sources = []
    if args.action in ("update-market", "collect"):
        from discovery_scanner import collect_discovery

        c_csv = ingest_inbox_csv(conn)
        added = collect_discovery(conn, exclude_registered_reviews=args.daily_sample, failures=failed_sources)
        if args.action == "collect":
            archive_comments(conn, BASE_WORKSPACE)
        print(f"[COLLECT] 本地导表={c_csv}，各渠道新增信号: {added}")

    if args.action in ("update-market", "clean"):
        stats = clean_and_tag_signals(conn)
        dump_db_to_jsonl(conn, BASE_WORKSPACE)
        archive_comments(conn, BASE_WORKSPACE)
        print(f"[CLEAN & ARCHIVE] 信号清洗与历史归档完成: 总计={stats['total']}, 有效={stats['valid']}, 拦截噪音={stats['noise']}")

    if args.action in ("update-market", "evaluate"):
        opp_cnt = evaluate_opportunities(conn)
        print(f"[EVALUATE] 已评估并更新立项卡: {opp_cnt} 个")

    if failed_sources:
        print("[WARN] 未完成市场来源 " + "、".join(sorted(failed_sources)), flush=True)
        # run_radar may publish a partial batch only after cleaning and archiving.
        return 3 if args.action == "update-market" else 1

    if args.action == "export":
        from export_dashboard import export_all
        if args.publish_comments:
            restore_published_comments(conn, BASE_WORKSPACE)
            archive_published_comments(conn, BASE_WORKSPACE)
        from collection_metrics import finish_batch
        finish_batch(conn, BASE_WORKSPACE, public=args.publish_comments)
        page = export_all(conn, BASE_WORKSPACE, with_comments=args.with_comments)
        print(f"[EXPORT] 交互式看板已生成: {page}")
        if args.with_comments:
            print(f"[EXPORT] 本地 CSV: {page.parent / 'exports/signals_full.csv'}")


if __name__ == "__main__":
    raise SystemExit(main())
