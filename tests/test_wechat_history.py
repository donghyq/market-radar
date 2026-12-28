from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import backfill_wechat as history
from collection_metrics import eligibility, signal_quality
from rules.classification import default_classifier


NOW = datetime.fromisoformat("2026-12-28T08:00:00+08:00")
STAMP = "Fri, 03 May 2024 06:30:00 GMT"
TITLE = "独立开发者如何管理开源浏览器插件"
ACCOUNT = "软件观察"
BIZ = "abcd1234"


def link(mid, idx=1, biz=BIZ):
    return f"https://mp.weixin.qq.com/s?__biz={biz}&mid={mid}&idx={idx}&sn=" + "a" * 32


def article(mid, title=TITLE, stamp="2024-05-03", name=ACCOUNT):
    body = f"第{mid}版开源浏览器插件支持自动备份网页，修复跨设备同步文件时的兼容问题。"
    return history.Article(name, link(mid), title, stamp, "wechat_author_date", body, excerpt=True)


def item(mid, idx=1, biz=BIZ, stamp=STAMP):
    return (f"<item><title>{TITLE}</title><link>{escape(link(mid, idx, biz))}&amp;scene=58#rd</link>"
            f"<pubDate>{stamp}</pubDate></item>")


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        history.radar_cli.init_db(self.db)

    def archive(self, body):
        path = self.folder / "source.zip"
        with ZipFile(path, "w") as archive:
            archive.comment = b"revision"
            archive.writestr("mp_rss-revision/rss/" + ACCOUNT, f"""<rss><channel>
                <title>{ACCOUNT}</title><link>https://github.com/Aceysx/mp_rss</link>{body}</channel></rss>""")
        config = dict(w_rss_revision="revision", w_rss_accounts={ACCOUNT: BIZ})
        counts = Counter()
        return list(history.archive_items(path, config, counts)), counts

    def test_shared_time_requires_same_message_and_account(self):
        rows, counts = self.archive(item(1) + item(1, 2) + item(2, biz="fake") + item(3, stamp="invalid"))
        self.assertEqual([row.url for row in rows], [link(1), link(1, 2)])
        self.assertEqual(counts["invalid"], 2)
        rows, counts = self.archive(item(1) + item(2))
        self.assertFalse(rows)
        self.assertEqual(counts["ambiguous_batch_time"], 2)
        with self.assertRaises(ValueError):
            self.archive("<!ENTITY bogus>")

    def test_short_link_requires_pinned_author_index_and_preserves_day(self):
        path = self.folder / "articles.json"
        short = "https://mp.weixin.qq.com/s/abcdefghijklm123"
        data = json.dumps([dict(date="2026-12-07", title=TITLE, source_url=url)
                           for url in (short, link(1, biz="wrong"), short.replace("mp.weixin", "example"))]).encode()
        account = dict(name=ACCOUNT, biz=BIZ, sha256=hashlib.sha256(data).hexdigest())
        counts = Counter()
        path.write_bytes(data)
        rows = list(history.author_items(path, account, counts))
        self.assertEqual([(row.url, row.stamp) for row in rows], [(short, "2026-12-07")])
        self.assertEqual(counts["invalid"], 2)
        path.write_bytes(data + b" ")
        with self.assertRaises(ValueError):
            list(history.author_items(path, account, counts))

    def test_72h_boundary_date_only_and_future_do_not_displace_live_search(self):
        rows = [article(i, stamp=stamp) for i, stamp in enumerate((
            "2026-12-25T07:59:59+08:00", "2026-12-25T08:00:00+08:00", "2026-12-25",
            "2026-12-24", "2027-01-01", "2020-01-01"))]
        counts = Counter()
        selected = list(history.candidates(rows, NOW.replace(day=25), counts))
        self.assertEqual([pair[0] for pair in selected], [rows[0], rows[3]])
        self.assertEqual(counts, {"live_or_future": 3, "invalid_or_old": 1})

    def test_recent_year_and_publisher_rotation_before_second_pick(self):
        rows = [article(1, stamp="2024-01-01"), article(2, stamp="2024-03-01"),
                article(3, name="工具"), article(4, stamp="2026-01-01")]
        ordered = [row for row, _ in history.balanced((row, "开发工具") for row in rows)]
        self.assertEqual(ordered[0], rows[3])
        self.assertEqual(set(ordered[1:3]), {rows[1], rows[2]})
        self.assertEqual(ordered[-1], rows[0])

    def test_target_excludes_search_hits_deduplicates_and_replays_without_live_additions(self):
        history.radar_cli.insert_signal(self.db, history.CHANNEL, "公开检索", "", "", "历史检索记录", "", ACCOUNT,
                                        "", "", "", "https://weixin.sogou.com/link?url=old", observed_at=NOW.isoformat())
        title = "如何为自托管开源浏览器插件增加一键备份功能"
        rows = [article(1, title, "2024-05-04"), article(1, "同一篇文章的其他标题介绍开源插件"),
                article(2, title + "！"), article(3, title + "｜软件观察"),
                article(4, "限时优惠立即抢购开源浏览器插件"), article(5, "无关的短篇小说剧情精选"),
                article(6, "通过 ComfyUI 工作流生成设计图", "2024-05-01T23:00:00+00:00")]
        with patch.object(history, "history", return_value=rows) as reader:
            report = history.backfill(self.db, self.folder, target=2)
            repeat = history.backfill(self.db, self.folder, target=2)
            self.assertEqual(reader.call_count, 1)
        self.assertEqual(report["direct_before"], 0)
        self.assertEqual(report["history_added"], 2)
        self.assertEqual(repeat["history_added"], 0)
        saved = [dict(row) for row in self.db.execute("SELECT * FROM raw_signals WHERE source_tier=?", (history.TIER,))]
        self.assertEqual([r["source_url"] for r in saved], [link(1), link(6)])
        self.assertEqual([r["published_time_precision"] for r in saved], ["date", "timestamp"])
        self.assertEqual(saved[1]["published_at"], "2024-05-02")
        self.assertEqual([eligibility(r, r["observed_at"]) for r in saved], ["unknown_time", "outside_window"])
        self.assertTrue(all(signal_quality(r)["evidence"] == "context" and r["content"] for r in saved))

    def test_titles_and_syndicated_passages_cannot_meet_target(self):
        first = article(1)
        only = history.Article(ACCOUNT, link(3), "开源编辑器支持一键生成完整代码", "2024-05-05", "wechat_author_date")
        other = history.Article("另一作者", link(2), "云办公插件更新改善用户体验",
                                "2024-05-02", "wechat_author_date", "另一段简介 … " + first.body, excerpt=True)
        with patch.object(history, "history", return_value=[only, first, other]):
            report = history.backfill(self.db, self.folder, target=2)
            self.assertEqual(report["direct_after"], 1)
            self.assertEqual(report["rejected"]["title_only"], 1)
            self.assertEqual(report["rejected"]["duplicate_passage"], 1)
            self.assertEqual(history.qualified_count(self.db), 1)
            self.assertEqual(history.backfill(self.db, self.folder, target=2)["history_added"], 0)

    def test_generic_translate_does_not_steal_article_topic(self):
        rules = default_classifier()
        products = rules.product_index([("notion:translate", "Translate", {"title": "Translate"}, True)])
        record = {"title": "Index-Translate 多模态翻译模型", "category": rules.topic_labels["ai"]}
        result = rules.classify(record, products)
        self.assertEqual(result["product_id"], "")
        self.assertEqual(result["topic_id"], "ai")
        self.assertEqual(rules.classify(record, products, source_product="notion:translate")["product_id"],
                         "notion:translate")
