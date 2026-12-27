"""Count committed increments independently of mutable source metrics and dashboard rebuilds."""
import argparse
from collections import Counter, defaultdict
import datetime as dt
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from collection_audit import batch_id, run_folder, write_json
from evidence.record_identity import signal_origin
from evidence_rules import platform_name
from market_heat import catalog_record, legacy_review
from signal_time import MARKET_TIMEZONE, market_now, observed_now, source_time

ROOT = Path(__file__).resolve().parents[1]
SIGNAL_SOURCES = ("GitHub", "B站", "V2EX", "微信公众号", "小众软件论坛", "Hacker News", "Stack Overflow")
COMMENT_SOURCES = ("App Store", "Google Play", "Steam", "TapTap", "V2EX", "小众软件论坛", "GitHub", "Hacker News", "B站")


def platform(row):
    label = platform_name(row)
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


def allocation(root, today, kind="signals", *, slot=None):
    """Reserve the same number of new, distinct records for each eligible platform.

    Reassign *effort* to under-represented sources. Never remove existing evidence.
    """
    totals = daily_totals(read_runs(root, today), today)
    counts = Counter()
    current = totals.pop(today.isoformat())[kind]
    for day in totals.values():
        counts.update(day[kind])
    sources, base = (SIGNAL_SOURCES, 8) if kind == "signals" else (COMMENT_SOURCES, 12)
    mean = sum(counts[s] for s in sources) / len(sources)
    # Catch up gradually. A missing source must not zero another platform's budget.
    goals = {s: base + max(0, min(base // 2, round((mean - counts[s]) / 6))) for s in sources}
    # Keep some room for afternoon and evening stories. App Store runs only in the full job.
    fraction = {"20 1 * * *": 0.5, "20 6 * * *": 0.75}.get(slot, 1)
    return {s: max(0, round(goals[s]*fraction) - current[s]) for s in sources}


def remaining_budget(conn, root, kind):
    budget = allocation(root, market_now().date(), kind, slot=os.getenv("RADAR_SLOT"))
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='collection_additions'").fetchone():
        for label, count in conn.execute(
                "SELECT channel,count(*) FROM collection_additions WHERE batch=? AND kind=? GROUP BY channel",
                (batch_id(), "comment" if kind == "comments" else "signal")):
            key = platform({"channel": label})
            if key in budget:
                budget[key] = max(0, budget[key] - count)
    return budget


def sample_budget(conn, selected, budget, counts, *, per_object=3):
    """Apply the platform budget to new comments only. Preserve edits and parent IDs."""
    keep = []
    accepted = 0
    for row in selected:
        label = platform(row)
        if label not in budget or conn.execute(
                "SELECT 1 FROM raw_comments WHERE channel=? AND comment_id=?",
                (row["channel"], row["comment_id"])).fetchone():
            keep.append(row)
        elif budget[label] and accepted < per_object:
            keep.append(row)
            budget[label] -= 1
            accepted += 1
    counts["deferred_by_budget"] = len(selected) - len(keep)
    counts["review_rows_sampled"] = len(keep)
    return keep


def item_key(channel, item, comment=False):
    return f"c:{channel}:{item}" if comment else f"s:{item}"


def inserted_items(conn, public):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='collection_additions'").fetchone():
        return []
    items = []
    origins = set()
    for kind, item, channel, first_at in conn.execute(
            "SELECT kind,item,channel,first_at FROM collection_additions WHERE batch=? ORDER BY first_at,item",
            (batch_id(),)):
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
            origin = signal_origin(channel, row["source_url"]) or row["source_url"].split("#")[0].rstrip("/")
            if age in ("24h", "72h"):
                if origin in origins:
                    age = "duplicate"
                origins.add(origin)
        items.append(dict(key=item_key(channel, item, kind == "comment"), first_at=first_at,
                          platform=platform({"channel": channel}), age=age))
    return items


def finish_batch(conn, root, *, public):
    if not batch_id():
        return
    folder = run_folder(root)
    now = observed_now()
    market = folder / "market.json"
    partial = os.getenv("MR_PARTIAL") == "1"
    previous = dashboard_status(root)
    items = inserted_items(conn, public)
    valid = sum(i["age"] in ("24h", "72h") for i in items)
    comments = sum(i["age"] == "comment" for i in items)
    coverage = json.loads(market.read_text(encoding="utf-8"))["sources"] if market.exists() else {}
    success = any(v.get("review_feeds_read") or v.get("new_signals") or v.get("successful_requests")
                  for v in coverage.values())
    alerts = []
    for name, detail in coverage.items():
        failures = {target["status"] for target in detail.get("targets", [])
                    if target["status"] not in ("empty", "read", "skipped")}
        if detail.get("status") not in (None, "budget", "empty", "read", "duplicate"):
            failures.add(detail["status"])
        if detail.get("comment_error"):
            failures.add(detail["comment_error"])
        if failures:
            alerts.append(f"{name} · {', '.join(sorted(failures))}")
    discovery = folder / "discovery.json"
    if discovery.exists():
        for name, entries in json.loads(discovery.read_text(encoding="utf-8"))["sources"].items():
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
        sec = json.loads(enterprise.read_text(encoding="utf-8")).get("sec", {})
        if sec.get("failed") or sec.get("skipped"):
            alerts.append(f"SEC 财报 · 失败 {sec['failed']}，跳过 {sec['skipped']}")
    status = dict(batch_id=batch_id(), scope=os.getenv("MR_SCOPE", "full"),
                  started=market_now().isoformat(), checked=now, new_signals=valid, new_comments=comments,
                  success=now if success else previous.get("success"),
                  changed=now if valid or comments else previous.get("changed"),
                  partial=partial or not success or bool(alerts), scheduled=os.getenv("RADAR_SLOT", "manual"),
                  alerts=sorted(set(alerts)))
    status["next_due"] = next_due(status["success"])
    summary = dict(status, items=items)
    write_json(folder / "summary.json", summary)
    today = dt.datetime.fromisoformat(now).astimezone(MARKET_TIMEZONE).date()
    totals = daily_totals(read_runs(root, today), today)
    for day, bucket in totals.items():
        if bucket["batches"] or day == today.isoformat():
            write_json(root / "data/coverage" / day / "totals.json", bucket)
    latest = totals[today.isoformat()]
    status.update(day=today.isoformat(), signals=latest["signals"], comments=latest["comments"],
                  remaining={kind: allocation(root, today, kind) for kind in ("signals", "comments")})
    write_json(root / "data/collection_status.json", status)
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
