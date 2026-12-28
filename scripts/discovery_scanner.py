#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Discover consumer digital products and services in public sources."""

import json
import os
import pathlib
import sqlite3
import ssl
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta
from functools import partial
from urllib.error import HTTPError

import radar_cli
from collection_audit import batch_id, write_collection_coverage, error_code
from collection_metrics import coverage_gaps
from collection_schedule import SLOTS, window_targets
from collectors.public_discussions import collect_discussions
from collectors.public_feeds import collect_public_feeds
from collectors.wechat_search import collect_subscriptions, subscription_queries
from collectors.appinn_collector import collect_appinn
from collectors.consumer_sources import PRODUCT, collect_jd, collect_notion, collect_steam, consumer_queries, fetch_steam_reviews
from collectors.product_feedback import product_manifest
from collectors.public_app_stores import collect_google_play, collect_taptap
from collectors.v2ex_comments import CHANNEL as V2EX_CHANNEL, collect_replies
from collab_utils import dump_db_to_jsonl, sync_db_from_jsonl
from evidence.record_identity import appstore_id, signal_origin
from evidence.user_comments import (
    DAILY_REVIEW_WINDOW_HOURS, archive_comments, restore_comments, sample_daily_reviews, save_comment,
)
from evidence_rules import default_rules
from signal_time import epoch_time, market_now, newest_results

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
SSL_CTX = ssl._create_unverified_context()
UA = radar_cli.USER_AGENT


def scan_broad_appstore(conn: sqlite3.Connection, *, review_sample=None, exclude_reviews=(), include_comment_count=False):
    broad_queries = [(f"{PRODUCT} / {category}", term) for category, term in consumer_queries()["appstore"]]
    broad_queries = window_targets(broad_queries, "app-store", market_now())
    if not broad_queries:
        return (0, 0) if include_comment_count else 0
    if review_sample is None:
        return radar_cli.collect_appstore(conn, custom_queries=broad_queries, include_comment_count=include_comment_count)
    fetch_reviews = partial(radar_cli.fetch_appstore_reviews, page_limit=radar_cli.APPSTORE_DAILY_REVIEW_PAGES,
                            review_sample=review_sample, strict=True)
    return radar_cli.collect_appstore(conn, custom_queries=broad_queries, fetch_reviews=fetch_reviews,
                                     exclude_reviews=exclude_reviews, include_comment_count=include_comment_count)


def scan_broad_wechat_and_web(conn: sqlite3.Connection, *, audit=None) -> int:
    """Search broad buyer language for leads to inspect on the original sites."""
    return radar_cli.collect_wechat_sogou(conn, custom_queries=window_targets(consumer_queries()["wechat"], "wechat", market_now()), audit=audit)


def scan_v2ex_pain_points(conn: sqlite3.Connection, *, review_sample=None, include_comment_count=False, audit=None):
    """扫描 V2EX 公开热门/创造者节点中的真实独立开发与工具痛点"""
    added = comments_added = 0
    seen_replies = set()
    rules = default_rules()
    discovery = rules.v2ex_discovery
    nodes = ["create", "programmer", "ideas"]
    if batch_id():
        hour = market_now().hour
        nodes.append(("qna", "share", "apps")[0 if hour < 13 else 1 if hour < 17 else 2])
    for node in nodes:
        check = {"node": node, "status": "empty"}
        if audit is not None:
            audit.append(check)
        try:
            url = f"https://www.v2ex.com/api/topics/show.json?node_name={node}"
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as resp:
                items = json.loads(resp.read().decode("utf-8", errors="ignore"))
            candidates = []
            for it in items:
                title = radar_cli.strip_html(it.get("title", ""))
                content = radar_cli.strip_html(it.get("content", ""))
                keyword_match = len(title) >= discovery["min_title_length"] and any(
                    word in title + content for word in discovery["keywords"])
                if keyword_match or rules.evaluate({"channel": "V2EX", "title": title, "content": content})["counts_as_demand"]:
                    candidates.append(((it, title, content), epoch_time(it.get("created"))))
            ranked = newest_results(candidates, len(candidates))
            if batch_id():
                known = {r[0] for r in conn.execute("SELECT origin_key FROM raw_signals WHERE origin_key LIKE 'v2ex:%'")}
                now = market_now()
                ranked = [pair for pair in ranked if signal_origin(V2EX_CHANNEL, pair[0][0].get("url")) in known
                          or (pair[1] and now - timedelta(hours=72) <= datetime.fromisoformat(pair[1]) <= now)]
                ranked.sort(key=lambda pair: signal_origin(V2EX_CHANNEL, pair[0][0].get("url")) in known)
            check.update(parsed=len(items), eligible=len(ranked), status="read" if items else "empty")
            for (it, title, content), published in ranked:
                replies = int(it.get("replies") or 0)
                t_url = it.get("url", "")
                member = (it.get("member") or {}).get("username", "V2EX用户")
                added += radar_cli.insert_signal(
                    conn=conn,
                    channel=V2EX_CHANNEL,
                    source_tier="实时API抓取",
                    category="独立开发与新工具发现",
                    query_term=f"v2ex:{node}",
                    title=title,
                    content=content[:500] if content else title,
                    author_or_app=f"V2EX @{member}",
                    metric_primary=f"{replies} 条回复",
                    metric_secondary=f"节点: {node}",
                    rating_or_price="",
                    source_url=t_url,
                    source_published_at=published,
                    published_time_source="v2ex_topic_created",
                )
                topic_id = it.get("id")
                if replies and topic_id and topic_id not in seen_replies and len(seen_replies) < 16:
                    seen_replies.add(topic_id)
                    comments_added += collect_replies(conn, topic_id, t_url, user_agent=UA, review_sample=review_sample)
        except Exception as exc:
            check["status"] = error_code(exc)
            print(f"[WARN] V2EX 采集跳过 ({node}): {exc}")
            if getattr(exc, "code", None) in (401, 403, 429):
                break
    conn.commit()
    return (added, comments_added) if include_comment_count else added


