import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta
from email.utils import format_datetime
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import radar_cli
from collection_metrics import inserted_items, platform, signal_quality, wechat_summary
from collection_schedule import SLOTS, window_targets
from collectors import public_feeds, wechat_directory as directory, wechat_search as wx
from collectors.consumer_sources import consumer_queries
from persona_and_freshness import enrich_signal_rows
from signal_time import market_now


ACCOUNT = dict(name="软件观察", feed="a" * 40, biz="abcd1234")
LINK = "https://mp.weixin.qq.com/s?__biz=abcd1234&mid=123&idx=1&sn=" + "1" * 32
TITLE = "开源浏览器插件实现剪贴板管理和文件备份"
QUERIES = [("开发", "开源 插件"), ("备份", "文件 备份 同步")]


def item(title=TITLE, url=LINK, age=1, minute=None):
    stamp = market_now() - timedelta(hours=age)
    minute = minute or stamp.strftime("%Y-%m-%d %H:%M")
    return f"""<item><title>{escape(title)}</title><link>{escape(url)}</link>
    <description>解决多台电脑同步问题</description><pubDate>{format_datetime(stamp)}</pubDate>
    <content:encoded><![CDATA[<p><span>{minute}</span></p><p>不归档全文</p>]]></content:encoded></item>"""


