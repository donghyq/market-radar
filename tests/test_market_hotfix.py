from contextlib import closing, redirect_stderr
import io
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import collection_checkpoint as checkpoint
import collection_metrics as metrics
import collection_schedule as schedule
import discovery_scanner as scanner
import radar_cli
import run_radar
from collection_audit import run_folder, write_json
from evidence.user_comments import save_comment
from market_tasks import MarketTasks
from signal_time import market_now


class MarketHotfixTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        workspace = patch.object(radar_cli, "BASE_WORKSPACE", self.root)
        workspace.start()
        self.addCleanup(workspace.stop)
        self.batch = "actions-13"
        env = patch.dict(os.environ, MR_BATCH_ID=self.batch, RADAR_RUN_ID=self.batch,
                         MR_WINDOW_END="2026-12-30T01:38:06+08:00", MR_SCOPE="market", RADAR_SLOT=schedule.SLOTS[2])
        env.start()
        self.addCleanup(env.stop)
        self.db = radar_cli.get_conn(self.root / "db/market.db")
        self.addCleanup(self.db.close)
        radar_cli.init_db(self.db)

    def test_rotation_and_limited_retries_even_when_every_source_is_below_goal(self):
        feeds = [f"feed-{i}" for i in range(44)]
        gaps = dict.fromkeys(feeds, 10)
        daily = []
        for cron in schedule.SLOTS:
            with patch.dict(os.environ, RADAR_SLOT=cron):
                assigned, retries = schedule.scheduled_feeds(self.root, feeds, gaps, market_now())
                daily.extend(assigned)
                self.assertFalse(retries)
        self.assertCountEqual(daily, feeds)
        self.assertEqual(len(assigned), 16)
        earlier = [name for name in feeds if name not in assigned]
        statuses = ["network", "http_429", "read", "timeout", "http_502", "http_403", "empty", "timeout", "network"]
        previous = run_folder(self.root).parent
        for ident, sources in [("first", dict(zip(earlier, statuses))), ("second", {earlier[0]: "network"})]:
            write_json(previous / ident / "market.json", dict(
                batch_id=ident, scheduled=schedule.SLOTS[0], sources={k: dict(status=v) for k, v in sources.items()}))
        normal, retries = schedule.scheduled_feeds(self.root, feeds, gaps, market_now())
        self.assertEqual(normal, assigned)
        self.assertEqual(len(retries), 3)
        self.assertTrue(set(retries) <= {earlier[i] for i in (3, 4, 7, 8)})
        with patch.dict(os.environ, RADAR_SLOT="manual"):
            self.assertEqual(schedule.scheduled_feeds(self.root, feeds, gaps, market_now()), (feeds, []))

    def test_interrupted_writer_cannot_publish_but_cleaned_partial_batch_can(self):
        for exit_code in (124, 3):
            commands = []

            def run(name, args=None):
                step = args[0] if args else name
                commands.append(step)
                return exit_code if step == "update-market" else 0

            with patch.object(run_radar, "ROOT", self.root), patch.object(run_radar, "run_script", side_effect=run):
                code = run_radar.main(["run-market", "--publish-comments", "--allow-partial"])
            progress = self.root / ".market-radar/progress" / f"{self.batch}.json"
            if exit_code == 124:
                self.assertEqual(code, 124)
                self.assertTrue(progress.is_file())
                self.assertNotIn("export", commands)
            else:
                self.assertEqual(code, 0)
                self.assertFalse(progress.exists())
                self.assertNotIn("auto_discover_ideas.py", commands)
                self.assertIn("export", commands)

    def test_parallel_writers_share_one_database_and_deduplicate(self):
        simultaneous = Barrier(4, timeout=5)

        def visit(db):
            simultaneous.wait()
            added = radar_cli.insert_signal(db, "V2EX", "公开讨论", "工具", "需求", "测试工具求助", "内容",
                                            "作者", "", "", "", "https://www.v2ex.com/t/99")
            return {"inserted": int(added)}

        tasks = [[(str(n), visit)] for n in range(4)]
        runner = MarketTasks(self.db, market_now())
        results = runner.run(tasks)
        self.assertFalse(runner.failed)
        self.assertEqual(sum(item["inserted"] for item in results.values()), 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM collection_additions").fetchone()[0], 1)
        self.assertEqual(len(runner.timings), 4)
        self.assertEqual(self.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_reloading_known_legacy_reviews_skips_comment_scan(self):
        args = (self.db, "AppStore中国区差评(实时API)", "历史归档", "工具", "关键词")
        fields = ("使用时无法保存", "作者", "", "", "", "https://apps.apple.com/cn/app/id123")
        self.assertTrue(radar_cli.insert_signal(*args, "旧评价", *fields, signal_id=5))
        with patch.object(radar_cli, "duplicate_legacy_review", return_value=True) as scan:
            self.assertFalse(radar_cli.insert_signal(*args, "旧评价", *fields, signal_id=5))
            scan.assert_not_called()
            self.assertFalse(radar_cli.insert_signal(*args, "另一条评价", *fields, signal_id=6))
            scan.assert_called_once()

    def test_new_runner_recovers_only_committed_public_data_and_missing_tasks(self):
        with patch.object(run_radar, "ROOT", self.root):
            progress = run_radar.BatchProgress(self.batch, dict(os.environ), True)
            progress.done.add("auto_discover_ideas.py")
            progress.save()

        def good(db):
            radar_cli.insert_signal(db, "V2EX", "公开讨论", "工具", "需求", "测试工具求助", "内容",
                                    "作者", "", "", "", "https://www.v2ex.com/t/99")
            save_comment(db, dict(channel="V2EX", comment_id="17", content="公开评论",
                                  parent_url="https://www.v2ex.com/t/99", author_id="sensitive-profile-id",
                                  author_profile_url="https://example.org/private-profile"))
            return {"signals": 1, "comments": 1}

        tasks = MarketTasks(self.db, market_now())
        with redirect_stderr(io.StringIO()):
            tasks.run([[("V2EX", good)], [("Steam", Mock(side_effect=TimeoutError()))]])
        self.assertEqual(tasks.failed, ["Steam"])
        self.assertTrue(checkpoint.save(self.root, self.batch, "tree"))
        dest = self.root / "another-runner"
        recovery = dest / ".market-radar/recovery"
        shutil.copytree(self.root / ".market-radar/recovery", recovery)
        self.assertFalse(list(recovery.rglob("*.db")))
        for batch, tree in [("other", "tree"), (self.batch, "newer-tree")]:
            with self.assertRaises(ValueError):
                checkpoint.restore(dest, batch, tree)
        checkpoint.restore(dest, self.batch, "tree")
        with patch.object(run_radar, "ROOT", dest):
            context = dict(os.environ, MR_WINDOW_END="2026-12-30T02:50:00+08:00")
            progress = run_radar.BatchProgress(self.batch, context, True)
            self.assertEqual(progress.done, {"auto_discover_ideas.py"})
            self.assertEqual(context["MR_WINDOW_END"], market_now().isoformat())
        with closing(radar_cli.get_conn(dest / "db/market.db")) as db:
            keep = Mock(side_effect=AssertionError("must not repeat"))
            retry = Mock(return_value={"signals": 0})
            runner = MarketTasks(db, market_now())
            result = runner.run([[("V2EX", keep)], [("Steam", retry)]])
            keep.assert_not_called()
            retry.assert_called_once()
            self.assertEqual(result["V2EX"]["signals"], 1)
            self.assertEqual(runner.timings["V2EX"]["status"], "resumed")
            self.assertEqual(len(metrics.inserted_items(db, True)), 2)
            row = db.execute("SELECT content,author_id,author_profile_url FROM raw_comments").fetchone()
            self.assertEqual(tuple(row), ("公开评论", "", ""))

    def test_market_channels_report_failure_and_retry_only_failed_task(self):
        config = dict(wechat=[], appstore=[], google_play=[], taptap=[], steam=[], jd=[], notion=[], public_feeds=[])
        with (patch.object(scanner, "BASE_DIR", self.root),
              patch.object(scanner, "consumer_queries", return_value=config),
              patch.object(scanner, "scan_broad_appstore", return_value=(0, 0)) as apps,
              patch.object(scanner, "scan_broad_wechat_and_web", return_value=0),
              patch.object(scanner, "scan_v2ex_pain_points", return_value=(0, 0)),
              patch.object(scanner, "collect_appinn", side_effect=[ValueError("bad feed"), (2, 3)]) as forum,
              patch.object(scanner, "collect_discussions", return_value={}),
              redirect_stderr(io.StringIO())):
            failures = []
            scanner.collect_discovery(self.db, failures=failures)
            self.assertEqual(failures, ["小众软件论坛"])
            result = scanner.collect_discovery(self.db)
            self.assertEqual(result["小众软件论坛"], 2)
            apps.assert_called_once()
            self.assertEqual(forum.call_count, 2)
        report = json.loads((run_folder(self.root) / "market.json").read_text(encoding="utf8"))
        self.assertEqual(report["failed_sources"], [])
        self.assertEqual(report["timings"]["Google Play"]["status"], "resumed")
        destination = self.root / "summary.md"
        metrics.write_market_summary(report, ["超时"], destination)
        self.assertIn("断点恢复", destination.read_text(encoding="utf8"))
        self.assertIn("超时", destination.read_text(encoding="utf8"))

    def test_directories_overlap_store_requests_and_are_read_once(self):
        barrier = Barrier(2, timeout=5)
        config = dict(wechat=[], appstore=[], google_play=[], taptap=[], steam=[], jd=[], notion=[],
                      wechat_directories={f"account-{i}": f"feed-{i}" for i in range(9)})

        def apps(*args, **kwargs):
            barrier.wait()
            return 0, 0

        def directories(root, assigned, now, *, conn):
            barrier.wait()
            return {}, dict(assigned=len(assigned), targets=[], new_signals=0, review_rows_added=0)

        with (patch.object(scanner, "BASE_DIR", self.root),
              patch.object(scanner, "consumer_queries", return_value=config),
              patch.object(scanner, "scan_broad_appstore", side_effect=apps),
              patch.object(scanner, "scan_broad_wechat_and_web", return_value=0),
              patch.object(scanner, "scan_v2ex_pain_points", return_value=(0, 0)),
              patch.object(scanner, "collect_appinn", return_value=(0, 0)),
              patch.object(scanner, "collect_discussions", return_value={}),
              patch.object(scanner.wechat_directory, "collect", side_effect=directories) as collect):
            scanner.collect_discovery(self.db)
            collect.assert_called_once()
        report = json.loads((run_folder(self.root) / "market.json").read_text(encoding="utf8"))
        self.assertIn("微信公众号目录", report["timings"])
        self.assertEqual(report["sources"]["微信公众号目录"]["pending"], 0)