def collect_discovery(conn, *, exclude_registered_reviews=False):
    config = consumer_queries()
    as_of = market_now()
    coverage = {}
    light = os.getenv("MR_SCOPE") == "market"
    scheduled = os.getenv("RADAR_SLOT") in SLOTS
    gaps = coverage_gaps(BASE_DIR, as_of.date()) if batch_id() else {}
    comment_gaps = coverage_gaps(BASE_DIR, as_of.date(), "comments") if batch_id() else {}
    checks = {source: [] for source in ("Google Play", "TapTap", "Steam", "微信公众号检索", "V2EX", "小众软件论坛")}
    slot = (as_of.date().toordinal() * 3 + (0 if as_of.hour < 13 else 1 if as_of.hour < 17 else 2)) if batch_id() else 0

    def sampler(source):
        counts = coverage.setdefault(source, Counter(review_feeds_read=0, review_feeds_with_rows=0, review_rows_seen=0,
                                                     review_rows_in_window=0, review_rows_after_dedup=0, review_rows_sampled=0))

        def sample(rows):
            selected, feed_counts = sample_daily_reviews(conn, rows, as_of=as_of)
            counts["review_feeds_read"] += 1
            counts["review_feeds_with_rows"] += bool(feed_counts["review_rows_seen"])
            counts.update(feed_counts)
            return selected

        return sample

    registered = {str(p["app_id"]) for p in product_manifest(BASE_DIR)["products"] if p.get("app_id")} if exclude_registered_reviews else set()
    added = {}
    if not light or scheduled:
        added["App Store"] = scan_broad_appstore(conn, review_sample=sampler("App Store"), exclude_reviews=registered,
                                                  include_comment_count=True)
    added["微信公众号检索"] = (scan_broad_wechat_and_web(conn, audit=checks["微信公众号检索"]), 0)
    if accounts := config.get("wechat_accounts"):
        assigned = window_targets(accounts, "wechat-accounts", as_of)
        # Search all terms locally. Only network requests are divided between windows.
        report = collect_subscriptions(conn, assigned, subscription_queries(BASE_DIR, config))
        coverage["微信公众号订阅"] = dict(report, configured_targets=len(accounts))
        added["微信公众号订阅"] = report["new_signals"], 0
    for label, results in (
        ("Google Play", collect_google_play(conn, window_targets(config.get("google_play", []), "google-play", as_of),
                                             review_sample=sampler("Google Play"), audit=checks["Google Play"],
                                             supplement=bool(comment_gaps.get("Google Play")), root=BASE_DIR)),
        ("TapTap", collect_taptap(conn, window_targets(config.get("taptap", []), "taptap", as_of), review_sample=sampler("TapTap"), audit=checks["TapTap"])),
        ("Steam", collect_steam(conn, window_targets(config["steam"], "steam", as_of), review_pages=3, review_sample=sampler("Steam"), offset=slot,
                                focus=dict(window_targets(config.get("steam_focus", {}).items(), "steam-focus", as_of)), audit=checks["Steam"])),
        ("Notion 模板", collect_notion(conn, [] if light else config["notion"], review_sample=sampler("Notion 模板"))),
        ("京东服务", collect_jd(conn, [] if light else config["jd"])),
    ):
        signals_added = reviews_added = 0
        for signals, reviews in results:
            signals_added += signals
            reviews_added += reviews
        added[label] = signals_added, reviews_added
        print(f"[DISCOVERY] {label}: 新增信号={signals_added}，新增评价={reviews_added}")
    topics, replies = collect_appinn(conn, limit=4,
                                     daily=bool(batch_id()), root=BASE_DIR, review_sample=sampler("小众软件论坛"),
                                     audit=checks["小众软件论坛"])
    added["小众软件论坛"] = topics, replies
    print(f"[DISCOVERY] 小众软件论坛: 新增主帖={topics}，新增回帖={replies}")
    added["V2EX"] = scan_v2ex_pain_points(conn,
                                          review_sample=sampler("V2EX"), include_comment_count=True, audit=checks["V2EX"])
    if batch_id():
        feeds = config.get("public_feeds", [])
        assigned = window_targets(feeds, "public-feeds", as_of)
        feed_gaps = {**gaps, "小众软件": gaps.get("小众软件论坛", 0)}
        active = [name for name in feeds if name in assigned or feed_gaps.get(name)]
        tabs = config.get("v2ex_feeds", [])
        if any(row.get("status") in ("http_401", "http_403", "http_429") for row in checks["V2EX"]):
            tabs = []
        elif not gaps["V2EX"]:
            tabs = window_targets(tabs, "v2ex-feeds", as_of)
        directories = config.get("wechat_directories", {})
        assigned_directories = window_targets(directories.items(), "wechat-directories", as_of) if directories else None
        discussions = collect_public_feeds(conn, active, feed_gaps, v2ex_tabs=tabs,
                                           directories=assigned_directories, forum_replies=True)
        discussions.update(collect_discussions(conn, gaps, sampler))
        for name, details in discussions.items():
            coverage[name] = {**coverage.get(name, {}), **details}
            added[name] = (details["new_signals"], details["review_rows_added"])
        for name, entries in checks.items():
            coverage[name] = dict(coverage.get(name, {}), targets=entries, requests=sum(
                t.get("pages", 1) for t in entries if t["status"] not in ("skipped", "cooldown")),
                successful_requests=sum(t.get("successful_pages", t["status"] in ("read", "empty")) for t in entries))
    for source, key in (("Google Play", "google_play"), ("TapTap", "taptap"), ("Notion 模板", "notion")):
        coverage[source]["configured_targets"] = len(config.get(key, ()))
    write_collection_coverage(BASE_DIR, "market", {
        "assigned_targets": {
            name: len(window_targets(config.get(key, []), name, as_of))
            for key, name in (("appstore", "app-store"), ("google_play", "google-play"), ("taptap", "taptap"),
                              ("steam", "steam"), ("steam_focus", "steam-focus"), ("wechat", "wechat"))
            if name != "app-store" or scheduled or not light
        },
        "review_window_hours": DAILY_REVIEW_WINDOW_HOURS,
        "review_window_end": as_of.isoformat(timespec="seconds"),
        "reviews_per_source_day": None,
        "registered_app_reviews_collected_separately": len(registered),
        "sources": {source: {**coverage.get(source, {}), "new_signals": signals, "review_rows_added": reviews}
                    for source, (signals, reviews) in added.items()},
    }, day=as_of.date())
    return {source: signals for source, (signals, _) in added.items()}


