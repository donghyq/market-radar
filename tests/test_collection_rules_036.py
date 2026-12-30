import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from zipfile import ZipFile
from unittest.mock import patch, call
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import check_collection
import collection_audit as audit
import collection_metrics as metrics
import export_dashboard
import frontier_events
import opportunity_scoring
import radar_cli
import run_radar
from collectors import appinn_collector, public_app_stores, public_discussions, public_feeds, sec_financials
from evidence.record_identity import signal_origin
from evidence.user_comments import sample_daily_reviews
from rules import default_rules
from rules.classification import default_classifier
from signal_time import market_now


class RuleMatchingTests(unittest.TestCase):
    def test_supplementary_topics_and_false_requests(self):
        for title, topic in [("宽带套餐的网络延迟", "network"), ("订单流转与库存同步", "ecommerce"),
                             ("Garden Planner", "daily_life_apps"), ("Meeting Notes", "communication"),
                             ("Document Converter", "documents"), ("Newsletters", "reading"),
                             ("Customer communication", "communication"), ("3D printing", "robotics")]:
            self.assertEqual(default_classifier().category({"title": title})[0], topic, title)
        self.assertEqual(default_classifier().category({"title": "ChatGPT", "category": "笔记与知识管理"}),
                         ("notes", "category"))
        for channel, title, content in [
                ("V2EX", "有没有聊 AI 比较活跃的群？微信、TG、QQ 都行", "求推荐"),
                ("Joplin 社区", "How can I contact a moderator about the promotional posts policy", ""),
                ("GitHub Issues", "Open items", "Open items left by the catalog work (#12, #13).")]:
            result = default_rules().evaluate(dict(channel=channel, title=title, content=content))
            self.assertTrue(result["is_noise"], title)
            self.assertFalse(result["counts_as_demand"])
        for title in ("有没有支持定时备份的客户端？", "有没有技术群聊天记录自动导出的工具？"):
            result = default_rules().evaluate(dict(channel="V2EX", title=title))
            self.assertFalse(result["is_noise"])
            self.assertTrue(result["counts_as_demand"])

    def test_evidence_rules_and_quotes(self):
        examples = [
            ("Hacker News", "Ask HN: What tools do you use for time tracking?", "en-tool-search"),
            ("Stack Overflow", "How can I automate importing a CSV file?", "en-howto"),
            ("GitHub Issues", "Add screen reader support to the editor", "github-user-change"),
            ("V2EX", "有没有支持定时备份的客户端？", "forum-find-workflow"),
            ("小众软件论坛", "请推荐一款电子书阅读器", "forum-find-workflow"),
            ("Google Play", "The app keeps crashing on startup", "en-review-stability"),
            ("Google Play", "I was charged twice this month", "en-review-billing"),
            ("App Store", "升级后所有文件都不见了", "cn-update-regression"),
            ("Google Play", "I can't sync my notes after the update", "en-action-failure"),
        ]
        for channel, text, expected in examples:
            with self.subTest(text=text):
                row = dict(channel=channel, source_url="https://example.org/report")
                if channel in ("Google Play", "App Store"):
                    row.update(comment_id="one", content=text)
                else:
                    row.update(title=text)
                result = default_rules().evaluate(row)
                self.assertTrue(result["counts_as_demand"])
                self.assertTrue(any(m["rule_id"] == expected and m["quote"] in text and
                                    m["source_url"] == row["source_url"] for m in result["matches"]))

    def test_noise_and_negative_controls(self):
        for record in [
            dict(channel="GitHub Issues", title="chore(deps): bump lodash from 1 to 2"),
            dict(channel="Hacker News", comment_id="1", content="Thank you!"),
            dict(channel="V2EX", comment_id="1", content="https://example.org/tool"),
        ]:
            assessment = default_rules().evaluate(record)
            self.assertTrue(assessment["is_noise"])
            self.assertFalse(assessment["counts_as_demand"])
        for text in ["I built an alternative to Notion", "I am not looking for a tool",
                     "The app no longer fails to sync", "We launched the new reporting dashboard"]:
            self.assertFalse(default_rules().evaluate(dict(channel="Hacker News", title=text))["counts_as_demand"])
        for metric in ("公众号深度拆解", "公开软件资讯"):
            result = default_rules().evaluate(dict(channel="公众号", metric_primary=metric,
                                                   title="用户求推荐批量导出工具，更新后无法保存"))
            self.assertFalse(result["counts_as_demand"])
            self.assertTrue(result["matches"])
        self.assertEqual(default_classifier().match_topic("keyboard shortcuts"), "general_tools")
        self.assertNotEqual(default_classifier().match_topic("apples and pineapples"), "general_tools")

    def test_cross_match_requires_demand_and_specific_entity(self):
        signals = [
            dict(id=1, channel="V2EX", title="求推荐可以批量重命名的工具"),
            dict(id=2, channel="V2EX", title="今天发布一个关于批量重命名的教程"),
            dict(id=3, channel="V2EX", title="求推荐可以批量重命名的工具", is_noise=1),
            dict(id=4, channel="GitHub Issues", title="Which tool supports bulk rename?"),
        ]
        result = opportunity_scoring.match_market_signals("team/myapp", "A bulk rename utility", "", signals)
        self.assertEqual([row["id"] for row in result], [1])
        self.assertIn("批量重命名", result[0]["hit_terms"])
        self.assertFalse(opportunity_scoring.match_market_signals("team/others", "Generic software tool", "", signals))

    def test_automatic_flows_ignore_model_and_old_cache(self):
        stale = dict(mode="llm:test", extract_mode="llm:test", title="stale")
        with (patch.dict(os.environ, DEEPSEEK_API_KEY="unused"),
              patch.object(opportunity_scoring, "extract_intel_with_llm", side_effect=AssertionError),
              patch.object(frontier_events, "analyze_event_with_deepseek", side_effect=AssertionError)):
            item = opportunity_scoring.evaluate_raw_pool_item(dict(name="proj/example", llm_intel=stale), [])
            self.assertNotIn("llm_intel", item)
            self.assertTrue(item["intel"]["extract_mode"].startswith("rule"))
            events = [dict(id="one", title="A desktop app")]
            self.assertEqual(frontier_events.enrich_events(events, [dict(id="one", analysis=stale)], []), 0)
            self.assertEqual(events[0]["analysis"]["mode"], "rule")
            with tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / export_dashboard.FRONTIER_EVENTS_ASSET
                audit.write_json(target, {"items": [dict(id="one", analysis=stale)]})
                self.assertEqual(export_dashboard.load_frontier_events(tmp)["items"][0]["analysis"]["mode"], "rule")


    def test_community_rules_require_the_right_context_and_ignore_templates(self):
        rules = default_rules()
        template = "Which Bitwarden app is your issue or question about? Desktop"
        self.assertFalse(rules.evaluate(dict(content=template, source_tier="公开产品社区"))["counts_as_demand"])
        title = "How do I customize a reminder?"
        self.assertTrue(rules.evaluate(dict(title=title, source_tier="公开产品社区"))["counts_as_demand"])
        self.assertFalse(rules.evaluate(dict(title=title, source_tier="公开目录"))["counts_as_demand"])
        for text in ("無法登入", "起動できなくなった", "同期できません", "修正してください"):
            result = rules.evaluate(dict(channel="Google Play", comment_id="2", content=text))
            self.assertTrue(result["counts_as_demand"], text)

    def test_wechat_long_links_strip_sessions_and_reject_ambiguous_ids(self):
        url = "https://mp.weixin.qq.com/s?__biz=abcd&mid=12&idx=1&sn=" + "1"*32
        links = public_feeds.wechat_links(url.replace("&", "&amp;") + "&amp;scene=1&amp;key=private")
        self.assertEqual(list(links), [url])
        self.assertEqual(list(public_feeds.wechat_links(url + "&idx=2")), [])
        self.assertEqual(list(public_feeds.wechat_links(url.replace(".com/", ".com.example/"))), [])

    def test_stack_pages_stop_on_backoff_and_keep_previous_results(self):
        report = {"successful_requests": 0}
        def fetch(url):
            page = report["requests"]
            self.assertIn("page=" + str(page), url)
            return {"items": [dict(question_id=page, tags=["excel"], title="FAQ")],
                    "backoff": 30 if page == 2 else 0, "has_more": True}
        rows = public_discussions.stack_questions(fetch, market_now(), report, pages=3)
        self.assertEqual(len(rows), 2)
        self.assertEqual(report["requests"], 2)
        self.assertEqual(report["backoff"], 30)

    def test_partial_frontier_keeps_only_unexpired_items_from_missing_source(self):
        old = [dict(id=str(i), published_at=day, title="Example", source="OpenAI 官方博客",
                    source_type="official_rss", url="https://example.org/" + str(i))
               for i, day in enumerate(("2026-12-24", "2025-10-01"))]
        def fetch(today, audit):
            audit["OpenAI"] = dict(status="timeout")
            audit["Hugging Face"] = dict(status="read")
            return [dict(old[0], id="new", source="Hugging Face 官方博客", url="https://example.org/3")]
        with (tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MR_WINDOW_END="2026-12-27T03:00:00+08:00"),
              patch.object(frontier_events, "fetch_official_rss", side_effect=fetch),
              patch.object(frontier_events, "fetch_hn_frontier_stories", return_value=[])):
            out = Path(tmp) / "frontier.json"
            audit.write_json(out, {"items": old})
            rows = frontier_events.run(out)["items"]
            self.assertEqual({r["id"] for r in rows}, {"0", "new"})
            self.assertEqual([r["id"] for r in rows if r.get("retained")], ["0"])

    def test_scheduled_morning_refreshes_frontier(self):
        with (patch.dict(os.environ, RADAR_SLOT="20 1 * * *", RADAR_RUN_ID=""),
              patch.object(run_radar, "run_script", return_value=0) as runner):
            self.assertEqual(run_radar.main(["run-market"]), 0)
            runner.assert_any_call("frontier_events.py")


class SecCollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profiles = {str(n): {"sec": {"cik": n, "revenue_tag": "Revenue"}} for n in range(1, 120)}
        env = patch.dict(os.environ, MARKET_RADAR_SEC_CONTACT="", MARKET_RADAR_SEC_ARCHIVE="")
        env.start()
        self.addCleanup(env.stop)

    def test_disabled_api_does_not_count_companies_as_skipped(self):
        with patch.object(sec_financials, "fetch", side_effect=AssertionError):
            batches, entries, report = sec_financials.collect_reports(self.root, self.profiles)
        self.assertEqual((batches, entries), ([], []))
        self.assertEqual((report["mode"], report["attempted"], report["skipped"]), ("disabled", 0, 0))

    def test_explicit_api_request_still_requires_contact(self):
        with patch.object(sec_financials, "fetch", side_effect=AssertionError):
            _, entries, report = sec_financials.collect_reports(self.root, self.profiles, allow_api=True)
        self.assertEqual(report["attempted"], 0)
        self.assertEqual(report["skipped"], 119)
        self.assertEqual({e["reason"] for e in entries}, {"missing_contact"})

    def test_one_denial_stops_queue_while_company_not_found_is_local(self):
        os.environ["MARKET_RADAR_SEC_CONTACT"] = "test@example.org"
        failures = [HTTPError("https://example.org", code, "test", {}, None) for code in [404, 403]]
        with patch.object(sec_financials, "fetch", side_effect=failures) as request:
            _, _, report = sec_financials.collect_reports(self.root, self.profiles, allow_api=True)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(report["paused_reason"], "http_403")
        self.assertEqual((report["failed"], report["skipped"]), (2, 117))

    def test_bulk_archive_checks_identity_and_preserves_good_results(self):
        row = dict(form="10-Q", fp="Q1", fy=2025, start="2025-01-01", end="2025-03-31",
                   filed="2025-04-21", val=125, accn="000001-25-001")
        payload = dict(cik=1, facts={"us-gaap": {"Revenue": {"units": {"USD": [row]}}}})
        path = self.root / ".market-radar/sec/companyfacts.zip"
        path.parent.mkdir(parents=True)
        with ZipFile(path, "w") as archive:
            archive.writestr("CIK0000000001.json", json.dumps(payload))
            archive.writestr("CIK0000000002.json", json.dumps(payload))
        with patch.object(sec_financials, "fetch", side_effect=AssertionError):
            batches, entries, summary = sec_financials.collect_reports(self.root, self.profiles)
        self.assertEqual(summary["mode"], "archive")
        self.assertEqual(summary["read"], 1)
        self.assertEqual(batches[0][0]["revenue"], "125")
        self.assertEqual(entries[1]["reason"], "parse_error")
        self.assertEqual(entries[2]["reason"], "archive_entry_missing")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        workspace = patch.object(radar_cli, "BASE_WORKSPACE", self.root)
        workspace.start()
        self.addCleanup(workspace.stop)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        radar_cli.init_db(self.conn)
        env = patch.dict(os.environ, MR_BATCH_ID="run-1", MR_WINDOW_END="2026-12-26T19:00:00+08:00",
                         RADAR_SLOT="20 6 * * *", MR_SCOPE="market")
        env.start()
        self.addCleanup(env.stop)

    def test_feeds_verify_wechat_original_timestamp_and_host(self):
        article = "https://mp.weixin.qq.com/s/verified_example"
        meta = ('<meta property="og:title" content="浏览器插件实现剪贴板管理和文件备份">'
                '<meta property="og:description" content="新版本支持一键备份剪贴板和文件。">')
        raw = f"""<rss><channel><item><title>浏览器插件实现剪贴板管理和文件备份</title>
            <link>https://sspai.com/post/11?utm_source=rss</link>
            <description><![CDATA[<a href="{article}">原文</a>]]></description>
            <pubDate>Sat, 26 Dec 2026 09:00:00 GMT</pubDate></item>
            <item><link>https://example.org/post/11</link></item>
            <item><title>浏览器优惠券限时促销</title><link>https://sspai.com/post/12</link>
            <pubDate>Sat, 26 Dec 2026 09:00:00 GMT</pubDate></item></channel></rss>"""
        url = public_feeds.FEEDS["少数派"][0]
        pages = {url: raw, article: meta + "create_timestamp: '1700000000'"}

        def collect():
            return public_feeds.collect_public_feeds(self.conn, ["少数派"], {"微信公众号": 8}, fetch=pages.__getitem__)

        report = collect()
        self.assertEqual(report["少数派"]["invalid"], 1)
        self.assertEqual(report["少数派"]["irrelevant"], 1)
        self.assertEqual(report["少数派"]["new_signals"], 1)
        self.assertEqual(report["微信公众号原文"]["outside_window"], 1)
        pages[article] = meta + f"var create_time = '{int(market_now().timestamp())-300}'"
        self.assertEqual(collect()["微信公众号原文"]["new_signals"], 1)
        self.assertEqual(collect()["微信公众号原文"]["requests"], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM raw_signals").fetchone()[0], 2)
        self.assertEqual(signal_origin("微信公众号", article), signal_origin("微信公众号", article + "?scene=1"))
        self.assertNotEqual(signal_origin("微信公众号", article), signal_origin("微信公众号", article.lower() + "2"))
        self.assertEqual(metrics.platform({"channel": "小众软件"}), "小众软件论坛")

    def test_product_forums_validate_topic_url_and_filter_promotions(self):
        def item(path, title, section="Help"):
            return f"""<item><title>{title}</title><link>https://forum.obsidian.md{path}</link>
                <description>The shortcuts stopped working after upgrade</description>
                <category>{section}</category><pubDate>Sat, 26 Dec 2026 08:00:00 GMT</pubDate></item>"""
        xml = ("<rss><channel>" + item("/t/topic/400", "How do I restore settings?") +
               item("/t/renamed/400", "How do I restore settings?") +
               item("/t/ads/401", "I built my tool") + item("/t/promo/402", "News", "News") +
               item("/anything", "How do I fix this?") + "</channel></rss>")
        source = "Obsidian 社区"
        report = public_feeds.collect_public_feeds(self.conn, [source], {}, fetch=lambda url: xml)[source]
        self.assertEqual(report["new_signals"], 1)
        self.assertEqual(report["irrelevant"], 2)
        self.assertEqual(report["already_collected"], 1)
        self.assertEqual(report["invalid"], 1)

    def test_v2ex_feed_ignores_old_bumped_topics(self):
        def entry(ident, published):
            return f"""<entry><title>求推荐支持定时提醒的笔记工具</title>
                <link rel="alternate" href="https://www.v2ex.com/t/{ident}#reply1"/>
                <published>{published}</published><updated>2026-12-26T00:00:00Z</updated></entry>"""
        xml = ('<feed xmlns="http://www.w3.org/2005/Atom">' + entry(1, "2026-12-25T01:00:00Z")
               + entry(2, "2025-01-01T01:00:00Z") + "</feed>")
        result = public_feeds.collect_public_feeds(self.conn, [], {}, fetch=lambda url: xml, v2ex_tabs=["tech"])
        self.assertEqual(result["V2EX tech"]["new_signals"], 1)
        self.assertEqual(result["V2EX tech"]["outside_window"], 1)

    def test_appinn_skips_unchanged_threads_and_already_saved_replies(self):
        created = "2026-12-25T08:00:00+08:00"
        reply = "2026-12-26T10:30:00.110+08:00"
        listings = [dict(id=i, category_id=7, created_at=created, last_posted_at=created, posts_count=1)
                    for i in range(1, 4)]
        def fetch(path):
            if path == appinn_collector.ASK_PATH:
                return {"topic_list": {"topics": listings}}
            if path == "/latest.json":
                return {"topic_list": {"topics": []}}
            topic = int(path.split("/")[-1].split(".")[0])
            posts = [dict(post_number=1, created_at=created, cooked="求推荐一款批量导出文件的工具")]
            if listings[topic - 1]["posts_count"] == 2:
                posts.append(dict(post_number=2, id=40, created_at=reply, cooked="我也遇到了同样的文件导出问题"))
            return dict(id=topic, title=f"有没有支持批量导出文件的工具 {topic}", post_stream={"posts": posts})
        with patch.object(appinn_collector, "fetch_json", side_effect=fetch) as loader:
            self.assertEqual(appinn_collector.collect_appinn(self.conn, daily=True), (3, 0))
            self.conn.execute("UPDATE raw_signals SET observed_at=?", (created,))
            listings[1].update(posts_count=2, last_posted_at=reply)
            listings[2].update(posts_count=2, last_posted_at="2026-12-29T10:00:00Z")
            checks = [{}]
            self.assertEqual(appinn_collector.collect_appinn(self.conn, daily=True, audit=checks), (0, 1))
            self.assertEqual(checks[1]["eligible_details"], 1)
            loader.reset_mock()
            self.assertEqual(appinn_collector.collect_appinn(self.conn, daily=True), (0, 0))
            self.assertEqual(loader.call_count, 2)

    def test_appinn_retry_after_stops_later_batch_and_expires(self):
        error = HTTPError("https://meta.appinn.net", 429, "slow", {"Retry-After": "3600"}, None)
        with patch.object(appinn_collector, "fetch_json", side_effect=error) as fetch:
            with patch("collection_audit.observed_now", return_value="2026-12-26T00:00:00+00:00"):
                appinn_collector.collect_appinn(self.conn, daily=True, root=self.root)
            os.environ["MR_BATCH_ID"] = "run-2"
            with patch("collection_audit.observed_now", return_value="2026-12-26T00:59:59+00:00"):
                checks = []
                appinn_collector.collect_appinn(self.conn, daily=True, root=self.root, audit=checks)
                self.assertEqual(checks, [{"status": "cooldown"}])
                self.assertEqual(fetch.call_count, 1)
            with patch("collection_audit.observed_now", return_value="2026-12-26T01:00:01+00:00"):
                appinn_collector.collect_appinn(self.conn, daily=True, root=self.root)
                self.assertEqual(fetch.call_count, 2)

    def test_google_play_local_dates_and_cold_rotation(self):
        for label in ("26. Dezember 2026", "26 décembre 2026", "26 de diciembre de 2026"):
            self.assertEqual(public_app_stores.review_day(label), "2026-12-26")
        self.assertEqual(public_app_stores.review_day("31 février 2026"), "")
        self.assertEqual(public_app_stores.review_day("30 de invalid de 2026"), "")
        day = market_now().date()
        package = "app.test"
        probes = [public_app_stores.regional_pages(package, day.fromordinal(day.toordinal() + n))[0]
                  for n in range(6)]
        self.assertEqual(len(set(probes)), 6)
        url = public_app_stores.GOOGLE_PLAY + "?id=" + package
        entry = dict(name="Test", url=url, **{"@type": "SoftwareApplication"})
        page = '<script type="application/ld+json">' + json.dumps(entry) + '</script>'
        checks = []
        list(public_app_stores.collect_google_play(self.conn, [("工具", package)], fetch=lambda _: page,
                                                  supplement=True, audit=checks))
        self.assertEqual(checks[0]["pages"], 4)
        self.assertEqual(checks[0]["supplemental_regions"], [probes[0].split("=")[-1]])

    def test_google_play_regional_supplement_keeps_only_fresh_identified_reviews(self):
        package = "app.test"
        url = public_app_stores.GOOGLE_PLAY + "?id=" + package
        listing = dict(name="Test", url=url, review=[
            {"reviewId": "old", "reviewBody": "Older", "datePublished": "2026-11-20"},
            {"reviewBody": "No ID", "datePublished": "2026-12-26"}], **{"@type": "SoftwareApplication"})
        page = '<script type="application/ld+json">' + json.dumps(listing) + '</script>'
        region = """<header data-review-id="new_1"><time datetime="2026-12-25"></time></header>
                    <div class="other h3YV2d">Can't sync after update</div>"""
        pages = {url + "&hl=zh_CN&gl=US": page, url + "&hl=en_US&gl=US": page,
                 url + "&hl=en_GB&gl=GB": page + region,
                 url + "&hl=zh_TW&gl=TW": page + region.replace("new_1", "new_2"),
                 url + "&hl=en_IN&gl=IN": page + region, url + "&hl=ja&gl=JP": page + region}
        checks = []
        def sample(rows):
            return sample_daily_reviews(self.conn, rows, as_of=market_now())[0]
        rows = list(public_app_stores.collect_google_play(self.conn, [("工具", package)], fetch=pages.__getitem__,
                                                        review_sample=sample, supplement=True, audit=checks))
        self.assertEqual(rows, [(1, 2)])
        self.assertEqual(checks[0]["newest_visible_day"], "2026-12-25")
        self.assertEqual(checks[0]["parsed"], 3)
        self.assertEqual(checks[0]["successful_pages"], 6)
        self.assertEqual(public_app_stores.review_day("25 December 2026"), "2026-12-25")

    def test_same_window_retry_preserves_receipts_and_removes_reprints(self):
        stamp = market_now().isoformat()
        with patch("radar_cli.observed_now", return_value=stamp), patch("collection_metrics.observed_now", return_value=stamp):
            for n, channel in enumerate(["V2EX", "少数派"]):
                radar_cli.insert_signal(self.conn, channel, "公开讨论", "工具", "软件", "求推荐电脑软件工具",
                                        "这个文件管理器的同步功能出现故障。" * 10, "", "", "", "",
                                        f"https://example.org/{n}", source_published_at=stamp)
                metrics.finish_batch(self.conn, self.root, public=True)
                self.conn.execute("DELETE FROM collection_additions")
        result = json.loads((audit.run_folder(self.root) / "summary.json").read_text("utf-8"))
        self.assertEqual(result["new_signals"], 1)
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["quality"]["少数派"]["duplicate"], 1)
        self.assertEqual(result["evidence_rules"], default_rules().version)

    def test_failed_export_resumes_without_repeating_collectors(self):
        def script(name, args=None):
            return int(bool(args and args[0] == "export"))
        with (patch.object(run_radar, "ROOT", self.root), patch.dict(os.environ, RADAR_RUN_ID="run-2"),
              patch.object(run_radar, "run_script", side_effect=script) as run):
            self.assertEqual(run_radar.main(["run-market", "--publish-comments"]), 1)
            run.reset_mock()
            run.side_effect = None
            run.return_value = 0
            self.assertEqual(run_radar.main(["run-market", "--publish-comments"]), 0)
            self.assertEqual(run.call_args_list, [
                call("radar_cli.py", ["restore-published-comments"]),
                call("radar_cli.py", ["export", "--publish-comments"])])

    def test_recover_published_partial_batch_with_only_missing_step(self):
        prior = dict(started=market_now().isoformat(), checked=market_now().isoformat(), scope="market",
                     scheduled=os.environ["RADAR_SLOT"], completed_steps=["auto_discover_ideas.py", "collect-product-feedback"],
                     failed_steps=["update-market"], public=True)
        audit.write_json(audit.run_folder(self.root) / "summary.json", prior)
        starts = []
        def run(name, args=None):
            starts.append(os.environ["MR_WINDOW_END"])
            return 0
        with (patch.object(run_radar, "ROOT", self.root), patch.dict(os.environ, RADAR_RUN_ID="run-1"),
              patch.object(run_radar, "run_script", side_effect=run) as runner):
            self.assertEqual(run_radar.main(["run-market", "--publish-comments"]), 0)
            self.assertEqual(runner.call_args_list, [call("radar_cli.py", ["restore-published-comments"]),
                call("radar_cli.py", ["update-market", "--daily-sample"]), call("radar_cli.py", ["export", "--publish-comments"])])
            self.assertEqual(set(starts), {prior["started"]})

    def test_completed_batch_skips_duplicate_work_and_rejects_scope_change(self):
        prior = dict(started=market_now().isoformat(), checked=market_now().isoformat(), scope="market",
                     scheduled=os.environ["RADAR_SLOT"], failed_steps=[], public=True)
        audit.write_json(audit.run_folder(self.root) / "summary.json", prior)
        with (patch.object(run_radar, "ROOT", self.root), patch.dict(os.environ, RADAR_RUN_ID="run-1"),
              patch.object(run_radar, "run_script") as runner):
            self.assertEqual(run_radar.main(["run-market", "--publish-comments"]), 0)
            with self.assertRaises(ValueError):
                run_radar.main(["run-all", "--publish-comments"])
            runner.assert_not_called()

    def test_delivery_checks_batch_count_and_visible_ids(self):
        batch = dict(batch_id="a", checked=market_now().isoformat(), new_signals=1, new_comments=0)
        run = dict(batch, items=[{"key": "s:3"}])
        check_collection.verify_delivery(run, batch, {"s:3"})
        for other in [{}, dict(batch, batch_id="wrong"), dict(batch, new_signals=0)]:
            with self.assertRaises(ValueError):
                check_collection.verify_delivery(run, other, {"s:3"})
        with self.assertRaises(ValueError):
            check_collection.verify_delivery(run, batch, set())


if __name__ == "__main__":
    unittest.main()
