import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import collection_audit
import discovery_scanner
import radar_cli


class DiscoveryRecencyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = pathlib.Path(directory.name)
        # Cooldowns live in the workspace, independently of the SQLite database.
        for mock in (patch.object(radar_cli, "BASE_WORKSPACE", self.root),
                     patch.object(discovery_scanner, "BASE_DIR", self.root),
                     patch.dict(os.environ, MR_BATCH_ID="", MR_WINDOW_END="", RADAR_SLOT="manual")):
            mock.start()
            self.addCleanup(mock.stop)
        self.conn = radar_cli.get_conn(self.root / "radar.db")
        self.addCleanup(self.conn.close)
        radar_cli.init_db(self.conn)
        self.now = int(time.time())

    def assert_selected(self, expected):
        titles = self.conn.execute("SELECT title FROM raw_signals ORDER BY id").fetchall()
        self.assertEqual([row["title"] for row in titles], expected)

    def test_bilibili_sorts_without_a_result_cap(self):
        dates = [self.now - 800, None, self.now - 600, self.now + 600, self.now - 20, self.now - 400]
        items = [{"title": str(i), "bvid": f"BV{i}", "pubdate": date} for i, date in enumerate(dates)]
        response = json.dumps({"data": {"result": items}}).encode()
        with patch("radar_cli.urllib.request.build_opener") as build_opener:
            build_opener.return_value.open.side_effect = [io.BytesIO(), io.BytesIO(response)]
            radar_cli.collect_bilibili(self.conn, custom_queries=[("test", "test")])
        self.assert_selected(["4", "5", "2", "0", "1", "3"])

    def test_wechat_sorts_verified_recent_results_and_skips_undated(self):
        timestamps = [self.now - 800, None, self.now - 600, self.now - 20]
        blocks = []
        for index, timestamp in enumerate(timestamps):
            date = f"timeConvert('{timestamp}')" if timestamp else ""
            blocks.append(f'<div class="txt-box"><h3><a href="https://mp.weixin.qq.com/s/sample_post_{index}">'
                          f'浏览器插件新增文件同步功能第{index}期</a></h3>'
                          f'<p class="txt-info">当前版本支持跨设备备份文件并保留{index + 1}次本地恢复记录。</p>{date}</div>')
        with patch("radar_cli.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO("".join(blocks).encode())
            radar_cli.collect_wechat_sogou(self.conn, custom_queries=[("test", "test")])
        self.assert_selected([f"浏览器插件新增文件同步功能第{i}期" for i in (3, 2, 0)])

    def test_wechat_search_respects_previous_batch_cooldown_until_expiry(self):
        queries = [("test", "test")]
        with (patch.dict(os.environ, MR_BATCH_ID="earlier"),
              patch("collection_audit.observed_now", return_value="2026-12-30T08:02:49+00:00")):
            collection_audit.pause_source(self.root, "微信公众号检索", "restricted", retry_seconds=86400)
            record = collection_audit.run_folder(self.root) / "paused" / "微信公众号检索.json"
            original = record.read_bytes()

        with (patch.dict(os.environ, MR_BATCH_ID="later"),
              patch("radar_cli.urllib.request.build_opener") as opener,
              patch("collection_audit.observed_now") as clock):
            request = opener.return_value.open
            audit = []
            clock.return_value = "2026-12-31T08:02:48+00:00"
            self.assertEqual(radar_cli.collect_wechat_sogou(self.conn, queries, audit=audit), 0)
            self.assertEqual(audit, [{"status": "cooldown"}])
            request.assert_not_called()

            clock.return_value = "2026-12-31T08:02:49+00:00"
            request.return_value = io.BytesIO(b"<html></html>")
            radar_cli.collect_wechat_sogou(self.conn, queries)
            request.assert_called_once()
        self.assertEqual(record.read_bytes(), original)

    def test_v2ex_sorts_all_results_and_keeps_unknown_source_order(self):
        dates = [self.now - 800, None, "invalid", self.now - 600, self.now - 400, None, self.now - 20]
        items = [
            {"title": f"社区反馈样本{i}", "content": "工具需求", "url": f"https://example.test/{i}",
             "created": date, "replies": i % 2 * 50}
            for i, date in enumerate(dates)
        ]
        items.append({"title": "今天社区聊天", "url": "https://example.test/chat", "created": self.now - 1, "replies": 500})
        response = json.dumps(items).encode()
        with patch("discovery_scanner.urllib.request.urlopen", side_effect=lambda *args, **kw: io.BytesIO(response)):
            discovery_scanner.scan_v2ex_pain_points(self.conn)
        self.assert_selected([f"社区反馈样本{i}" for i in (6, 4, 3, 0, 1, 2, 5)])


if __name__ == "__main__":
    unittest.main()
