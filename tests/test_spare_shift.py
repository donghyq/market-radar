import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "team-toolkit"))

import spare_shift


class SpareShiftTest(unittest.TestCase):
    def test_extract_check_command_from_issue_body(self):
        body = (
            "## 1. 目标\n修复解析边界\n\n"
            "## 3. 自动验收命令（Checks，必填）\n"
            "> 只有跑通以下命令，Agent 才能提交 PR。\n"
            "```bash\n"
            "# 先跑单测\n"
            "python3 -m unittest discover -s tests\n"
            "python3 scripts/verify_ci.py --max-docs-kb 1500\n"
            "```\n"
        )
        cmd = spare_shift.extract_check_command(body)
        self.assertEqual(
            cmd,
            "python3 -m unittest discover -s tests && python3 scripts/verify_ci.py --max-docs-kb 1500",
        )

    def test_fetch_ready_issues_filters_locked_and_sorts_priority(self):
        payload = [
            {"number": 10, "title": "普通任务", "labels": [{"name": "agent-ready"}], "createdAt": "2026-12-06T01:00:00Z"},
            {"number": 11, "title": "已锁定任务", "labels": [{"name": "agent-ready"}, {"name": "agent-working"}], "createdAt": "2026-12-05T01:00:00Z"},
            {"number": 12, "title": "紧急任务", "labels": [{"name": "agent-ready"}, {"name": "P0"}], "createdAt": "2026-12-07T01:00:00Z"},
            {"number": 13, "title": "已提PR任务", "labels": [{"name": "agent-ready"}, {"name": "agent-pr-ready"}], "createdAt": "2026-12-04T01:00:00Z"},
        ]
        fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.object(spare_shift, "run_cmd", return_value=fake):
            ready = spare_shift.fetch_ready_issues("donghyq/market-radar")
        self.assertEqual([it["number"] for it in ready], [12, 10])

    def test_build_shift_brief_and_handoff_comment(self):
        issue = {
            "number": 15,
            "title": "补全单测",
            "url": "https://github.com/donghyq/market-radar/issues/15",
            "body": "给评分函数补边界测试",
            "comments": [
                {"author": {"login": "teammate"}, "createdAt": "2026-12-07T10:00:00Z", "body": "已试过方案A不行，请走方案B"},
            ],
        }
        brief = spare_shift.build_shift_brief(issue, "donghyq/market-radar", "agent/issue-15", "python3 -m unittest")
        self.assertIn("Issue #15", brief)
        self.assertIn("已试过方案A不行，请走方案B", brief)
        self.assertIn("仅在当前 worktree 目录内读写代码", brief)

        note = spare_shift.build_handoff_comment(
            actor="donghyq",
            branch="agent/issue-15",
            note="完成了前两项测试，第三项待补",
            pushed_wip=True,
        )
        self.assertIn("@donghyq", note)
        self.assertIn("已推送 WIP 提交", note)
        self.assertIn("agent-working", note)

    def test_ensure_worktree_creates_isolated_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "tester"], cwd=repo, check=True, capture_output=True)
            (repo / "README.md").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            wt_dir, branch = spare_shift.ensure_worktree(repo, 99)
            self.assertEqual(branch, "agent/issue-99")
            self.assertTrue(wt_dir.is_dir())
            self.assertTrue((wt_dir / "README.md").is_file())

            # Cleanup works cleanly
            subprocess.run(["git", "worktree", "remove", "--force", str(wt_dir)], cwd=repo, check=True, capture_output=True)
            self.assertFalse(wt_dir.exists())


if __name__ == "__main__":
    unittest.main()
