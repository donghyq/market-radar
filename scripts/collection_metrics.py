"""Count committed increments independently of mutable source metrics and dashboard rebuilds."""
import argparse
from collections import Counter, defaultdict
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from collectors.feed_registry import COMMUNITIES, FEEDS
from collection_audit import batch_id, run_folder, write_json
from evidence.record_identity import normalized_text, signal_origin
from evidence_rules import default_rules, platform_name
from rules.classification import default_classifier
from market_heat import catalog_record, legacy_review
from signal_time import MARKET_TIMEZONE, market_now, observed_now, source_time

ROOT = Path(__file__).resolve().parents[1]
SIGNAL_SOURCES = ("GitHub", "B站", "V2EX", "微信公众号", "小众软件论坛", "Hacker News", "Stack Overflow",
                  *(name for name in FEEDS if name != "小众软件"))
COMMENT_SOURCES = ("App Store", "Google Play", "Steam", "TapTap", "V2EX", "小众软件论坛", "GitHub", "Hacker News", "B站",
                   *COMMUNITIES)


def platform(row):
    label = platform_name(row)
    if label == "小众软件":
        return "小众软件论坛"
    for prefix in ("GitHub", "B站", "微信公众号", "HackerNews", "Hacker News"):
        if label.startswith(prefix):
            return "Hacker News" if prefix.startswith("Hacker") else prefix
    return label


def eligibility(row, first_at):
    if row["is_noise"] or catalog_record(row) or legacy_review(row):
        return "excluded"
    try:
        url = urlsplit(row["source_url"])
        if url.scheme not in ("https", "http") or not url.hostname:
            return "no_link"
    except ValueError:
        return "no_link"
    stamp, precision = source_time(row["source_published_at"])
    if precision != "timestamp":
        return "unknown_time"
    age = dt.datetime.fromisoformat(first_at) - dt.datetime.fromisoformat(stamp)
    if not dt.timedelta() <= age <= dt.timedelta(hours=72):
        return "outside_window"
    return "24h" if age <= dt.timedelta(hours=24) else "72h"


def read_runs(root, end, days=7):
    # A batch spanning midnight can have records on the following business day.
    for offset in range(days, -1, -1):
        day = (end - dt.timedelta(days=offset)).isoformat()
        for path in sorted((root / "data/coverage" / day / "runs").glob("*/summary.json")):
            yield json.loads(path.read_text(encoding="utf-8"))


def daily_totals(runs, end, days=7, visible=None):
    result = {}
    for offset in reversed(range(days)):
        day = (end - dt.timedelta(days=offset)).isoformat()
        result[day] = dict(signals=Counter(), comments=Counter(), fresh=0, batches=[])
    counted = set()
    for run in runs:
        for row in run["items"]:
            day = dt.datetime.fromisoformat(row["first_at"]).astimezone(MARKET_TIMEZONE).date().isoformat()
            if day not in result or row["age"] not in ("24h", "72h", "comment"):
                continue
            key = row["key"]
            if key in counted or (visible is not None and key not in visible):
                continue
            counted.add(key)
            bucket = result[day]
            bucket["comments" if row["age"] == "comment" else "signals"][row["platform"]] += 1
            bucket["fresh"] += int(row["age"] == "24h")
            if run["batch_id"] not in bucket["batches"]:
                bucket["batches"].append(run["batch_id"])
    return result


def evaluate(days):
    failures = []
    signals, comments = Counter(), Counter()
    for day, bucket in days.items():
        by_source = Counter(bucket["signals"])
        n = sum(by_source.values())
        if n < 20 or bucket["fresh"] * 2 < n:
            failures.append(day + " 新增或时效不足")
        if sum(v >= 2 for v in by_source.values()) < 4 or max(by_source.values(), default=0)*10 > n*4:
            failures.append(day + " 平台贡献失衡")
        signals.update(by_source)
        comments.update(bucket["comments"])
    n, m = sum(signals.values()), sum(comments.values())
    ranked = sorted(signals.values(), reverse=True)
    if len(days) != 7 or n < 210:
        failures.append("七天有效动态不足")
    if (sum(v*100 >= 8*n for v in ranked) < 5 or sum(ranked[:1])*4 > n or sum(ranked[:2])*100 > n*45):
        failures.append("七天平台贡献失衡")
    if (m - comments["App Store"] < 350 or max(comments.values(), default=0)*10 > m*3
            or sum(v >= 20 for k, v in comments.items() if k != "App Store") < 3):
        failures.append("评论增量或平台覆盖不足")
    return dict(signals=signals, comments=comments, failures=failures)


