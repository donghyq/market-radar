"""Offline checks for public-source expansion in 0.3.6."""
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import radar_cli
from collection_metrics import wechat_summary
from collectors import issuer_financials, issuer_pdf, public_app_stores as gp, wechat_directory
from collectors import forum_feedback, public_feeds, filing_archive
from collectors.consumer_sources import consumer_queries
from evidence.user_comments import save_comment
from rules import default_rules
from rules.classification import default_classifier
from signal_time import market_now


TODAY = date(2026, 12, 28)


class FilingSnapshotTests(unittest.TestCase):
    def test_no_unchecked_snapshot_or_mismatched_period(self):
        with tempfile.TemporaryDirectory() as path:
            with self.assertRaises(ValueError):
                filing_archive.snapshot(Path(path), lambda *a, **k: b"invalid")
        url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000008/0000000123-26-000008-index.htm"
        item = dict(cik="123", adsh="0000000123-26-000008", filing_url=url, form="10-Q", currency="USD",
                    fiscal_period="Q2", period_end="2026-06-30", filed_date="2026-08-01", amended_later="False",
                    revenue="12000.0")
        row = dict(entity="A", publisher="SEC EDGAR", currency="USD", published_at=item["filed_date"],
                   period_end="2026-06-27", source_id="sec-123-quarter-2026-06-27", revenue="12000")
        def check(**changes):
            return filing_archive.verify(dict(item, **changes), "A", {(url, "quarter"): row})
        self.assertEqual(check(), "same_filing")
        self.assertEqual(check(period_end="2026-06-27"), "exact")
        self.assertEqual(check(revenue="11999"), "conflict")
        self.assertEqual(check(period_end="2026-05-31"), "identity_mismatch")
        for changes in (dict(currency="EUR"), dict(cik="456"), dict(form="10-K"), dict(revenue="NaN"),
                        dict(filing_url=url+"?external"), dict(amended_later="True"), dict(filed_date="2026-11-01")):
            self.assertEqual(check(**changes), "invalid")