def feed(*items):
    return f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
    <title>{ACCOUNT['name']}</title><link>{wx.index_url(ACCOUNT)}</link>{''.join(items)}</channel></rss>"""


class WeChatSearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        radar_cli.init_db(self.conn)
        for mock in (patch.object(radar_cli, "BASE_WORKSPACE", self.root),
                     patch.dict(os.environ, MR_WINDOW_END="2026-12-28T06:40:00+08:00", MR_BATCH_ID="wx-1")):
            mock.start()
            self.addCleanup(mock.stop)

    def collect(self, *items):
        return wx.collect_subscriptions(self.conn, [ACCOUNT], QUERIES, fetch=lambda _: feed(*items))

    def test_all_query_terms_with_title_priority_and_latin_boundaries(self):
        patterns = wx.search_terms(QUERIES + [("智能", "AI 知识库")])
        self.assertEqual(wx.best_match(patterns, TITLE, "同步"), "文件 备份 同步")
        self.assertEqual(wx.best_match(patterns, "ＡＩ助手", "知识库"), "AI 知识库")
        self.assertEqual(wx.best_match(patterns, "MAIL 知识库", "只有同步"), "")

    def test_local_search_includes_team_watch_terms(self):
        path = self.root / "config/watch_keywords.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"wechat_queries": [["协作", "文档 协同"]]}), encoding="utf-8")
        terms = wx.search_terms(wx.subscription_queries(self.root, {"wechat": QUERIES}))
        self.assertEqual(wx.best_match(terms, "协同编辑", "文档管理"), "文档 协同")
        self.assertIn("开源 插件", terms)

    def test_subscriptions_keep_provenance_but_no_tracking_or_full_text(self):
        result = self.collect(item(url=LINK + "&key=private&scene=1"))
        self.assertEqual(result["new_signals"], 1)
        self.assertEqual(result["targets"][0]["query_hits"], {"文件 备份 同步": 1})
        row = dict(self.conn.execute("SELECT * FROM raw_signals").fetchone())
        self.assertEqual(platform(row), "微信公众号")
        self.assertEqual(signal_quality(row)["evidence"], "context")
        personas = enrich_signal_rows([row], market_now().date())
        self.assertEqual(personas["signal_layer_breakdown"], {"context": 1, "demand": 0, "catalog": 0})
        self.assertFalse(personas["audience_personas"])
        self.assertEqual(row["author_or_app"], ACCOUNT["name"])
        self.assertEqual(row["source_url"], LINK)
        self.assertNotIn("不归档全文", row["content"])
        self.assertEqual(row["published_time_source"], "wechat_rss_pubdate")
        self.assertEqual(self.collect(item())["already_collected"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM collection_additions").fetchone()[0], 1)

    def test_daily_receipt_excludes_passage_lost_before_cleaning(self):
        from collection_metrics import inserted_items
        with patch.object(radar_cli, "observed_now", return_value=market_now().isoformat()):
            self.collect(item())
        self.assertEqual(inserted_items(self.conn, True)[0]["age"], "24h")
        self.conn.execute("UPDATE raw_signals SET content=''")
        self.assertEqual(inserted_items(self.conn, True)[0]["age"], "excluded")

    def test_pending_legacy_titles_do_not_inflate_verified_count(self):
        self.collect(item())
        row = dict(self.conn.execute("SELECT * FROM raw_signals").fetchone())
        pending = dict(row, id=row["id"] + 1, content="", title="开源浏览器插件新增一键导出")
        repost = dict(row, id=row["id"] + 2, title="新款云端插件上线同步功能",
                      source_url=row["source_url"].replace("mid=123", "mid=345"))
        rows = [row, pending, repost]
        stats = enrich_signal_rows(rows, market_now().date())
        self.assertEqual([r["verified_wechat"] for r in rows], [True, False, False])
        self.assertEqual(stats["signal_layer_breakdown"], {"context": 1, "demand": 0, "catalog": 0, "wechat_pending": 2})

    def test_conflicting_and_missing_dates_wrong_host_and_wrong_account(self):
        result = self.collect(
            item(age=-1), item(age=73), item(minute="2026-12-20 00:00"),
            item(url=LINK.replace("qq.com", "qq.com.example")), item(url=LINK.replace("abcd1234", "other")),
            item(url=LINK + "&mid="), item().replace("pubDate", "updated"),
            item().replace("content:encoded", "body"))
        self.assertEqual((result["outside_window"], result["invalid"], result["new_signals"]), (2, 6, 0))
        self.assertEqual(self.collect(item(age=72))["new_signals"], 1)

    def test_reposts_promotions_and_irrelevant_items(self):
        full = item(title=TITLE + "，可以永久离线使用", url=LINK.replace("mid=123", "mid=124"))
        result = self.collect(item(), full, item(title="浏览器插件限时促销", url=LINK.replace("idx=1", "idx=2")),
                              item(title="公园今天开园了", url=LINK.replace("idx=1", "idx=3")))
        self.assertEqual((result["new_signals"], result["duplicate_title"], result["irrelevant"]), (1, 1, 2))
        self.assertEqual(self.collect(item(), full)["new_signals"], 0)

    def test_query_hit_cannot_bypass_quality_or_rescue_a_promotion(self):
        def sample(mid, title, body):
            raw = item(title=title, url=LINK.replace("mid=123", f"mid={mid}"))
            return raw.replace("解决多台电脑同步问题", body)

        ad = sample(6, TITLE, "扫码报名活动").replace(
            "不归档全文", "这个浏览器插件支持批量导出文件，解决跨平台数据迁移问题。")
        report = self.collect(sample(1, TITLE, ""), sample(2, TITLE, TITLE + "！"),
                              sample(3, TITLE, "这是一篇关于文件备份和同步的文章。"),
                              sample(4, TITLE + "招聘开发者", "支持多台电脑同步备份文件。"),
                              sample(5, TITLE + "新增同步功能", "代码和复现脚本都已经放在 GitHub 上了"), ad)
        self.assertEqual(report["in_window"], 6)
        self.assertEqual((report["irrelevant"], report["insufficient_detail"], report["no_action"]), (2, 3, 1))
        self.assertEqual(report["new_signals"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM raw_signals").fetchone()[0], 0)

    def test_search_only_accepts_canonical_articles_with_evidence_and_deduplicates_across_windows(self):
        stamp = int(market_now().timestamp())
        def block(url, title, description):
            return (f'<div class="txt-box"><h3><a href="{escape(url)}">{title}</a></h3>'
                    f'<p class="txt-info">{description}</p><span class="all-time-y2">软件观察</span>'
                    f"timeConvert('{stamp}')</div>")

        summary = "新版浏览器插件支持同步文件并一键备份到云端。"
        page = "".join([block(LINK + "&scene=58", TITLE, summary),
                        block("https://mp.weixin.qq.com/s/abcdefghijk", "新款浏览器插件上线支持文件整理", ""),
                        block("https://weixin.sogou.com/link?url=abc", TITLE, summary),
                        block("https://mp.weixin.qq.com.example.org/s/abcdefghijkl", TITLE, summary)])
        with patch.object(radar_cli.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(page.encode())
            audit = []
            self.assertEqual(radar_cli.collect_wechat_sogou(self.conn, QUERIES[:1], audit=audit), 1)
        self.assertEqual((audit[0]["unverified_link"], audit[0]["insufficient_detail"]), (2, 1))
        stored = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual((stored["source_url"], stored["channel"]), (LINK, "微信公众号"))
        self.assertEqual(stored["published_time_source"], "sogou_article_time")
        with patch.dict(os.environ, MR_BATCH_ID="next-window"):
            repeat = self.collect(item(title=TITLE + "！", url=LINK.replace("mid=123", "mid=125")), item())
            self.assertEqual((repeat["duplicate_title"], repeat["already_collected"]), (1, 1))
            self.assertEqual(inserted_items(self.conn, True), [])

    def test_window_summary_counts_cleaned_receipts_not_discovery_or_history(self):
        with patch.object(radar_cli, "observed_now", return_value=market_now().isoformat()):
            report = self.collect(item(age=30), item(age=95),
                                  item(title="限时促销", url=LINK.replace("mid=123", "mid=126")))
        receipts = inserted_items(self.conn, True)
        summary = wechat_summary(receipts, {
            "微信公众号订阅": report, "微信公众号目录": {"pending": 12},
            "微信公众号检索": {"targets": [{"unverified_link": 3}]},
        }, {"微信公众号检索": [{"unverified_link": 2}]})
        self.assertEqual((summary["valid"], summary["within_24h"], summary["previous_48h"]), (1, 0, 1))
        self.assertEqual(summary["pending"], 12)
        self.assertEqual(summary["rejected"], {"unverified_link": 5, "outside_window": 1, "irrelevant": 1})

    def test_bad_indexes_are_isolated_and_host_refusal_stops_queue(self):
        read = Mock(side_effect=[feed(item()).replace(ACCOUNT["name"], "其他"),
                                 '<!DOCTYPE rss><rss/>', HTTPError("https://example.org", 429, "", {}, None)])
        result = wx.collect_subscriptions(self.conn, [ACCOUNT] * 4, QUERIES, fetch=read)
        self.assertEqual([t["status"] for t in result["targets"]], ["parse_error", "parse_error", "http_429"])
        self.assertEqual((read.call_count, result["deferred"], result["new_signals"]), (3, 1, 0))

    def test_refused_provider_does_not_block_an_independent_subscription(self):
        other = dict(ACCOUNT, provider="bestblogs")
        with self.assertRaises(ValueError):
            wx.index_url(dict(ACCOUNT, provider="https://example.net"))
        with self.assertRaises(ValueError):
            wx.index_url(dict(other, feed="../invalid"))
        with self.assertRaises(ValueError):
            wx.index_items(feed(item()), other)
        xml = feed(item()).replace(wx.index_url(ACCOUNT), wx.index_url(other))
        read = Mock(side_effect=[HTTPError(wx.index_url(ACCOUNT), 403, "", {}, None), xml])
        result = wx.collect_subscriptions(self.conn, [ACCOUNT, ACCOUNT, other], QUERIES, fetch=read)
        self.assertEqual([call.args[0] for call in read.call_args_list], [wx.index_url(ACCOUNT), wx.index_url(other)])
        self.assertEqual((result["new_signals"], result["deferred"]), (1, 1))
        self.assertEqual([t["provider"] for t in result["targets"]], ["xlab", "bestblogs"])

    def test_feed_challenge_pauses_only_that_provider_across_runs(self):
        read = Mock(return_value="<html>安全验证</html>")
        result = wx.collect_subscriptions(self.conn, [ACCOUNT, ACCOUNT], QUERIES, fetch=read)
        self.assertEqual((result["requests"], result["deferred"]), (1, 1))
        self.assertEqual(result["targets"][0]["status"], "restricted")
        other = dict(ACCOUNT, provider="bestblogs")
        read.return_value = feed(item()).replace(wx.index_url(ACCOUNT), wx.index_url(other))
        with patch.dict(os.environ, MR_BATCH_ID="wx-2"):
            report = wx.collect_subscriptions(self.conn, [ACCOUNT, other], QUERIES, fetch=read)
        self.assertEqual([t["status"] for t in report["targets"]], ["cooldown", "read"])
        self.assertEqual((read.call_count, report["new_signals"]), (2, 1))

    def test_weak_intro_can_use_verified_operation_but_never_a_promotion(self):
        passage = "该插件支持自动提取表格数据，批量导出文件，解决多人协作时的格式兼容问题。"
        raw = item(title="本周开发体验小记").replace("解决多台电脑同步问题", "一次尝试").replace("不归档全文", passage)
        self.assertEqual(self.collect(raw.replace("一次尝试", "扫码加入社群"))["new_signals"], 0)
        self.assertEqual(self.collect(raw.replace("本周开发体验小记", "软件产品培训咨询服务"))["new_signals"], 0)
        self.assertEqual(self.collect(raw)["new_signals"], 1)
        self.assertEqual(self.conn.execute("SELECT content FROM raw_signals").fetchone()[0], passage)
        repost = raw.replace("本周开发体验小记", "另一款开源插件发布新版本").replace("mid=123", "mid=456")
        self.assertEqual(self.collect(repost)["duplicate_passage"], 1)

    def test_accounts_assigned_once_across_scheduled_windows(self):
        accounts = consumer_queries()["wechat_accounts"]
        self.assertEqual(len({a["biz"] for a in accounts}), len(accounts))
        self.assertEqual(len({wx.index_url(a) for a in accounts}), len(accounts))
        self.assertEqual(len({a["feed"] for a in accounts}), len(accounts))
        hosts = [urlsplit(wx.index_url(a)).hostname for a in accounts]
        for host in set(hosts):
            budget = wx.client.limits["hosts"].get(host, wx.client.limits["default"])
            self.assertLessEqual(hosts.count(host), budget["requests_per_day"])
        assigned = []
        for slot in SLOTS:
            with patch.dict(os.environ, RADAR_SLOT=slot):
                assigned.extend(window_targets(accounts, "wechat-accounts", market_now()))
        self.assertCountEqual(assigned, accounts)

    def test_search_challenge_pauses_search_but_subscription_remains_available(self):
        with patch.object(radar_cli.urllib.request, "build_opener") as opener:
            request = opener.return_value.open
            request.side_effect = HTTPError("https://www.sogou.com", 307, "", {"Location": "/captcha/"}, None)
            targets = []
            self.assertEqual(radar_cli.collect_wechat_sogou(self.conn, QUERIES, audit=targets), 0)
            url = urlsplit(request.call_args.args[0].full_url)
            self.assertEqual((url.hostname, url.path), ("www.sogou.com", "/iweixin"))
            self.assertEqual(parse_qs(url.query)["query"], [QUERIES[0][1]])
            self.assertEqual(targets[0]["status"], "restricted")
            with patch.dict(os.environ, MR_BATCH_ID="wx-2"):
                radar_cli.collect_wechat_sogou(self.conn, QUERIES, audit=targets)
            self.assertEqual(targets[-1]["status"], "cooldown")
            self.assertEqual(request.call_count, 1)
        self.assertEqual(self.collect(item())["new_signals"], 1)

    def test_search_discards_undated_or_old_entries_in_batches(self):
        stamp = int(market_now().timestamp())
        blocks = [f'<div class="txt-box"><h3><a href="/{i}">{i}</a></h3>{time}</div>'
                  for i, time in enumerate(["", f"timeConvert('{stamp-73*3600}')", f"timeConvert('{stamp-10}')"])]
        with patch.object(radar_cli.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO("".join(blocks).encode())
            audit = []
            self.assertEqual(radar_cli.collect_wechat_sogou(self.conn, QUERIES[:1], audit=audit), 0)
            self.assertEqual(audit[0]["unverified_link"], 1)
            self.assertEqual((audit[0]["outside_window"], audit[0]["unknown_time"]), (1, 1))

    def test_body_retrieval_keeps_a_single_useful_excerpt(self):
        passage = "新推出的浏览器插件支持一键导出文件，解决了多台电脑的备份和同步需求。"
        body = "<style>手机用户专享自动化工具</style><p>扫码领取限时优惠券</p><p>" + passage + "</p>"
        raw = item(title="本周体验手记").replace("解决多台电脑同步问题", "").replace("不归档全文", body)
        result = self.collect(raw)
        self.assertEqual((result["new_signals"], result["with_excerpt"]), (1, 1))
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual(row["content"], passage)
        self.assertEqual(row["query_term"], "文件 备份 同步")
        self.assertEqual(signal_quality(dict(row))["evidence"], "context")
        self.assertEqual(self.collect(raw)["enriched"], 0)

    def test_weak_excerpt_is_extended_once_and_preserves_existing_summary(self):
        self.collect(item())
        passage = "该开源工具新增批量识别图表并导出文件到本地磁盘的功能。"
        raw = item(age=95).replace("不归档全文", passage)
        stamp = wx.parse_item(wx.index_items(feed(raw), ACCOUNT)[0], ACCOUNT)[3].isoformat()
        old = "文件整理的经验分享。"
        with self.conn:
            self.conn.execute("UPDATE raw_signals SET source_tier='公众号历史索引', content=?, "
                              "source_published_at=?", (old, stamp))
        self.assertEqual(self.collect(raw.replace("mid=123", "mid=321"))["history_enriched"], 0)
        self.assertEqual(self.collect(raw)["history_enriched"], 1)
        self.assertEqual(self.collect(raw)["history_enriched"], 0)
        stored = self.conn.execute("SELECT content FROM raw_signals").fetchone()[0]
        self.assertEqual(stored, old + " … " + passage)

    def test_existing_history_can_gain_text_only_with_matching_identity_and_no_receipt(self):
        self.collect(item())
        passage = "该开源工具的文档解析功能新增批量识别图表和导出文件能力。"
        raw = item(age=95).replace("不归档全文", passage)
        stamp = wx.parse_item(wx.index_items(feed(raw), ACCOUNT)[0], ACCOUNT)[3].isoformat()
        self.conn.execute("UPDATE raw_signals SET source_tier='公众号历史索引', content='', source_published_at=?",
                          (stamp,))
        self.conn.commit()
        before = dict(self.conn.execute("SELECT * FROM raw_signals").fetchone())
        for other in (raw.replace(TITLE, TITLE + "更新"), raw.replace("mid=123", "mid=321"),
                      item(age=96).replace("不归档全文", passage),
                      raw.replace(passage, "如果文档解析将来可以支持批量识别图表和导出文件呢？")):
            self.assertEqual(self.collect(other)["history_enriched"], 0)
        report = self.collect(raw)
        summary = wechat_summary([], {"微信公众号订阅": report}, {})
        self.assertEqual((summary["valid"], summary["history_enriched"]), (0, 1))
        self.assertEqual(self.collect(raw)["history_enriched"], 0)
        after = dict(self.conn.execute("SELECT * FROM raw_signals").fetchone())
        self.assertEqual(after, dict(before, content=passage, metric_secondary="历史回补 · 正文摘录"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM collection_additions").fetchone()[0], 1)

    def test_recent_backfill_retains_its_history_label(self):
        self.collect(item())
        self.conn.execute("UPDATE raw_signals SET source_tier='公众号历史索引', content=''")
        self.conn.commit()
        passage = "浏览器插件支持批量导出，解决多台电脑的文件备份问题。"
        report = self.collect(item().replace("不归档全文", passage))
        self.assertEqual((report["history_enriched"], report["enriched"], report["new_signals"]), (1, 0, 0))
        self.assertEqual(self.conn.execute("SELECT metric_secondary FROM raw_signals").fetchone()[0], "历史回补 · 正文摘录")

    def test_direct_article_keeps_valid_short_summary_ahead_of_excerpt(self):
        stamp = int((market_now() - timedelta(hours=1)).timestamp())
        summary = "新版支持批量备份文件到本地磁盘。"
        page = (f'<meta property="og:title" content="{TITLE}"><meta property="og:description" content="{summary}">'
                f'</head>create_time="{stamp}"<div id="js_content">浏览器插件可以自动生成代码，集成代码编辑器的所有功能。</div>')
        with patch.object(directory, "read_index", return_value=self.link_directory()):
            public_feeds.collect_public_feeds(self.conn, [], {}, fetch=lambda _: page, directories=[("工具站", "tools")])
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual((row["content"], row["metric_secondary"]), (summary, "原文摘要"))

    def test_direct_article_with_no_description_reads_only_visible_article_body(self):
        stamp = int((market_now() - timedelta(hours=1)).timestamp())
        passage = "浏览器插件新增一键导出文件，支持多台电脑批量备份。"
        page = (f'<meta property="og:title" content="{TITLE}"></head>create_time="{stamp}"'
                f'<p>{passage}</p><div id="js_content"><script>{passage}</script>'
                f'<p hidden>{passage}</p><div style="display: none">{passage}</div>{{}}</div>')
        for text, status in (("", "insufficient_detail"), ("<p>" + passage + "</p>", "new_signals")):
            with patch.object(directory, "read_index", return_value=self.link_directory()):
                result = public_feeds.collect_public_feeds(self.conn, [], {}, fetch=lambda _: page.format(text),
                                                           directories=[("工具站", "tools")])
            self.assertEqual(result["微信公众号原文"][status], 1)
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual((row["content"], row["metric_secondary"]), (passage, "原文摘录"))

    def test_body_cannot_rescue_ads_old_posts_or_unrelated_mentions(self):
        text = "这个浏览器插件可以自动生成手册并支持一键备份和跨端同步。"
        samples = [item(title="限时促销"), item(title="每周观察", age=90),
                   item(title="每周观察").replace("不归档全文", "<script>新推出的浏览器插件支持批量同步</script>"),
                   item(title="每周观察").replace("不归档全文", "在本次访谈期间，大家只是提到了浏览器这个词。")]
        result = self.collect(*(raw.replace("不归档全文", text) for raw in samples))
        self.assertEqual(result["new_signals"], 0)
        self.assertEqual(result["outside_window"], 1)

    def test_enrich_short_previously_saved_entry_without_a_second_receipt(self):
        self.collect(item())
        before = dict(self.conn.execute("SELECT * FROM raw_signals").fetchone())
        body = "这款浏览器插件新增一键备份与云端同步功能，可以导出文件。"
        raw = item().replace("不归档全文", body)
        stats = self.collect(raw)
        self.assertEqual((stats["new_signals"], stats["enriched"]), (0, 1))
        after = dict(self.conn.execute("SELECT * FROM raw_signals").fetchone())
        self.assertEqual(after["content"], body)
        for key in ("id", "observed_at", "source_published_at", "source_url"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(self.collect(raw)["enriched"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM collection_additions").fetchone()[0], 1)

    @staticmethod
    def link_directory(name="工具站", title=TITLE, link="https://mp.weixin.qq.com/s/public_sample"):
        return f"""<rss><channel><title>微信公众号-{name}</title>
          <link>https://www.decemberpei.cyou/rssbox/</link>
          <lastBuildDate>{format_datetime(market_now())}</lastBuildDate>
          <item><title>{escape(title)}</title><link>{escape(link)}</link></item></channel></rss>"""

    def test_directory_never_supplies_an_article_date_or_skips_identity_checks(self):
        bad = [self.link_directory(name="其他账号"),
               self.link_directory(link="https://mp.weixin.qq.com.example.org/s/public_sample"),
               '<!DOCTYPE rss><rss/>']
        for raw in bad:
            with self.assertRaises(ValueError):
                directory.links(raw, "工具站")
        raw = self.link_directory(link="https://mp.weixin.qq.com/s/public_sample?scene=1&key=private")
        record = directory.links(raw, "工具站")
        self.assertEqual(list(record), ["https://mp.weixin.qq.com/s/public_sample"])
        self.assertNotIn("published_at", next(iter(record.values())))

    def test_publisher_metadata_only_supplies_dated_leads_and_original_must_confirm_them(self):
        spec = {"repo": "example/articles", "biz": ACCOUNT["biz"]}
        current = market_now().date()
        def entry(url, age=0, title=TITLE):
            return dict(source_url=url, date=(current - timedelta(days=age)).isoformat(), title=title)
        raw = json.dumps([entry(LINK + "&scene=12"), entry(LINK.replace("abcd1234", "wrong")),
                          entry("https://mp.weixin.qq.com/s/abcdefg123456", age=5),
                          entry("https://mp.weixin.qq.com/s/abcdefgh12345", age=-1),
                          entry("https://mp.weixin.qq.com/s/abcdefghijkl", title="浏览器软件招聘开发者")])
        with patch.object(directory, "read_index", return_value=raw):
            queue, report = directory.collect(self.root, [(ACCOUNT["name"], spec)], market_now())
        self.assertEqual(list(queue), [LINK])
        self.assertEqual((report["irrelevant"], report["pending"], report["new_signals"]), (1, 1, 0))
        directory.save_queue(self.root, queue, report, market_now())
        self.assertEqual(list(directory.recent_queue(self.root, market_now())), [LINK])
        for age, expected in [(25, "date_mismatch"), (1, "insufficient_detail"), (1, "new_signals")]:
            stamp = int((market_now() - timedelta(hours=age)).timestamp())
            description = "新版支持批量备份文件到本地磁盘。" if expected != "insufficient_detail" else ""
            page = (f'<meta property="og:title" content="{TITLE}">'
                    f'<meta property="og:description" content="{description}">create_timestamp: "{stamp}"')
            with patch.object(directory, "read_index", return_value=raw):
                result = public_feeds.collect_public_feeds(self.conn, [], {}, fetch=lambda _: page,
                                                           directories=[(ACCOUNT["name"], spec)])
            self.assertEqual(result["微信公众号原文"][expected], 1)
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual((row["author_or_app"], row["published_time_source"]), (ACCOUNT["name"], "wechat_create_time"))

    def test_all_directory_types_run_once_each_scheduled_day(self):
        directories = consumer_queries()["wechat_directories"]
        self.assertTrue(any(isinstance(spec, dict) for spec in directories.values()))
        assigned = []
        for slot in SLOTS:
            with patch.dict(os.environ, RADAR_SLOT=slot):
                assigned.extend(window_targets(directories.items(), "wechat-directories", market_now()))
        self.assertCountEqual(assigned, directories.items())

    def test_directory_queue_survives_challenge_and_expires_in_72_hours(self):
        original = Mock(side_effect=PermissionError("captcha"))
        with patch.object(directory, "read_index", return_value=self.link_directory()):
            result = public_feeds.collect_public_feeds(self.conn, [], {}, fetch=original,
                                                       directories=[("工具站", "tools")])
        self.assertEqual(result["微信公众号目录"]["pending"], 1)
        self.assertEqual(result["微信公众号原文"]["new_signals"], 0)
        with patch.dict(os.environ, MR_BATCH_ID="wx-2"):
            result = public_feeds.collect_public_feeds(self.conn, [], {}, fetch=original, directories=[])
        self.assertEqual(result["微信公众号原文"]["status"], "cooldown")
        self.assertEqual(original.call_count, 1)
        self.assertEqual(len(directory.recent_queue(self.root, market_now())), 1)
        self.assertFalse(directory.recent_queue(self.root, market_now() + timedelta(hours=73)))

    def test_only_matching_recent_original_is_accepted_from_directory(self):
        for age, title, outcome in ((90, TITLE, "outside_window"), (1, "不相干的文章", "title_mismatch"),
                                    (1, TITLE, "new_signals")):
            stamp = int((market_now() - timedelta(hours=age)).timestamp())
            page = (f'<meta property="og:title" content="{title}">'
                    f'<meta property="og:description" content="支持批量导出文件到本地备份。">create_timestamp: "{stamp}"')
            with patch.object(directory, "read_index", return_value=self.link_directory()):
                result = public_feeds.collect_public_feeds(self.conn, [], {}, fetch=lambda _: page,
                                                           directories=[("工具站", "tools")])
            self.assertEqual(result["微信公众号原文"][outcome], 1)
            self.assertEqual(result["微信公众号目录"]["pending"], 0)
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual(row["published_time_source"], "wechat_create_time")

    def test_direct_article_challenge_stops_without_counting_older_links(self):
        source = public_feeds.FEEDS["少数派"][0]
        rss = f"""<rss><channel><item><link>https://sspai.com/post/121</link>
        <description>{escape(LINK)} https://mp.weixin.qq.com/s/abcdefg123456</description>
        <pubDate>{format_datetime(market_now())}</pubDate></item></channel></rss>"""
        def fetch(url):
            if url == source:
                return rss
            raise HTTPError(url, 302, "", {"Location": "/mp/wappoc_appmsgcaptcha"}, None)
        result = public_feeds.collect_public_feeds(self.conn, ["少数派"], {"微信公众号": 1}, fetch=fetch)
        report = result["微信公众号原文"]
        self.assertEqual(report["requests"], 1)
        self.assertEqual(report["targets"], [{"status": "restricted"}])
        self.assertEqual(report["new_signals"], 0)
