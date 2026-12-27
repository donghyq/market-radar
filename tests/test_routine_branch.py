import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/prepare_routine_branch.sh"
BASH = (Path(shutil.which("git")).parent.parent / "bin/bash.exe"
        if os.name == "nt" else Path("/bin/bash"))


@unittest.skipUnless(BASH.is_file(), "requires Bash")
class PendingRoutineTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgSign", "false")
        self.commit("data/first.json", "first")
        self.git("switch", "-c", "pending")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, name, value):
        path = self.repo / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(value, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-m", value)

    def prepare(self, *, conflict=False):
        self.git("update-ref", "refs/remotes/origin/bot/daily-radar-update", "HEAD")
        self.git("switch", "main")
        self.commit("data/first.json" if conflict else "README.md", "upstream")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        return subprocess.run([str(BASH), SCRIPT.as_posix()], cwd=self.repo, capture_output=True, text=True)

    def test_previous_batch_is_an_ancestor_and_new_main_is_retained(self):
        self.commit("data/second.json", "second")
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.git("merge-base", "--is-ancestor", "pending", "HEAD")
        self.git("merge-base", "--is-ancestor", "main", "HEAD")
        self.assertEqual(self.git("show", "HEAD:data/second.json"), "second")

    def test_data_conflict_stops_before_publication(self):
        self.commit("data/first.json", "changed")
        self.assertNotEqual(self.prepare(conflict=True).returncode, 0)
        self.assertEqual(self.git("show", "pending:data/first.json"), "changed")

    def test_non_data_paths_are_rejected(self):
        self.commit("scripts/changed.py", "modified")
        self.assertNotEqual(self.prepare().returncode, 0)
        self.assertFalse((self.repo / "scripts/changed.py").exists())