def collect_known_consumer_reviews(conn, *, sources=None):
    """Refresh every saved product of the selected sources, including those with zero reviews."""
    catalog = {}
    for row in conn.execute("SELECT channel,source_url,category FROM raw_signals ORDER BY id"):
        channel, url, category = row
        if channel.startswith("AppStore应用"):
            product, source = appstore_id(url) or "", "App Store"
        elif channel in ("Steam", "Google Play", "TapTap", "Notion 模板"):
            product, source = signal_origin(channel, url).partition(":")[2], channel
        else:
            continue
        if product:
            catalog.setdefault(source, {}).setdefault(product, category.removeprefix(f"{PRODUCT} / "))

    totals = {}
    for source, products in catalog.items():
        if sources is not None and source not in sources:
            continue
        print(f"[COMMENTS] {source} 正在核对 {len(products)} 个已收录产品", flush=True)
        if source in ("App Store", "Steam"):
            added = refreshed = visible = 0
            for product in products:
                try:
                    if source == "App Store":
                        reviews = radar_cli.fetch_appstore_reviews(product)
                        with conn:
                            added += radar_cli.save_appstore_reviews(conn, product, reviews)
                    else:
                        reviews = fetch_steam_reviews(conn, product)
                        with conn:
                            added += sum(save_comment(conn, review, refresh=True) for review in reviews)
                except HTTPError as exc:
                    print(f"[COMMENTS] {source} 返回 HTTP {exc.code}，该渠道本轮结束。")
                    break
                refreshed += 1
                visible += bool(reviews)
            totals[source] = {"products": len(products), "checked": refreshed, "with_reviews": visible, "added": added}
        else:
            targets = [(category, product) for product, category in products.items()]
            if source == "Google Play":
                results = list(collect_google_play(conn, targets))
            elif source == "TapTap":
                results = list(collect_taptap(conn, targets))
            else:
                results = list(collect_notion(conn, products))
            totals[source] = {"products": len(products), "checked": len(results), "added": sum(reviews for _, reviews in results)}
    return totals


def main():
    conn = radar_cli.get_conn()
    radar_cli.init_db(conn)
    sync_db_from_jsonl(conn, BASE_DIR, radar_cli.insert_signal)
    restore_comments(conn, BASE_DIR)

    added = collect_discovery(conn)
    archive_comments(conn, BASE_DIR)
    stats = radar_cli.clean_and_tag_signals(conn)
    dump_db_to_jsonl(conn, BASE_DIR)
    print(f"[DISCOVERY] {added} | 当前库内总信号={stats['total']} (有效={stats['valid']})")


if __name__ == "__main__":
    main()