def coverage_gaps(root, today, kind="signals"):
    """Soft daily targets only prioritize follow-up work. They never gate an insert."""
    totals = daily_totals(read_runs(root, today), today)
    counts = Counter()
    current = totals.pop(today.isoformat())[kind]
    for day in totals.values():
        counts.update(day[kind])
    sources, base = (SIGNAL_SOURCES, 8) if kind == "signals" else (COMMENT_SOURCES, 12)
    mean = sum(counts[s] for s in sources) / len(sources)
    # Increase the monitoring target for under-represented sources.
    goals = {s: base + max(0, min(base // 2, round((mean - counts[s]) / 6))) for s in sources}
    return {s: max(0, goals[s] - current[s]) for s in sources}


def item_key(channel, item, comment=False):
    return f"c:{channel}:{item}" if comment else f"s:{item}"


def signal_quality(row):
    assessment = default_rules().evaluate(row)
    source = {"title": row["title"], "content": row["content"]}
    if row["channel"] in COMMUNITIES or row["channel"] == "微信公众号":
        source["category"] = row["category"]
    topic, _ = default_classifier().category(source)
    info = dict(evidence=assessment["evidence_status"], topic=topic,
                rule_ids=sorted({match["rule_id"] for match in assessment["matches"]}))
    # Collapse only identical substantial republications. Never merge short titles or similar wording.
    body = normalized_text(row["content"])
    if len(body) >= 120:
        text = normalized_text(row["title"]) + "\n" + body
        info["text_id"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return info


def inserted_items(conn, public):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='collection_additions'").fetchone():
        return []
    items = []
    origins = set()
    qualified = None
    for kind, item, channel, first_at in conn.execute(
            "SELECT kind,item,channel,first_at FROM collection_additions WHERE batch=? ORDER BY first_at,item",
            (batch_id(),)):
        quality = {}
        if kind == "comment":
            if not public or not conn.execute("SELECT 1 FROM raw_comments WHERE channel=? AND comment_id=?",
                                               (channel, item)).fetchone():
                continue
            age = "comment"
        else:
            record = conn.execute("SELECT * FROM raw_signals WHERE id=?", (item,)).fetchone()
            if not record:
                continue
            row = dict(record)
            age = eligibility(row, first_at)
            if channel == "微信公众号" and age in ("24h", "72h"):
                if qualified is None:
                    from collectors.wechat_quality import verified_ids
                    qualified = verified_ids(conn)
                if row["id"] not in qualified:
                    age = "excluded"
            if age in ("24h", "72h", "excluded") and not catalog_record(row) and not legacy_review(row):
                quality = signal_quality(row)
                if quality["evidence"] in ("noise", "promotional"):
                    age = "excluded"
            origin = signal_origin(channel, row["source_url"]) or row["source_url"].split("#")[0].rstrip("/")
            if age in ("24h", "72h"):
                if origin in origins:
                    age = "duplicate"
                origins.add(origin)
        items.append(dict(key=item_key(channel, item, kind == "comment"), first_at=first_at,
                          platform=platform({"channel": channel}), age=age, **quality))
    return items


def wechat_summary(items, coverage, discovery):
    """Use post-cleaning receipts for valid counts. Rejection counts describe observations across entrances."""
    ages = Counter(row["age"] for row in items if row["platform"] == "微信公众号")
    subscription = coverage.get("微信公众号订阅", {})
    directory = coverage.get("微信公众号目录", {})
    original = coverage.get("微信公众号原文", {})
    searches = coverage.get("微信公众号检索", {}).get("targets", []) + discovery.get("微信公众号检索", [])
    rejected = Counter()
    for source in [subscription, original, *searches]:
        for reason in ("outside_window", "unknown_time", "invalid", "unverified_link", "title_mismatch",
                       "date_mismatch", "irrelevant", "insufficient_detail", "no_action", "duplicate_title", "duplicate_passage",
                       "already_collected"):
            if source.get(reason):
                rejected[reason] += source[reason]
    return dict(valid=ages["24h"] + ages["72h"], within_24h=ages["24h"], previous_48h=ages["72h"],
                subscribed=subscription.get("assigned", 0), directories=directory.get("assigned", 0),
                history_enriched=sum(source.get("history_enriched", 0) for source in (subscription, directory, original)),
                enriched=subscription.get("enriched", 0),
                pending=directory.get("pending", 0), ignored_headlines=directory.get("irrelevant", 0),
                rejected=rejected)


def write_market_summary(report, alerts, destination):
    timings = report.get("timings", {})
    with open(destination, "a", encoding="utf-8") as stream:
        print("### 市场采集耗时", file=stream)
        print(f"本轮公共订阅 {len(report.get('assigned_feeds', []))} 个，补采 {len(report.get('retry_feeds', []))} 个。\n",
              file=stream)
        pages = report.get("sources", {}).get("App Store", {}).get("pagination")
        if pages:
            print(f"App Store 广搜读取 {pages['pages_read']} 页评价，{pages['overlap_stops']} 个应用命中已入库记录，"
                  f"{pages['cutoff_stops']} 个应用到达时间边界。\n", file=stream)
        print("| 渠道或步骤 | 耗时（秒） | 执行情况 |\n|---|---:|---|", file=stream)
        for name, row in sorted(timings.items(), key=lambda pair: -pair[1]["seconds"]):
            status = {"resumed": "断点恢复", "completed": "已执行"}.get(row["status"], row["status"])
            print(f"| {name} | {row['seconds']:.2f} | {status} |", file=stream)
        if alerts:
            print("\n#### 来源异常", file=stream)
            for alert in alerts:
                print(f"- {alert}", file=stream)


def finish_batch(conn, root, *, public):
    if not batch_id():
        return
    folder = run_folder(root)
    now = observed_now()
    market = folder / "market.json"
    partial = os.getenv("MR_PARTIAL") == "1"
    previous = dashboard_status(root)
    items = inserted_items(conn, public)
    summary_path = folder / "summary.json"
    if summary_path.is_file():
        prior = json.loads(summary_path.read_text(encoding="utf-8"))
        # Published JSONL restores rows without generating new INSERT receipts.
        merged = {item["key"]: item for item in prior["items"]}
        merged.update({item["key"]: item for item in items})
        items = list(merged.values())
    texts = {item["text_id"]: item["platform"]
             for run in read_runs(root, market_now().date()) if run["batch_id"] != batch_id()
             for item in run["items"] if item.get("text_id") and item["age"] in ("24h", "72h")}
    quality = defaultdict(Counter)
    for item in items:
        source = item["platform"]
        if item["age"] in ("24h", "72h") and item.get("text_id"):
            if texts.setdefault(item["text_id"], source) != source:
                item["age"] = "duplicate"
        if item["age"] in ("24h", "72h"):
            quality[source][item.get("evidence", "unknown")] += 1
            quality[source]["unclassified"] += int(item.get("topic") == "unclassified")
        elif item["age"] == "duplicate" or item.get("evidence") in ("noise", "promotional"):
            quality[source][item["age"]] += 1
    valid = sum(i["age"] in ("24h", "72h") for i in items)
    comments = sum(i["age"] == "comment" for i in items)
    market_report = json.loads(market.read_text(encoding="utf-8")) if market.exists() else {}
    coverage = market_report.get("sources", {})
    success = any(v.get("review_feeds_read") or v.get("new_signals") or v.get("successful_requests")
                  for v in coverage.values())
    failed_steps = json.loads(os.getenv("MR_FAILED_STEPS", "[]"))
    alerts = [f"采集步骤未完成 · {step}" for step in failed_steps]
    for path in (folder / "paused").glob("*.json"):
        pause = json.loads(path.read_text(encoding="utf-8"))
        alerts.append(f"{pause['source']} · {pause['status']}")
    for name, detail in coverage.items():
        failures = {target["status"] for target in detail.get("targets", [])
                    if target["status"] not in ("empty", "read", "skipped")}
        if detail.get("status") not in (None, "budget", "empty", "read", "duplicate"):
            failures.add(detail["status"])
        if detail.get("comment_error"):
            failures.add(detail["comment_error"])
        if detail.get("reply_status"):
            failures.add(detail["reply_status"])
        if failures:
            alerts.append(f"{name} · {', '.join(sorted(failures))}")
    discovery = folder / "discovery.json"
    discovery_sources = {}
    if discovery.exists():
        discovery_sources = json.loads(discovery.read_text(encoding="utf-8"))["sources"]
        for name, entries in discovery_sources.items():
            success |= any(e["status"] in ("read", "empty") for e in entries)
            if entries and all(e["status"] not in ("read", "empty") for e in entries):
                alerts.append(f"{name} · {entries[0]['status']}")
    if not market.exists():
        alerts.append("市场广搜未完成")
    frontier = folder / "frontier.json"
    if frontier.exists():
        raw = json.loads(frontier.read_text(encoding="utf-8"))
        failed = [k for k, v in raw["sources"].items() if v["status"] not in ("read", "empty")]
        if failed:
            alerts.append("前沿事件 · " + "、".join(failed) + " 未完成")
    enterprise = folder / "enterprise.json"
    if enterprise.exists():
        details = json.loads(enterprise.read_text(encoding="utf-8"))
        sec = details.get("sec", {})
        if sec.get("failed") or sec.get("skipped") or sec.get("empty"):
            reason = sec.get("paused_reason") or sec.get("first_error") or "empty"
            alerts.append(f"SEC 财报 · {reason} · 失败 {sec['failed']}，跳过 {sec['skipped']}，空结果 {sec.get('empty', 0)}")
        web = details.get("issuer_web", {})
        if any(web.get(k) for k in ("failed", "empty", "skipped", "conflict")):
            alerts.append(f"官网财报 · 补入 {web['accepted']}，金额待核对 {web['conflict']}，"
                          f"失败 {web['failed']}，跳过 {web['skipped']}，空结果 {web['empty']}")
    status = dict(batch_id=batch_id(), scope=os.getenv("MR_SCOPE", "full"),
                  started=market_now().isoformat(), checked=now, new_signals=valid, new_comments=comments,
                  success=now if success else previous.get("success"),
                  changed=now if valid or comments else previous.get("changed"),
                  partial=partial or not success or bool(alerts), scheduled=os.getenv("RADAR_SLOT", "manual"),
                  alerts=sorted(set(alerts)))
    status["next_due"] = next_due(status["success"])
    summary = dict(status, items=items, public=public, failed_steps=failed_steps,
                   wechat=wechat_summary(items, coverage, discovery_sources),
                   quality=quality, evidence_rules=default_rules().version, classification_rules=default_classifier().version,
                   completed_steps=json.loads(os.getenv("MR_COMPLETED_STEPS", "[]")))
    write_json(summary_path, summary)
    today = dt.datetime.fromisoformat(now).astimezone(MARKET_TIMEZONE).date()
    totals = daily_totals(read_runs(root, today), today)
    for day, bucket in totals.items():
        if bucket["batches"] or day == today.isoformat():
            write_json(root / "data/coverage" / day / "totals.json", bucket)
    latest = totals[today.isoformat()]
    status.update(day=today.isoformat(), signals=latest["signals"], comments=latest["comments"],
                  remaining={kind: coverage_gaps(root, today, kind) for kind in ("signals", "comments")})
    write_json(root / "data/collection_status.json", status)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        write_market_summary(market_report, status["alerts"], os.environ["GITHUB_STEP_SUMMARY"])
    print(f"[批次 {batch_id()}] 新动态 {valid}，公开评论 {comments}，部分完成 {status['partial']}")


def dashboard_status(root):
    path = root / "data/collection_status.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def next_due(stamp):
    if not stamp:
        return None
    checked = dt.datetime.fromisoformat(stamp).astimezone(MARKET_TIMEZONE)
    for hour, minute in ((9, 20), (14, 20), (18, 0), (33, 20)):
        slot = checked.replace(hour=hour % 24, minute=minute, second=0, microsecond=0) + dt.timedelta(days=hour//24)
        if slot > checked:
            return (slot + dt.timedelta(minutes=90)).isoformat()


def visible_keys(signals):
    return {item_key(s["channel"], s.get("comment_id") or s["id"], s.get("record_type") == "comment")
            for s in signals}


def report(root, end, visible=None):
    runs = [r for r in read_runs(root, end) if r["scheduled"] != "manual"]
    days = daily_totals(runs, end, visible=visible)
    samples = defaultdict(list)
    for run in runs:
        for row in run["items"]:
            day = dt.datetime.fromisoformat(row["first_at"]).astimezone(MARKET_TIMEZONE).date().isoformat()
            if day in days and row["age"] in ("24h", "72h") and (visible is None or row["key"] in visible):
                samples[row["platform"]].append(row["key"])
    # Retain stable archive IDs for a reproducible, per-platform manual spot check.
    sample = []
    while any(samples.values()) and len(sample) < 30:
        for name in sorted(samples):
            if samples[name] and len(sample) < 30:
                sample.append(samples[name].pop())
    return {"days": days, **evaluate(days), "spot_check_ids": sample}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="最近七个完整北京时间自然日的定时采集结果")
    parser.add_argument("--end", type=dt.date.fromisoformat, default=market_now().date() - dt.timedelta(days=1))
    args = parser.parse_args()
    print(json.dumps(report(ROOT, args.end), ensure_ascii=False, indent=2))