class IssuerPDFTests(unittest.TestCase):
    cover = "SAN JOSE, Calif. – Dec. 9, 2026 – Adobe reported financial results for its fourth quarter"
    table = ("Condensed Consolidated Statements of Income (In millions, except per share data; unaudited) "
             "Three Months Ended Twelve Months Ended November 27, 2026 November 28, 2025 "
             "November 27, 2026 November 28, 2025 Revenue: Subscription ... $ 1,100 $ 111 "
             "Product ... 84 50 Services and other ... 16 15 Total revenue ... 1,200 990 5,123 5,000 Costs ...")

    def test_quarter_table_requires_all_deere_components_and_years(self):
        cover = ("MOLINE, Illinois (November 25, 2026) — Deere & Company reported net income of "
                 "$10 million for the fourth quarter ended November 1, 2026")
        table = ("DEERE & COMPANY FOURTH QUARTER 2026 PRESS RELEASE (In millions of dollars) Unaudited "
                 "Three Months Ended Years Ended November 1 November 2 % November 1 November 2 % "
                 "2026 2025 Change 2026 2025 Change Net sales and revenues: Production & Precision Ag "
                 "net sales $ 320 $ 20 0 $ 300 20 Small Ag & Turf net sales 200 192 Construction & "
                 "Forestry net sales 290 250 Financial Services revenues 120 90 Other revenues 70 10 "
                 "Total net sales and revenues $ 1,000 $ 980 2 $ 4,000 $ 3,700")
        result = issuer_pdf.parse([cover, table], "deere", TODAY)
        self.assertEqual(result[1:3], (date(2026, 11, 1), "1000000000"))
        for bad in (table.replace("1,000", "1,020"), table.replace("1 November", "3 November"),
                    table.replace("Three Months", "Nine Months"), table.replace("millions", "billions")):
            self.assertIsNone(issuer_pdf.parse([cover, bad], "deere", TODAY))

    def test_cdn_redirect_only_for_linked_assets_and_expected_host(self):
        source = dict(cik=315189, host="www.deere.com", layout="deere")
        link = "https://johndeere.widen.net/content/id/original/deere-4q26-earnings-release.pdf?u=pub"
        self.assertEqual(issuer_pdf.release(f'href=&quot;{link}&quot;', source), link)
        self.assertIsNone(issuer_pdf.release(link.replace("widen.net/", "widen.net.fake/"), source))
        for target, expected in (("https://cf-store.widencdn.net/object", True),
                                 ("https://cf-store.widencdn.net.invalid/object", False)):
            response = HTTPError(link, 303, "redirect", {"Location": target}, None)
            with patch.object(issuer_financials, "fetch", side_effect=[response, b"%PDF-"]) as fetch:
                if expected:
                    self.assertEqual(issuer_financials.read_page(link), b"%PDF-")
                    fetch.assert_called_with(target, follow_redirects=False)
                else:
                    with self.assertRaises(HTTPError):
                        issuer_financials.read_page(link)
                    self.assertEqual(fetch.call_count, 1)

    def test_wire_host_does_not_identify_the_company(self):
        source = dict(publisher="Example Inc.", ticker="EX")
        url = "https://www.prnewswire.com/news-releases/example-quarterly-results-12345.html"
        page = "<p>News provided by Example Inc.</p> Example Inc. (NASDAQ: EX) <p>SOURCE Example Inc.</p>"
        self.assertTrue(issuer_financials.wire_attribution(page, url, source))
        for bad in (page.replace("EX)", "OTHER)"), page.replace("SOURCE", "Last"),
                    page.replace("provided by Example", "provided by Other"), "<script>" + page + "</script>"):
            self.assertFalse(issuer_financials.wire_attribution(bad, url, source))

    def test_only_official_pdf_and_only_the_current_quarter(self):
        source = dict(cik=796343, brand="Adobe", host="www.adobe.com", index="/earnings", format="pdf", layout="adobe")
        path = "/cc-shared/assets/investor-relations/pdfs/release.pdf"
        link = f'<a href="{path}#_blank">Earnings press release</a>'
        invalid = (link.replace(path, "https://other.example" + path) + link.replace(path, path + "?access=yes")
                   + link.replace("Earnings press release", "Slides"))
        self.assertIsNone(issuer_pdf.release(invalid, source))
        read = Mock(side_effect=[invalid + link, b"%PDF-sample"])
        with patch.object(issuer_pdf, "text_pages", return_value=[self.cover, self.table]):
            entry, row = issuer_financials.read_issuer("Adobe", source, TODAY, read)
        self.assertEqual(entry["requests"], 2)
        self.assertEqual(row["source_url"], "https://www.adobe.com" + path)
        self.assertEqual(row["revenue"], "1200000000")
        self.assertEqual(row["period_end"], "2026-11-27")
        self.assertIn("PDF p.2", row["revenue_evidence"])

    def test_reject_wrong_units_unverified_or_stale_totals(self):
        for before, after in [("1,200", "1,201"), ("millions", "thousands"), ("millions", "EUR in millions"),
                              ("Three Months", "Nine Months"), ("Consolidated", "Segment")]:
            self.assertIsNone(issuer_pdf.parse([self.cover, self.table.replace(before, after)], "adobe", TODAY))
        self.assertIsNone(issuer_pdf.parse([self.cover, self.table, self.table], "adobe", TODAY))
        self.assertIsNone(issuer_pdf.parse([self.cover, self.table], "adobe", date(2027, 10, 1)))
        with self.assertRaises(ValueError):
            issuer_pdf.text_pages(b"not a PDF")

    def test_calendar_quarter_checks_segment_sum_and_year(self):
        cover = "Financial and Operational Schedules & Non-GAAP Reconciliations October 21, 2026 3Q2026 EARNINGS"
        sheet = ("AT&T Inc. Financial Data Consolidated Statements of Income Dollars in millions Unaudited "
                 "Third Quarter Percent Nine-Month Period Percent 2026 2025 Change Operating Revenues "
                 "Service $ 200 $ 100 Equipment 45 29 Total Operating Revenues 245 129 3.0 % 700 600")
        result = issuer_pdf.parse([cover, sheet], "att", TODAY)
        self.assertEqual(result[1:3], (date(2026, 9, 30), "245000000"))
        for bad in (sheet.replace("Third", "First"), sheet.replace("Service $ 200", "Service $ 110"),
                    sheet.replace("2026 2025", "2025 2026")):
            self.assertIsNone(issuer_pdf.parse([cover, bad], "att", TODAY))


class PublicSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        radar_cli.init_db(self.conn)
        ctx = patch.dict(os.environ, MR_BATCH_ID="sample1", MR_WINDOW_END="2026-12-28T08:00:00+08:00")
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_public_author_requires_independent_matching_metadata(self):
        title = "浏览器插件支持批量备份与文件导出"
        url = "https://mp.weixin.qq.com/s/abcdefghijk"
        account = "测试公众号"
        index = dict(id="202611010705", source_url=url, title=title, date="2026-11-01",
                     article_path="articles/2026/2026-11-01-0705.md")
        spec = dict(repo="publisher/archive", biz="abcd1234", public_markdown=True)
        with self.conn:
            radar_cli.insert_signal(self.conn, "微信公众号", "公众号历史索引", "工具", "", title, "",
                                    account, "公众号深度拆解", "历史回补 · 标题索引", "", url,
                                    source_published_at=index["date"], published_time_source="wechat_author_date")
        meta = dict(status="published", archive_id=index["id"], account=account, title=title,
                    date=index["date"], source_url=url)
        passage = "浏览器插件新增自动同步文件到本地功能，支持一键备份多个文件。"

        def run(fields, body=passage, item=index):
            doc = "---\n" + "\n".join(k + ": " + json.dumps(v) for k, v in fields.items()) + "\n---\n" + body
            fetch = Mock(side_effect=[json.dumps([item]), doc])
            _, report = wechat_directory.collect(self.root, [(account, spec)], market_now(),
                                                  fetch=fetch, conn=self.conn)
            return report, fetch

        for key in meta:
            self.assertEqual(run(dict(meta, **{key: "other"}))[0]["history_enriched"], 0, key)
        self.assertEqual(run(meta, item=dict(index, article_path="../other.md"))[1].call_count, 1)
        self.assertEqual(run(meta, "> " + passage)[0]["history_enriched"], 0)
        self.assertEqual(run(meta, "~~~\n" + passage + "\n~~~")[0]["history_enriched"], 0)
        for prefix in ("欢迎大家进VIP群，", "加入社群领取资料，", "私信我，"):
            self.assertEqual(run(meta, prefix + passage)[0]["history_enriched"], 0)
        report, fetch = run(meta)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual((report["history_enriched"], report["new_signals"]), (1, 0))
        self.assertEqual(wechat_summary([], {"微信公众号目录": report}, {})["history_enriched"], 1)
        self.assertEqual(run(meta)[1].call_count, 1)
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual((row["content"], row["source_url"], row["source_published_at"]), (passage, url, index["date"]))

    def test_independent_publisher_link_never_supplies_wechat_body(self):
        from collectors import wechat_references
        article = "https://www.infoq.cn/article/verified123"
        title = "浏览器插件支持批量备份与文件导出"
        body = "浏览器插件新增自动同步文件到本地功能，支持一键备份多个文件。"
        row = dict(id=11, author_or_app="AI前线", channel="微信公众号", title=title, content="",
                   source_url="https://mp.weixin.qq.com/s/abcdefghijkl", published_time_source="wechat_archive_pubdate",
                   source_published_at="2026-12-26T16:05:00+00:00")
        html = (f'<title>{title} - InfoQ</title><ul class="read-time"><li>2026-12-27</li></ul>'
                f'<article><p>{body}</p></article>')
        verify = wechat_references.verify
        self.assertEqual(verify(row, article, html), "verified")
        self.assertEqual(verify(row, article.replace(".cn/", ".cn.evil/"), html), "wrong_site")
        self.assertEqual(verify(row, article, html.replace("12-27", "12-26")), "date_mismatch")
        self.assertEqual(verify(row, article, html.replace(title, title + "下篇")), "title_mismatch")
        self.assertEqual(verify(row, article, html.replace(body, "")), "insufficient_detail")
        stored = dict(id=11, title=title, day="2026-12-27", url=article, source_url=row["source_url"])
        file = self.root / "data/wechat_references.json"
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps({"references": [stored]}), encoding="utf8")
        other = dict(row, source_url=row["source_url"] + "1")
        wechat_references.attach(self.root, [row, other])
        self.assertNotIn("related_article", other)
        self.assertEqual(row["related_article"]["url"], article)
        self.assertEqual((row["content"], row["source_url"]), ("", stored["source_url"]))

    def test_reprints_require_the_same_link_author_title_and_beijing_minute(self):
        from collectors import wechat_references
        row = dict(id=3, channel="微信公众号", author_or_app="软件观察", title="编辑器更新【扩展】",
                   source_url="https://mp.weixin.qq.com/s/abcdefghijklmn", content="",
                   published_time_source="wechat_archive_pubdate", source_published_at="2024-03-02T23:04:27Z")
        copy = dict(account="软件观察", title="编辑器更新〖扩展〗", source_url=row["source_url"],
                    minute="2024-03-03 07:04", url="https://www.xinfinite.net/t/topic/123")
        file = self.root / "data/wechat_references.json"
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps({"references": [], "reprints": [copy]}), encoding="utf-8")
        other = dict(row, content="正文已经恢复")
        wechat_references.attach(self.root, [row, other])
        self.assertEqual(row["reprint_url"], copy["url"])
        self.assertFalse(row["content"])
        self.assertNotIn("reprint_url", other)
        for change in ({"title": "编辑器更新"}, {"minute": "2024-03-03 07:05"}, {"account": "另一个作者"},
                       {"source_url": row["source_url"] + "x"}, {"url": copy["url"] + "?query=1"}):
            self.assertFalse(wechat_references.same_article(row, dict(copy, **change)))

    def test_history_rotation_covers_busy_windows_and_rejects_extra_parameters(self):
        with self.conn:
            for i in range(31):
                url = f"https://mp.weixin.qq.com/s/abcdefghij{i:02d}"
                if i == 30:
                    url += "?key=discard"
                radar_cli.insert_signal(self.conn, "微信公众号", "公众号历史索引", "工具", "",
                                        f"浏览器插件支持批量备份与文件导出第{i}版", "", f"账号{i % 4}",
                                        "公众号深度拆解", "历史回补 · 标题索引", "", url,
                                        source_published_at="2026-11-01", published_time_source="wechat_archive_pubdate")
        visited = set()
        for slot in range(32):
            urls = list(public_feeds.historical_originals(self.conn, slot, 10))
            self.assertEqual(len(urls), 10)
            self.assertTrue(all("?" not in u for u in urls))
            visited.update(urls[:2])
        self.assertEqual(len(visited), 30)

    def test_history_enriches_verified_body_without_changing_observation_or_inserting(self):
        url = "https://mp.weixin.qq.com/s/abcdefghijklmn"
        title = "浏览器插件支持批量备份与文件导出"
        passage = "浏览器插件新增自动同步文件到本地功能，支持一键备份多个文件。"
        with self.conn:
            radar_cli.insert_signal(self.conn, "微信公众号", "公众号历史索引", "工具", "", title, "",
                                    "测试公众号", "公众号深度拆解", "历史回补 · 标题索引", "", url,
                                    source_published_at="2026-11-01", published_time_source="wechat_archive_pubdate")
        selected = public_feeds.historical_originals(self.conn, 9, 2)
        self.assertEqual(list(selected), [url])
        item = selected[url]
        now = market_now()
        stamp = now.replace(month=11, day=1)
        page = '<div id="js_content"><p>' + passage + '</p></div>'
        def restore(when=stamp, headline=title, body=page):
            return public_feeds.restore_original(self.conn, item, url, body, headline, when)
        self.assertEqual(restore(now), "date_mismatch")
        self.assertEqual(restore(headline=title + "第二篇"), "title_mismatch")
        self.assertEqual(restore(body="<div>" + passage + "</div>"), "insufficient_detail")
        self.assertEqual(restore(), "history_enriched")
        self.assertEqual(restore(), "already_collected")
        self.assertFalse(public_feeds.historical_originals(self.conn, 10, 2))
        row = self.conn.execute("SELECT * FROM raw_signals").fetchone()
        self.assertEqual((row["content"], row["source_published_at"]), (passage, "2026-11-01"))
        summary = wechat_summary([], {"微信公众号原文": {"history_enriched": 1}}, {})
        self.assertEqual((summary["valid"], summary["history_enriched"]), (0, 1))

    def test_verified_page_summary_only_fills_its_own_history_entry_once(self):
        url = "https://mp.weixin.qq.com/s/aBCdefghiJklmn"
        title = "开源浏览器插件新增本地文档备份"
        summary = "插件支持批量导出文件，并在本地按时间自动整理文档。"
        when = market_now().replace(month=11, day=1)
        for address, headline in ((url, title), (url + "x", title + "测试版")):
            with self.conn:
                radar_cli.insert_signal(self.conn, "微信公众号", "公众号历史索引", "工具", "", headline, "",
                                        "测试公众号", "公众号深度拆解", "历史回补 · 标题索引", "", address,
                                        source_published_at="2026-11-01", published_time_source="wechat_archive_pubdate")
        items = public_feeds.historical_originals(self.conn, 0, 2)
        def restore(address, desc, stamp=when):
            return public_feeds.restore_original(self.conn, items[address], address, "<html></html>",
                                                 items[address][1], stamp, summary=desc)
        self.assertEqual(restore(url, summary, when.replace(day=2)), "date_mismatch")
        self.assertEqual(restore(url, "扫码领取资料，" + summary), "irrelevant")
        self.assertEqual(restore(url, title), "insufficient_detail")
        self.assertEqual(restore(url, summary), "history_enriched")
        self.assertEqual(restore(url, summary), "already_collected")
        self.assertEqual(restore(url + "x", summary), "duplicate_passage")
        saved = self.conn.execute("SELECT content, metric_secondary FROM raw_signals WHERE source_url=?", (url,))
        self.assertEqual(tuple(saved.fetchone()), (summary, "历史回补 · 原文摘要"))

    def test_explicit_backoff_applies_between_manual_and_scheduled_runs(self):
        from collection_audit import pause_source, source_paused
        with patch.dict(os.environ, MR_BATCH_ID=""):
            pause_source(self.root, "微信公众号原文", "restricted", retry_seconds=86400)
        self.assertTrue(source_paused(self.root, "微信公众号原文", check_backoff=True))
        pause_source(self.root, "Google Play", "restricted", retry_seconds=86400)
        with patch.dict(os.environ, MR_BATCH_ID=""):
            self.assertTrue(source_paused(self.root, "Google Play", check_backoff=True))

    def test_play_shared_budget_and_challenge_stop(self):
        with patch.object(gp.client, "fetch", return_value=b"<title>Before you continue</title>") as fetch:
            audit = []
            list(gp.collect_google_play(self.conn, [("工具", "app.one"), ("工具", "app.two")],
                                        root=self.root, audit=audit))
            self.assertEqual(audit[0]["status"], "restricted")
            self.assertFalse(fetch.call_args.kwargs["follow_redirects"])
            self.assertEqual(fetch.call_count, 1)
            list(gp.collect_google_play(self.conn, [("工具", "app.other")], root=self.root))
            self.assertEqual(fetch.call_count, 1)
        with patch.object(gp.client, "fetch", side_effect=gp.AccessPaused("paused")):
            audit = []
            list(gp.collect_google_play(self.conn, [("工具", "app.one")], audit=audit))
            self.assertEqual((audit[0]["status"], audit[0]["pages"]), ("cooldown", 0))

    def test_community_topics_and_replies_mask_contact_details(self):
        raw = 'My sync fails for reader@example.org. Authorization: Bearer fake-value, password="test phrase"'
        cleaned = forum_feedback.public_text(raw)
        for value in ("reader@", "fake-value", "test phrase"):
            self.assertNotIn(value, cleaned)
        self.assertIn("sync fails", cleaned)

    def test_discourse_replies_need_a_visible_matching_topic_and_real_post_ids(self):
        name, parent = "Anki 社区", "https://forums.ankiweb.net/t/editor/42"
        title = "Editor stops responding after import"
        stamp = "2026-12-27T12:00:00+00:00"
        root = dict(id=41, post_number=1, topic_id=42, hidden=False, post_type=1)
        post = dict(root, id=80, post_number=2, created_at=stamp, username="reader",
                    cooked="<blockquote>quoted text</blockquote><p>My file import stops after ten cards.</p>")
        bad = [dict(post, post_number=i, **changes) for i, changes in enumerate([
            dict(hidden=True), dict(topic_id=32), dict(post_type=3), dict(id=None),
            dict(cooked="<blockquote>Another person's words</blockquote>"),
            dict(deleted_at=stamp), dict(created_at=""), dict(cooked="Thanks!")], 3)]
        payload = dict(id=42, visible=True, archetype="regular", title=title, created_at="2026-12-27T12:00:00.390Z",
                       post_stream=dict(posts=[root, post, *bad]))
        def read(data):
            return forum_feedback.replies(data, name, parent, "42", title, stamp)
        for changes in (dict(id=32), dict(visible=False), dict(title="Other"), dict(archetype="private_message"),
                        dict(created_at="2026-12-27T12:00:01Z")):
            with self.assertRaises(ValueError):
                read(dict(payload, **changes))
        row, = read(payload)
        self.assertEqual(row["source_url"], parent + "/2")
        self.assertNotIn("quoted", row["content"])
        with self.conn:
            radar_cli.insert_signal(self.conn, name, "公开产品社区", "学习", "", title, title, "", "", "", "",
                                    parent, source_published_at=stamp, published_time_source="forum_rss_pubdate")
        for expected in (1, 0):
            report = dict(review_rows_added=0)
            fetch = Mock(return_value=payload)
            forum_feedback.collect(self.conn, self.root, name, market_now(), report, fetch=fetch)
            self.assertEqual(report["review_rows_added"], expected)
            fetch.assert_called_once_with("https://forums.ankiweb.net/t/42.json")

    def test_google_play_refusal_blocks_next_batch(self):
        fail = Mock(side_effect=HTTPError("https://play.google.com/", 429, "slow", {"Retry-After": "3600"}, None))
        for batch in ("run1", "run2"):
            with patch.dict(os.environ, MR_BATCH_ID=batch):
                audit = []
                list(gp.collect_google_play(self.conn, [("app", "app.one"), ("app", "app.two")],
                                            fetch=fail, audit=audit, root=self.root))
        self.assertEqual(fail.call_count, 1)
        self.assertEqual(audit, [dict(status="cooldown")])

    def test_reuse_one_active_region_and_keep_room_for_exploration(self):
        package = "example.app"
        url = gp.GOOGLE_PLAY + "?id=" + package
        save_comment(self.conn, dict(channel="Google Play", parent_url=url,
                                     source_url=url + "&reviewId=one&hl=fr&gl=FR", comment_id="one",
                                     content="I cannot export my files", commented_at="2026-12-27"))
        info = {"name": "Example", "@type": "SoftwareApplication", "url": url}
        page = '<script type="application/ld+json">' + json.dumps(info) + '</script>'
        review = ('<header data-review-id="two"><span class="bp9Aid">27 décembre 2026</span></header>'
                  '<div class="h3YV2d">File sync is broken</div>')
        audit = []
        visit = Mock(side_effect=lambda u: page + review if "gl=FR" in u else page)
        with patch.object(gp, "regional_pages", return_value=("ja&gl=JP", "en_IN&gl=IN", "zh_TW&gl=TW")):
            counts = list(gp.collect_google_play(self.conn, [("app", package)], fetch=visit,
                                                 audit=audit, supplement=True))
        self.assertEqual(counts, [(1, 1)])
        self.assertEqual(audit[0]["supplemental_regions"], ["FR", "JP", "IN"])
        self.assertEqual(len({request.args[0] for request in visit.call_args_list}), 6)

    def test_remember_only_recent_allowed_regions(self):
        url = gp.GOOGLE_PLAY + "?id=app.test"
        for index, (day, locale) in enumerate([("2026-12-10", "ja&gl=JP"), ("2026-12-26", "fr&gl=FR"),
                                               ("2026-12-27", "other&gl=ZZ")]):
            save_comment(self.conn, dict(channel="Google Play", parent_url=url,
                                         source_url=f"{url}&reviewId={index}&hl={locale}", comment_id=str(index),
                                         content="Cannot save file number " + str(index), commented_at=day))
        self.assertEqual(gp.recent_region(self.conn, "app.test", "2026-12-25", "2026-12-28"), "fr&gl=FR")
        self.assertEqual(gp.recent_region(self.conn, "app.test", "2026-12-27", "2026-12-28"), "")
        self.assertEqual(gp.recent_region(self.conn, "app.other", "2026-12-25", "2026-12-28"), "")

    def test_store_regressions_need_concrete_missing_function_or_context(self):
        for text, rule in [("旧版的批量上传功能更新后不见了", "store-feature-removed"),
                           ("刚才说过的话题又忘记了", "store-conversation-history"),
                           ("我自己清理后之前的聊天记录全没了", ""),
                           ("之前的模式挺好，现在更好用了", "")]:
            for channel in ("Google Play", "App Store", "V2EX"):
                result = default_rules().evaluate({"channel": channel, "comment_id": "r", "content": text})
                names = {m["rule_id"] for m in result["matches"] if m["rule_id"].startswith("store-")}
                self.assertEqual(names, {rule} if rule and channel != "V2EX" else set())

    def test_use_context_for_ambiguous_catalog_items(self):
        cl = default_classifier()
        for title, content, topic in [
            ("Wishlist", "Track wishlist items, prices and shops", "daily_life_apps"),
            ("Archive", "Store your birth charts for friends and family", "daily_life_apps"),
            ("Archive", "Read a birth chart", "unclassified"),
            ("故事", "视频看故事，单列视频流欣赏小说故事", "media"),
            ("Telegram", "专注于安全通讯的应用程序", "communication"),
            ("出行", "Rideshare, taxi cabs, and more", "daily_life_apps"),
            ("备份工具", "文件分层存储与自动备份管理软件", "general_tools"),
            ("Find the Next Step", "Get the next action from your notes and tasks", "focus"),
            ("Connect the Dots", "Find links between scattered ideas and notes", "notes"),
            ("Creator", "Manage creative projects, tasks and resources", "content_operations"),
            ("Devotion", "Wellness dashboard to nurture your mind", "health"),
            ("设备", "戴尔 U 系列显示器一般什么时候出新款", "robotics"),
            ("问题", "gmail 账号的归属地突然改变", "accounts"),
            ("问题", "每个人都能很快地做软件给自己用", "unclassified"),
        ]:
            self.assertEqual(cl.category({"title": title, "content": content})[0], topic, content)

    def test_unknown_titles_remain_unknown_and_context_wins(self):
        cl = default_classifier()
        for title, topic in [("用药提醒", "health"), ("孩子的数理思维启蒙", "children_content"),
                             ("Travel Wishlist", "daily_life_apps"), ("Find the Next Step", "unclassified"),
                             ("Wishlist", "unclassified"), ("Writing assistant", "content_operations")]:
            self.assertEqual(cl.category({"title": title})[0], topic, title)
        self.assertEqual(cl.category({"title": "用药提醒", "category": "笔记与知识管理"}), ("notes", "category"))
        packages = [pkg for _, pkg in consumer_queries()["google_play"]]
        self.assertEqual(len(packages), len(set(packages)))


if __name__ == "__main__":
    unittest.main()
