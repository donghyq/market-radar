import io
import pathlib
import sys
import tempfile
import unittest
from threading import Barrier
from contextlib import redirect_stdout
from unittest.mock import call, patch


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import run_radar


class RadarMenuTest(unittest.TestCase):
    def test_direct_windows_and_mac_commands_dispatch_actions(self):
        with patch("run_radar.run_script", return_value=7) as runner, patch("run_radar.ensure_playwright", return_value=True):
            self.assertEqual(run_radar.main(["export-local"]), 7)
            self.assertEqual(run_radar.main(["collect-consumer-reviews"]), 7)
            self.assertEqual(run_radar.main(["xianyu-once"]), 7)
        self.assertEqual(runner.call_args_list, [
            call("radar_cli.py", ["export", "--with-comments"]),
            call("radar_cli.py", ["collect-consumer-reviews"]),
            call("auto_browser_collector.py", ["--login", "--collect", "--consumer-once"]),
        ])

    def test_daily_failure_preserves_independent_domains_and_exports_after_collection(self):
        def script(name, args=None):
            return 7 if name == "auto_discover_ideas.py" else 0
        with patch("run_radar.run_script", side_effect=script) as runner:
            self.assertEqual(run_radar.main(["run-all"]), 7)
        self.assertCountEqual(runner.call_args_list[:-2], [call("tech_radar.py"), call("frontier_events.py"), call("auto_discover_ideas.py"),
                              call("radar_cli.py", ["update-market", "--daily-sample"]),
                              call("collect_institutions.py", ["policy"]), call("collect_institutions.py", ["enterprise"])])
        self.assertEqual(runner.call_args_list[-2], call("radar_cli.py", ["collect-product-feedback", "--daily-sample"]))
        self.assertEqual(runner.call_args_list[-1], call("radar_cli.py", ["export"]))

    def test_four_daily_domains_can_collect_simultaneously(self):
        simultaneous = Barrier(4, timeout=5)
        def script(name, args=None):
            if name in ("tech_radar.py", "auto_discover_ideas.py", "collect_institutions.py"):
                simultaneous.wait()
            return 0
        with patch("run_radar.run_script", side_effect=script) as runner:
            self.assertEqual(run_radar.main(["run-all"]), 0)
        self.assertEqual(runner.call_args_list[-1], call("radar_cli.py", ["export"]))

    def test_historical_action_backfills_both_domains_then_exports(self):
        with patch("run_radar.run_script",return_value=0) as runner:
            self.assertEqual(run_radar.main(["backfill-institutions"]),0)
        self.assertCountEqual(runner.call_args_list[:-1],[call("collect_institutions.py",["policy","--history"]),
                                                         call("collect_institutions.py",["enterprise","--history"])])
        self.assertEqual(runner.call_args_list[-1],call("radar_cli.py",["export"]))

    def test_scheduled_update_keeps_partial_results_but_requires_a_fresh_export(self):
        def script(name, args):
            if name=="collect_institutions.py" and args==["policy"]:
                return 1
            return 0
        with patch("run_radar.run_script", side_effect=script) as runner:
            self.assertEqual(run_radar.main(["collect-institutions","--allow-partial"]),0)
            self.assertEqual(runner.call_args_list[-2:], [call("radar_cli.py",["collect-product-feedback"]),
                                                        call("radar_cli.py",["export"])])
        with patch("run_radar.run_script", return_value=1):
            self.assertEqual(run_radar.main(["collect-institutions","--allow-partial"]),1)

    def test_hosted_collection_restores_before_sampling_and_publishes_after(self):
        with patch("run_radar.run_script", return_value=0) as runner:
            self.assertEqual(run_radar.main(["run-all", "--allow-partial", "--publish-comments"]), 0)
        self.assertEqual(runner.call_args_list[0], call("radar_cli.py", ["restore-published-comments"]))
        self.assertEqual(runner.call_args_list[-1], call("radar_cli.py", ["export", "--publish-comments"]))

    def test_collect_then_open_local_comments(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            page = root / ".market-radar" / "index.html"

            def script(name, args=None):
                if name == "radar_cli.py" and args == ["export", "--with-comments"]:
                    page.parent.mkdir()
                    page.write_text("local workbench", encoding="utf-8")
                return 0

            with (
                patch("run_radar.ROOT", root),
                patch("run_radar.run_script", side_effect=script) as runner,
                patch("run_radar.webbrowser.open") as browser,
                patch("builtins.input", side_effect=["1", "6", "0"]),
                redirect_stdout(io.StringIO()),
            ):
                run_radar.menu()

            self.assertCountEqual(runner.call_args_list[:-2], [
                call("tech_radar.py"),
                call("frontier_events.py"),
                call("collect_institutions.py", ["policy"]), call("collect_institutions.py", ["enterprise"]),
                call("auto_discover_ideas.py"),
                call("radar_cli.py", ["update-market", "--daily-sample"]),
                call("radar_cli.py", ["collect-product-feedback", "--daily-sample"]),
            ])
            self.assertEqual(runner.call_args_list[-2:], [call("radar_cli.py", ["export"]),
                                                         call("radar_cli.py", ["export", "--with-comments"])])
            browser.assert_called_once_with(page.as_uri())

    def test_failed_export_does_not_open_previous_page(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            page = root / ".market-radar" / "index.html"
            page.parent.mkdir()
            page.write_text("old workbench", encoding="utf-8")
            with (
                patch("run_radar.ROOT", root),
                patch("run_radar.run_script", return_value=1),
                patch("run_radar.webbrowser.open") as browser,
                patch("builtins.input", side_effect=["6", "0"]),
                redirect_stdout(io.StringIO()) as output,
            ):
                run_radar.menu()

            browser.assert_not_called()
            self.assertIn("本地工作台生成失败", output.getvalue())

    def test_collect_public_comments_then_export_in_the_same_menu_option(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            page = root / ".market-radar" / "index.html"

            def run_script(name, args):
                if args == ["export", "--with-comments"]:
                    page.parent.mkdir()
                    page.write_text("local workbench", encoding="utf-8")
                return 0

            with (
                patch("run_radar.ROOT", root),
                patch("run_radar.run_script", side_effect=run_script) as runner,
                patch("run_radar.webbrowser.open") as browser,
                patch("builtins.input", side_effect=["7", "0"]),
                redirect_stdout(io.StringIO()),
            ):
                run_radar.menu()

            self.assertEqual(runner.call_args_list, [
                call("radar_cli.py", ["collect-comments"]),
                call("radar_cli.py", ["export", "--with-comments"]),
            ])
            browser.assert_called_once_with(page.as_uri())

    def test_failed_public_comment_collection_does_not_export_or_open(self):
        with (
            patch("run_radar.run_script", return_value=1) as runner,
            patch("run_radar.webbrowser.open") as browser,
            patch("builtins.input", side_effect=["7", "0"]),
            redirect_stdout(io.StringIO()) as output,
        ):
            run_radar.menu()

        runner.assert_called_once_with("radar_cli.py", ["collect-comments"])
        browser.assert_not_called()
        self.assertIn("公开评论采集失败", output.getvalue())


if __name__ == "__main__":
    unittest.main()
