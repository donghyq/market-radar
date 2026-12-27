import datetime as dt
import gzip
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch, call
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import run_radar
import collection_audit as audit
import collection_metrics as metrics
import check_collection
import discovery_scanner
import frontier_events
import hosted_payloads
import radar_cli
from collectors import appinn_collector, consumer_sources, public_app_stores, public_discussions
from evidence.user_comments import save_comment
from signal_time import market_now


class CollectionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        radar_cli.init_db(self.conn)
        env = patch.dict(os.environ, MR_BATCH_ID="run-1", MR_WINDOW_END="2026-12-26T23:59:26+08:00",
                         RADAR_SLOT="0 10 * * *", MR_SCOPE="market")
        env.start()
        self.addCleanup(env.stop)

    def test_market_only_restores_once_and_skips_full_jobs(self):
        with patch.object(run_radar, "run_script", return_value=0) as run:
            self.assertEqual(run_radar.main(["run-market", "--publish-comments"]), 0)
        self.assertEqual(run.call_args_list, [
            call("radar_cli.py", ["restore-published-comments"]), call("auto_discover_ideas.py"),
            call("radar_cli.py", ["update-market", "--daily-sample"]), call("radar_cli.py", ["export", "--publish-comments"])])
        self.assertEqual(audit.batch_id(), "run-1")

    def test_cross_midnight_repeat_and_restore(self):
        stamp = "2026-12-26T16:01:23+00:00"
        day = dt.date(2026, 12, 27)
        args = (self.conn, "V2EX", "公开讨论", "工具", "需求", "测试工具求助", "sample", "author",
                "", "", "", "https://www.v2ex.com/t/99")
        with patch("radar_cli.observed_now", return_value=stamp):
            self.assertTrue(radar_cli.insert_signal(*args, source_published_at="2026-12-26T14:00:00Z"))
        with patch("radar_cli.observed_now", return_value="2026-12-27T01:02:03Z"):
            self.assertFalse(radar_cli.insert_signal(*args))
        restored = list(args)
        restored[5] = "历史归档"
        restored[-1] = "https://www.v2ex.com/t/111"
        self.assertTrue(radar_cli.insert_signal(*restored, observed_at=stamp, signal_id=1000,
                                               source_published_at="2026-12-26T14:00:00Z"))
        comment = dict(channel="V2EX", comment_id="20", parent_url=args[-1], content="time example", observed_at=stamp)
        save_comment(self.conn, comment)
        save_comment(self.conn, {**comment, "comment_id": "21", "content": "history"}, imported=True)
        for batch in ("run-1", "run-1", "run-2"):
            os.environ["MR_BATCH_ID"] = batch
            audit.write_collection_coverage(self.root, "market", {"sources": {"V2EX": {"successful_requests": 1}}})
            with patch("collection_metrics.observed_now", return_value=stamp):
                metrics.finish_batch(self.conn, self.root, public=True)
        self.assertEqual(len(list((self.root / "data/coverage/2026-12-26/runs").glob("*/market.json"))), 2)
        totals = metrics.report(self.root, day)["days"]
        self.assertEqual(totals["2026-12-26"]["signals"], {})
        self.assertEqual(totals["2026-12-27"]["signals"], {"V2EX": 1})
        self.assertEqual(totals["2026-12-27"]["comments"], {"V2EX": 1})
        self.assertEqual(metrics.report(self.root, day, set())["days"]["2026-12-27"]["signals"], {})
        self.assertEqual(metrics.allocation(self.root, day)["V2EX"], 7)
        self.assertEqual(metrics.dashboard_status(self.root)["changed"], stamp)
        self.assertEqual(metrics.dashboard_status(self.root)["new_signals"], 0)
        self.assertEqual(metrics.allocation(self.root, day, "comments")["App Store"], 12)

    def test_recency_boundaries_and_static_catalog(self):
        now = market_now()
        row = dict(is_noise=0, source_url="https://example.org/topic", channel="V2EX")
        for hours, result in ((-1, "outside_window"), (24, "24h"), (72, "72h"), (73, "outside_window")):
            row["source_published_at"] = (now-dt.timedelta(hours=hours)).isoformat()
            self.assertEqual(metrics.eligibility(row, now.isoformat()), result)
        row["source_published_at"] = "2026-12-26"
        self.assertEqual(metrics.eligibility(row, now.isoformat()), "unknown_time")
        row["channel"] = "AppStore应用(实时API)"
        self.assertEqual(metrics.eligibility(row, now.isoformat()), "excluded")

    def test_one_large_platform_fails_even_when_volume_passes(self):
        days = {str(i): dict(signals={"B站": 30}, fresh=30, comments={"App Store": 80}) for i in range(7)}
        failures = metrics.evaluate(days)["failures"]
        self.assertIn("七天平台贡献失衡", failures)
        self.assertIn("评论增量或平台覆盖不足", failures)
        for day in days.values():
            day.update(signals={s: 6 for s in metrics.SIGNAL_SOURCES}, comments={s: 10 for s in metrics.COMMENT_SOURCES})
        self.assertEqual(metrics.evaluate(days)["failures"], [])
        self.assertEqual(metrics.platform(dict(channel="GitHub Issues")), "GitHub")

    def test_comment_budget_caps_new_samples_not_source_updates(self):
        rows = [dict(channel="App Store", comment_id=str(i), parent_url="https://apps.apple.com/cn/app/id1",
                     content=f"new {i}") for i in range(4)]
        save_comment(self.conn, rows[3])
        counts = {}
        selected = metrics.sample_budget(self.conn, rows, {"App Store": 1}, counts)
        self.assertEqual(selected, [rows[0], rows[3]])
        self.assertEqual(counts["deferred_by_budget"], 2)

    def test_same_allowance_per_source_with_room_for_later_windows(self):
        today = market_now().date()
        for slot, amount in (("20 1 * * *",4), ("20 6 * * *",6), ("0 10 * * *",8)):
            self.assertEqual(set(metrics.allocation(self.root, today, slot=slot).values()), {amount})
        self.assertEqual(set(metrics.allocation(self.root, today, "comments").values()), {12})
        budget = {"Hacker News": 5}
        selected = [dict(channel="Hacker News", comment_id=str(i)) for i in range(10)]
        self.assertEqual(len(metrics.sample_budget(self.conn, selected, budget, {})), 3)
        self.assertEqual(len(metrics.sample_budget(self.conn, selected[3:], budget, {})), 2)
        self.assertEqual(len(metrics.sample_budget(self.conn, selected[5:], budget, {})), 0)

    def test_frontier_balances_publishers_and_never_refreshes_offline(self):
        events = [dict(source=source, source_type="hn_story" if source=="HN" else "official_rss",
                       url=f"https://example.org/{source}/{n}", published_at=f"2026-12-{n+1:02d}")
                  for source in ("HN", "A", "B", "C") for n in range(7)]
        ranked = frontier_events.deduplicate_and_rank(events)
        self.assertEqual([sum(e["source"]==s for e in ranked) for s in ("HN","A","B","C")], [4]*4)
        self.assertEqual(len({e["source"] for e in ranked[:4]}), 4)
        path = self.root / "frontier.json"
        payload = json.dumps({"items": ranked, "generated_at":"2026-12-22"})
        path.write_text(payload, encoding="utf-8")
        self.assertFalse(frontier_events.run(path, offline=True)["updated"])
        self.assertEqual(path.read_text("utf-8"), payload)

    def test_receipts_count_only_distinct_online_content(self):
        for i, (ident, online, content) in enumerate([("A",True,True), ("A",True,True), ("B",False,True),
                                                       ("C",True,False), ("D",True,True)]):
            audit.write_json(self.root / f"delivery-{i}.json", dict(day="2026-12-26", batch_id=ident,
                                                                    online=online, new_content=content))
        counts = check_collection.delivery_counts(self.root, market_now().date())
        self.assertEqual(counts["2026-12-26"], 2)
        self.assertEqual(counts["2026-12-25"], 0)

    def test_discussions_filter_duplicates_age_and_author(self):
        stamp = "2026-12-26T13:00:00Z"
        def fetch(url):
            if "stackexchange" in url:
                return {"items": [dict(question_id=22, link="https://stackoverflow.com/questions/22/test",
                                       creation_date=int(dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()),
                                       title="Excel &amp; task", tags=["excel"])]}
            if "github.com" in url:
                return {"items": [dict(title="Add workflow", created_at=stamp, user={"login":"Alice"},
                                       html_url="https://github.com/foo/bar/issues/12")]}
            return {"hits": [dict(objectID="123", title="Ask HN: Which tool?", created_at=stamp),
                             dict(objectID="124", title="Ask HN: Which tool?", created_at="2025-01-01T00:00:00Z")]}
        for expected in (1, 0):
            result = public_discussions.collect_discussions(self.conn, metrics.allocation(self.root, market_now().date()),
                                                            lambda _: list, fetch=fetch)
            self.assertEqual([r["new_signals"] for r in result.values()], [expected]*3)

    def test_incremental_market_coverage_with_nested_statuses(self):
        config = dict(taptap=[("test","1")], google_play=[], steam=[], jd=[], notion=[], wechat=[])
        def fake_tap(conn, targets, *, review_sample, audit):
            audit.append(dict(target="1", status="parse_error"))
            return [(0, 0)]
        def discussions(conn, remaining, sampler):
            rows = [dict(channel="Hacker News",comment_id=str(i),commented_at="2026-12-26T13:00:00Z")
                    for i in range(9)]
            for _ in range(2):
                self.assertEqual(len(sampler("Hacker News")(rows)), 3)
            return {"Hacker News": {"new_signals":0, "review_rows_added":0}}
        with (patch.object(discovery_scanner, "BASE_DIR", self.root),
              patch.object(discovery_scanner, "consumer_queries", return_value=config),
              patch.object(discovery_scanner, "collect_taptap", side_effect=fake_tap),
              patch.object(discovery_scanner, "scan_broad_wechat_and_web", return_value=0),
              patch.object(discovery_scanner, "scan_v2ex_pain_points", return_value=(0, 0)),
              patch.object(discovery_scanner, "collect_discussions", side_effect=discussions),
              patch.object(discovery_scanner, "collect_appinn", return_value=(0, 0)),
              patch.object(discovery_scanner, "scan_broad_appstore") as app):
            discovery_scanner.collect_discovery(self.conn)
            app.assert_not_called()
        result = json.loads((audit.run_folder(self.root) / "market.json").read_text("utf-8"))
        self.assertEqual(result["sources"]["TapTap"]["targets"][0]["status"], "parse_error")
        self.assertEqual(result["sources"]["Hacker News"]["review_rows_sampled"], 6)
        self.assertEqual(result["review_window_end"], os.environ["MR_WINDOW_END"])

    def test_appinn_fills_gaps_with_recent_software_topics_only(self):
        stamp = "2026-12-26T05:00:00Z"
        ask = {"id": 5, "category_id": 7, "created_at": stamp}
        latest = [ask, {"id": 6, "category_id": 5, "created_at": stamp},
                  {"id": 7, "category_id": 10, "created_at": stamp},
                  {"id": 8, "category_id": 6, "created_at": "2026-01-01T00:00:00Z"}]
        def fetch(path):
            if path in (appinn_collector.ASK_PATH, "/latest.json"):
                return {"topic_list": {"topics": [ask] if path == appinn_collector.ASK_PATH else latest}}
            topic_id = int(path.rsplit("/", 1)[-1].split(".")[0])
            return dict(id=topic_id, title=f"软件工具 {topic_id}", post_stream={"posts": [
                dict(post_number=1, created_at=stamp, cooked="<p>工具</p>")]})
        with patch.object(appinn_collector, "fetch_json", side_effect=fetch) as get, patch("time.sleep"):
            self.assertEqual(appinn_collector.collect_appinn(self.conn, new_limit=2), (2, 0))
        self.assertEqual([c.args[0] for c in get.call_args_list[2:]], ["/t/topic/5.json", "/t/topic/7.json"])

    def test_rate_limit_stops_remaining_appinn_requests(self):
        topics = [{"id": n, "created_at": "2026-12-26T05:00:00Z"} for n in range(4)]
        responses = [{"topic_list": {"topics": topics}}, HTTPError("https://example.org",429,"limit",{},None)]
        checks = []
        with patch.object(appinn_collector, "fetch_json", side_effect=responses) as fetch:
            appinn_collector.collect_appinn(self.conn, audit=checks)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(checks[-1]["status"], "http_429")

    def test_google_play_stops_after_rate_limit_and_steam_checks_product_id(self):
        audit = []
        def restricted(url):
            raise HTTPError(url, 429, "limited", {}, None)
        self.assertEqual(list(public_app_stores.collect_google_play(
            self.conn, [("tools", "a.test"), ("tools", "b.test")], fetch=restricted, audit=audit)), [])
        self.assertEqual([r["status"] for r in audit], ["http_429"])
        items = [("11", "Unrelated result", "", ""), ("12", "Desktop tool", "", "")]
        with patch.object(consumer_sources, "steam_items", return_value=items), \
                patch.object(consumer_sources, "fetch_steam_reviews", return_value=[]) as reviews:
            rows = list(consumer_sources.collect_steam(self.conn, [], focus={"tool": "12", "other": "13"},
                                                       offset=0, fetch=lambda url: ""))
        self.assertEqual(rows, [(1, 0)])
        self.assertEqual(reviews.call_args.args[1], "12")

    def test_taptap_multiple_types_and_invalid_target(self):
        schema = {"@type":["VideoGame","MobileApplication"],"name":"game","@id":"https://www.taptap.cn/app/1"}
        page = '<script type="application/ld+json">' + json.dumps(schema) + '</script>'
        checks = []
        result = list(public_app_stores.collect_taptap(self.conn, [("g","1"),("g","2")],
                                                        fetch=lambda _: page, audit=checks))
        self.assertEqual(result, [(1, 0)])
        self.assertEqual([r["status"] for r in checks], ["empty", "parse_error"])

    def test_gzip_rss_and_blank_api_base(self):
        rss = "<rss><channel></channel></rss>"
        with patch("urllib.request.urlopen", return_value=io.BytesIO(gzip.compress(rss.encode()))):
            self.assertEqual(frontier_events._http_get_text("https://example.org"), rss)
        with (patch.dict(os.environ, DEEPSEEK_API_BASE="", DEEPSEEK_API_KEY="fixture"),
              patch("urllib.request.urlopen", side_effect=TimeoutError) as request):
            self.assertIsNone(frontier_events.analyze_event_with_deepseek({}, []))
            self.assertEqual(request.call_args.args[0].full_url, "https://api.deepseek.com/v1/chat/completions")

    def test_shards_roundtrip_corruption_and_cleanup(self):
        path = self.root / "data/hosted-market.json"
        text = json.dumps({"signals":["汉字💡"]*90}, ensure_ascii=False)
        hosted_payloads.write_payload(path, text, limit=300)
        self.assertEqual(hosted_payloads.read_payload(path), text)
        next(path.parent.glob("*-part-*")).write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            hosted_payloads.read_payload(path)
        hosted_payloads.write_payload(path, "{}")
        self.assertFalse(list(path.parent.glob("*-part-*")))

    def test_watchdog_requires_matching_slot(self):
        now = dt.datetime.fromisoformat("2026-12-26T10:50:00+08:00")
        self.assertEqual(check_collection.expected_run(now)[1], "20 1 * * *")
        with self.assertRaises(ValueError):
            check_collection.find_run(self.root, now)


if __name__ == "__main__":
    unittest.main()
