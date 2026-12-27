"""Split a day's collection work into reproducible Beijing-time windows."""
import json
import os
from pathlib import Path
import random

from signal_time import MARKET_TIMEZONE

SLOTS = ("20 1 * * *", "20 6 * * *", "0 10 * * *")
LOGIN_CHANNELS = {"xianyu": "闲鱼", "chanmama": "蝉妈妈", "xhs": "小红书"}
# Relative activity by Beijing hour. Keep the overnight workload low.
LOGIN_HOURS = (2, 1, 1, 1, 1, 1, 3, 6, 9, 10, 11, 9,
               12, 10, 8, 9, 8, 10, 12, 14, 16, 15, 12, 6)


def portions(total, day, source, profile=(1, 1, 1)):
    """Vary the size of each window without changing the daily total on retries."""
    rng = random.Random(f"portions:{day}:{source}")
    weights = [base * rng.randint(8, 12) for base in profile]
    denominator = sum(weights)
    result = [total * weight // denominator for weight in weights]
    # Largest remainders, breaking ties independently of the window order.
    order = sorted(range(len(weights)), key=lambda i: (total * weights[i] % denominator, rng.random()),
                   reverse=True)
    for index in order[:total - sum(result)]:
        result[index] += 1
    return result


def login_plan(limits, day):
    return {name: portions(total, day, name, LOGIN_HOURS) for name, total in limits.items()}


def window_targets(items, source, now):
    """Visit each configured target once per scheduled day. Manual requests keep their scope."""
    items = list(items)
    slot = os.getenv("RADAR_SLOT")
    if slot not in SLOTS:
        return items
    day = now.astimezone(MARKET_TIMEZONE).date()
    random.Random(f"order:{day}:{source}").shuffle(items)
    sizes = portions(len(items), day, source)
    index = SLOTS.index(slot)
    start = sum(sizes[:index])
    return items[start:start + sizes[index]]


def login_limits(root):
    rules = json.loads((Path(root) / "config/login_limits.json").read_text(encoding="utf-8"))
    limits = rules["daily_new_records"]
    for name in LOGIN_CHANNELS:
        if type(limits.get(name)) is not int or limits[name] < 0:
            raise ValueError(f"登录态每日新增上限无效 {name}")
    return limits


def login_remaining(conn, limits, now):
    """Count immutable collection times, including earlier runs restored from JSONL."""
    local = now.astimezone(MARKET_TIMEZONE)
    day = local.date()
    index = local.hour
    start = local.strftime("%Y-%m-%d %H:00:00")
    plan = login_plan(limits, day)
    remaining = {}
    for name, prefix in LOGIN_CHANNELS.items():
        sizes = plan[name]
        # Unused allowance is available later, but one visit may never exhaust the whole day.
        used, this_window = conn.execute(
            """SELECT count(*), count(CASE WHEN collected_at >= ? THEN 1 END)
                 FROM raw_signals WHERE channel LIKE ? AND collected_at LIKE ?
                   AND source_tier IN ('登录态目录', '真机XHR实时抓包')""",
            (start, prefix + "%", day.isoformat() + "%")).fetchone()
        # A later hour may recover at most half its own allocation. Never backfill
        # a missed day with a single late visit.
        burst = sizes[index] + sizes[index] // 2
        remaining[name] = max(0, min(sum(sizes[:index+1]) - used, burst - this_window))
    return remaining
