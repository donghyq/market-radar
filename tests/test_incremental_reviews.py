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

import radar_cli
from collection_schedule import SLOTS, window_targets
from collectors import product_feedback
from collectors.appstore_pages import scheduled_history
from evidence.user_comments import sample_daily_reviews


class IncrementalReviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        radar_cli.init_db(self.db)
        self.start = dt.datetime.fromisoformat("2026-12-30T12:00:00+08:00")
        self.env = patch.dict(os.environ, MR_BATCH_ID="batch", RADAR_SLOT=SLOTS[0],
                              MR_WINDOW_END=self.start.isoformat())
        self.env.start()
        self.addCleanup(self.env.stop)
        self.entries = [self.entry(i) for i in range(300)]
        self.calls = []

    def entry(self, i):
        return {"id": {"label": str(1000 + i)}, "content": {"label": f"评价 {i}"},
                "updated": {"label": (self.start - dt.timedelta(minutes=i + 10)).isoformat()},
                "im:rating": {"label": "5"}}

    def fetch(self, request, **kwargs):
        if "/search?" in request.full_url:
            return io.BytesIO(b'{"results":[{"trackId":123,"trackName":"fixture"}]}')
        page = int(request.full_url.split("page=")[1].split("/")[0])
        self.calls.append(page)
        if getattr(self, "failure", None) == page:
            raise HTTPError(request.full_url, 503, "unavailable", {}, None)
        entries = self.entries[(page - 1) * 50:page * 50]
        return io.BytesIO(json.dumps({"feed": {"entry": entries}}).encode())

    def visit(self, hours=0):
        self.calls.clear()
        now = self.start + dt.timedelta(hours=hours)
        history = scheduled_history(self.root, self.db, now)
        with (patch.object(radar_cli, "BASE_WORKSPACE", self.root),
              patch.object(radar_cli.urllib.request, "urlopen", side_effect=self.fetch),
              patch.dict(os.environ, MR_WINDOW_END=now.isoformat())):
            def read(app, cursor=None):
                return radar_cli.fetch_appstore_reviews(
                    app, strict=True, cursor=cursor,
                    review_sample=lambda rows: sample_daily_reviews(self.db, rows, as_of=now)[0])

            _, added = radar_cli.collect_appstore(self.db, [("测试", "工具")], fetch_reviews=read,
                                                   history=history, include_comment_count=True)
            if history:
                history.save()
        return len(self.calls), added

    def test_unchanged_shifted_and_edited_reviews_do_not_renew_full_scan(self):
        self.assertEqual(self.visit(), (6, 300))
        self.assertEqual(self.visit(1), (1, 0))
        self.entries[:0] = [self.entry(i) for i in (-3, -2, -1)]
        self.assertEqual(self.visit(2), (2, 3))
        self.assertEqual(self.visit(3), (1, 0))
        top = self.entries[0]
        top["updated"]["label"] = (self.start + dt.timedelta(hours=4)).isoformat()
        top["content"]["label"] = "编辑后的正文"
        self.assertEqual(self.visit(4), (6, 0))
        saved = self.db.execute("SELECT content FROM raw_comments WHERE comment_id='997'").fetchone()
        self.assertEqual(saved[0], "编辑后的正文")
        self.assertEqual(self.visit(35), (1, 0))
        self.entries[121] = dict(self.entries[121], id={"label": "delayed"})
        self.assertEqual(self.visit(40), (6, 1))
        state = (self.root / "data/coverage/appstore-pages.json").read_text(encoding="utf8")
        self.assertNotIn("编辑后的正文", state)

    def test_missing_archive_record_and_manual_run_force_deep_read(self):
        self.assertEqual(self.visit(), (6, 300))
        with self.db:
            self.db.execute("DELETE FROM raw_comments WHERE comment_id='1111'")
        self.assertEqual(self.visit(1), (6, 1))
        with patch.dict(os.environ, RADAR_SLOT="manual"):
            self.assertEqual(self.visit(2), (6, 0))

    def test_incomplete_or_unordered_reads_never_become_shortcuts(self):
        self.failure = 2
        self.assertEqual(self.visit(), (2, 50))
        self.failure = None
        self.assertEqual(self.visit(1), (6, 250))
        self.entries[0], self.entries[1] = self.entries[1], self.entries[0]
        self.assertEqual(self.visit(2), (6, 0))
        self.assertEqual(self.visit(3), (6, 0))
        self.entries[0], self.entries[1] = self.entries[1], self.entries[0]
        self.entries[8]["updated"]["label"] = ""
        self.assertEqual(self.visit(4), (6, 0))
        self.assertEqual(self.visit(5), (6, 0))

    def test_ordered_cutoff_retains_exact_boundary_and_ignores_damaged_hint(self):
        path = self.root / "data/coverage/appstore-pages.json"
        path.parent.mkdir(parents=True)
        path.write_text("{broken", encoding="utf8")
        self.entries = [self.entry(72 * 60 - 10 - 20 + i) for i in range(100)]
        self.assertEqual(self.visit(), (1, 21))

    def test_registered_product_uses_the_same_incremental_reader(self):
        product = dict(id="fixture", name="工具", company="甲", app_id=123)
        with (patch.object(product_feedback, "product_manifest", return_value={"products": [product]}),
              patch.object(product_feedback, "window_targets", return_value=[product]),
              patch.object(product_feedback, "enterprise_profiles", return_value={"甲": {"country": "CN"}}),
              patch.object(radar_cli, "BASE_WORKSPACE", self.root),
              patch.object(radar_cli.urllib.request, "urlopen", side_effect=self.fetch)):
            def visit():
                self.calls.clear()
                _, totals = product_feedback.collect_feedback(
                    self.db, self.root, daily=self.start, read=lambda p: {"trackId": 123, "trackName": p["name"]})
                return len(self.calls), totals["comments"]
            self.assertEqual(visit(), (6, 300))
            self.assertEqual(visit(), (1, 0))

    def test_public_workload_is_bounded_per_provider_without_losing_any_target(self):
        accounts = [dict(id=i, provider="a" if i < 201 else "b") for i in range(231)]
        for day in range(20):
            now = self.start + dt.timedelta(days=day)
            for source, pool in (("google-play", list(range(57))), ("app-store", list(range(48))),
                                 ("wechat-accounts", accounts)):
                groups = []
                for slot in SLOTS:
                    with patch.dict(os.environ, RADAR_SLOT=slot):
                        groups.append(window_targets(pool, source, now))
                        self.assertEqual(groups[-1], window_targets(pool, source, now))
                self.assertCountEqual(sum(groups, []), pool)
                if source == "wechat-accounts":
                    for provider in ("a", "b"):
                        sizes = [sum(account["provider"] == provider for account in group) for group in groups]
                        self.assertLessEqual(max(sizes) - min(sizes), 2)
                else:
                    sizes = list(map(len, groups))
                    self.assertLessEqual(max(sizes) - min(sizes), 2)
