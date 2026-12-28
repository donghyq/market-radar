"""Local, opt-in scheduler for existing authenticated browser sessions."""
import argparse
import datetime as dt
import os
import time

import auto_browser_collector as browser
from collection_schedule import LOGIN_CHANNELS, login_limits, login_plan
from signal_time import market_now


def print_plan(day, limits):
    plan = login_plan(limits, day)
    print(f"{day} 北京时间 · 每小时可新增条数")
    for name in ("xianyu", "chanmama"):
        print(LOGIN_CHANNELS[name], "全天", sum(plan[name]))
        for hour in range(0, 24, 6):
            print(f"  {hour:02d}–{hour+5:02d} 时", *plan[name][hour:hour+6])


def run_schedule(*, now=market_now, wait=time.sleep, collect=browser.run_browser_collector):
    """Run once per current hour. A sleeping machine skips missed visits."""
    paused = set()
    last = None
    keywords = list(dict.fromkeys(browser.load_default_keywords().split(",")))
    while True:
        current = now()
        start = current.replace(minute=0, second=0, microsecond=0)
        if last is None or start > last:
            last = start
            limits = login_limits(browser.BASE_DIR)
            plan = login_plan(limits, current.date())
            enabled = [name for name in ("xianyu", "chanmama") if limits[name] and name not in paused]
            if not enabled:
                print("所有登录态渠道均已暂停或关闭，结束本地调度。")
                return
            targets = [name for name in enabled if plan[name][current.hour]]
            if targets:
                # Rotate the configured topics. Do not retry to make up missing rows.
                offset = (current.date().toordinal() * 24 + current.hour) % len(keywords)
                count = 2 if plan["xianyu"][current.hour] >= 12 else 1
                selected = (keywords[offset:] + keywords[:offset])[:count]
                print(f"[本地调度] {start.isoformat()} · {', '.join(targets)}", flush=True)
                collect(mode="collect", targets=targets, keywords=selected, scheduled_at=current, paused=paused)
                for name in paused.intersection(targets):
                    print(f"{LOGIN_CHANNELS[name]} 已暂停，请人工核实登录状态及访问条件。", flush=True)
                if not set(enabled) - paused:
                    return
        next_hour = last + dt.timedelta(hours=1)
        delay = (next_hour - now()).total_seconds()
        if delay > 0:
            wait(delay)


def main():
    parser = argparse.ArgumentParser(description="查看全天额度或在本机运行登录态分时采集")
    parser.add_argument("--run", action="store_true", help="使用已登录的本机浏览器，按 Ctrl+C 结束")
    args = parser.parse_args()
    if not args.run:
        print_plan(market_now().date(), login_limits(browser.BASE_DIR))
        return
    if os.getenv("GITHUB_ACTIONS") or not browser.PROFILE_DIR.is_dir():
        parser.error("仅支持已完成登录的本机浏览器，不能在云端运行。")
    try:
        run_schedule()
    except KeyboardInterrupt:
        print("本地调度已停止。")


if __name__ == "__main__":
    main()
