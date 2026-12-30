import datetime as dt
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import auto_browser_collector as browser
import collection_schedule as schedule
import login_schedule
import radar_cli
import run_radar
from collection_audit import source_paused
from collectors import public_discussions
from evidence.user_comments import sample_daily_reviews, sample_public_reviews, save_comment


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime.fromisoformat("2026-12-28T09:20:00+08:00")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        workspace = patch.object(radar_cli, "BASE_WORKSPACE", self.root)
        workspace.start()
        self.addCleanup(workspace.stop)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        radar_cli.init_db(self.conn)
        self.limits = schedule.login_limits(ROOT)
        env = patch.dict(os.environ, MR_BATCH_ID="", RADAR_SLOT="manual", MR_WINDOW_END=self.now.isoformat())
        env.start()
        self.addCleanup(env.stop)

    def test_every_target_once_each_day_retries_repeat_the_same_set(self):
        for size in (0, 1, 2, 4, 12, 48, 100, 231):
            pool = list(range(size))
            actual = []
            for slot in schedule.SLOTS:
                with patch.dict(os.environ, RADAR_SLOT=slot):
                    rows = schedule.window_targets(pool, "apps", self.now)
                    self.assertEqual(rows, schedule.window_targets(pool, "apps", self.now))
                    actual.extend(rows)
            self.assertEqual(sorted(actual), pool)
            self.assertEqual(schedule.window_targets(pool, "apps", self.now), pool)
        with patch.dict(os.environ, RADAR_SLOT=schedule.SLOTS[0]):
            self.assertNotEqual(schedule.window_targets(pool, "apps", self.now),
                                schedule.window_targets(pool, "apps", self.now + dt.timedelta(days=1)))

    def test_scheduled_light_run_includes_registered_products(self):
        with patch.dict(os.environ, RADAR_SLOT=schedule.SLOTS[1]), patch.object(run_radar, "run_script", return_value=0) as run:
            self.assertEqual(run_radar.main(["run-market"]), 0)
            run.assert_any_call("radar_cli.py", ["collect-product-feedback", "--daily-sample"])

    def test_local_scheduler_skips_sleep_and_keeps_restricted_source_paused(self):
        clock = self.now
        calls = []

        def wait(delay):
            nonlocal clock
            self.assertGreater(delay, 0)
            clock += dt.timedelta(seconds=delay, hours=5)

        def capture(**kwargs):
            calls.append((kwargs["scheduled_at"].hour, kwargs["targets"]))
            kwargs["paused"].add("xianyu" if len(calls) == 1 else "chanmama")

        login_schedule.run_schedule(now=lambda: clock, wait=wait, collect=capture)
        self.assertEqual(calls, [(9, ["xianyu", "chanmama"]), (15, ["chanmama"])])

    def test_hourly_plans_sum_to_configured_limits_every_day(self):
        for delta in range(365):
            date = self.now.date() + dt.timedelta(days=delta)
            plan = schedule.login_plan(self.limits, date)
            for name, hourly in plan.items():
                self.assertEqual(len(hourly), 24)
                self.assertEqual(sum(hourly), self.limits[name])
                self.assertTrue(all(n >= 0 for n in hourly))
                if self.limits[name]:
                    self.assertLess(max(hourly[:6]), min(hourly[18:23]))

    def test_public_reviews_over_200_kept_and_duplicates_removed(self):
        rows = [dict(channel="App Store", comment_id=str(i), parent_url="https://apps.apple.com/cn/app/id1",
                     content=f"new {i}", commented_at=self.now.isoformat()) for i in range(245)]
        self.assertEqual(len(sample_public_reviews(rows + rows)), 245)
        save_comment(self.conn, rows[0])
        selected, counts = sample_daily_reviews(self.conn, rows + rows, as_of=self.now)
        self.assertEqual((len(selected), counts["review_rows_after_dedup"]), (244, 244))

    def test_zero_gap_does_not_limit_public_signals(self):
        def fetch(url):
            if "algolia" not in url:
                return {"items": []}
            return {"hits": [dict(objectID=str(i), title=f"Ask HN: Which tool for project {i}?",
                                  created_at=self.now.isoformat()) for i in range(73)]}
        for expected in (73, 0):
            result = public_discussions.collect_discussions(self.conn,
                {"Hacker News": 0, "GitHub": 0, "Stack Overflow": 0}, lambda _: list, fetch=fetch)
            self.assertEqual(result["Hacker News"]["new_signals"], expected)

    def test_store_pagination_and_rate_limit_preserve_new_rows_then_pause(self):
        def page(first):
            entries = [{"id": {"label": str(i)}, "content":{"label": "comment " + str(i)},
                        "im:rating":{"label":"3"}, "updated":{"label":self.now.isoformat()}}
                       for i in range(first, first + 50)]
            return io.BytesIO(json.dumps({"feed": {"entry": entries}}).encode())
        with patch.dict(os.environ, MR_BATCH_ID="first"), patch("radar_cli.urllib.request.urlopen",
                side_effect=[page(1), page(51), HTTPError("https://example.org", 429, "limit", {}, None)]) as get:
            self.assertEqual(len(radar_cli.fetch_appstore_reviews("1", strict=True)), 100)
            self.assertTrue(source_paused(self.root, "App Store"))
            self.assertEqual(radar_cli.fetch_appstore_reviews("2", strict=True), [])
            self.assertEqual(get.call_count, 3)
            with patch.dict(os.environ, MR_BATCH_ID="second"):
                self.assertFalse(source_paused(self.root, "App Store"))

    def login_rows(self, channel, start=0):
        return [dict(channel=channel, category="test", query_term="test", title=f"test {i}", content=str(i),
                     author="seller", m1="", m2="", price="", url=f"https://example.org/{i}", pub="")
                for i in range(start, start+130)]

    def test_login_windows_reach_limit_without_double_count_on_retry(self):
        for name, channel in (("xianyu", "闲鱼真实交易(自动抓包)"), ("chanmama", "蝉妈妈抖音数据(自动抓包)")):
            counts = []
            for hour in range(24):
                now = self.now.replace(hour=hour)
                with patch.object(browser, "market_now", return_value=now):
                    rows = self.login_rows(channel, hour*130)
                    counts.append(browser.save_login_records(self.conn, rows, self.limits, [name]))
                    self.assertEqual(browser.save_login_records(self.conn, rows, self.limits, [name]), 0)
            self.assertEqual(counts, schedule.login_plan(self.limits, self.now.date())[name])
            self.assertEqual(sum(counts), 200)
            self.assertGreater(sum(counts[18:24]), sum(counts[:6]))
            self.assertGreater(len(set(counts)), 1)
        self.assertEqual(schedule.login_remaining(self.conn, self.limits, self.now.replace(hour=23)),
                         {"chanmama": 0, "xianyu": 0, "xhs": 0})
        tomorrow = self.now + dt.timedelta(days=1)
        self.assertGreater(schedule.login_remaining(self.conn, self.limits, tomorrow)["xianyu"], 0)

    def test_missed_windows_and_duplicate_rows_do_not_create_a_burst(self):
        rows = self.login_rows("闲鱼真实交易(自动抓包)")
        with patch.object(browser, "market_now", return_value=self.now.replace(hour=20)):
            self.assertEqual(browser.save_login_records(self.conn, [rows[0]] * 70, self.limits, ["xianyu"]), 1)
            hour = schedule.login_plan(self.limits, self.now.date())["xianyu"][20]
            self.assertEqual(browser.save_login_records(self.conn, rows, self.limits, ["xianyu"], consumer_once=True),
                             hour + hour // 2 - 1)
            self.assertEqual(browser.save_login_records(self.conn, rows, self.limits, ["xianyu"]), 0)
            self.assertEqual(browser.save_login_records(self.conn, self.login_rows("小红书"), self.limits, ["xhs"]), 0)
