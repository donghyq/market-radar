import json
from datetime import date
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from collectors.china_financials import cumulative_revenues
from collectors.policy_notices import miit_candidates
from collectors.product_feedback import listed_app_reviews, product_manifest, read_app, store_release
from collectors.sec_financials import consolidated_reports
from institution_rules import default_rules


class EnterpriseAutomationTest(unittest.TestCase):
    def test_product_manifest_rejects_an_unrelated_application(self):
        manifest = product_manifest(ROOT)
        assistant = next(row for row in manifest["products"] if row["id"] == "doubao-ios")
        with self.assertRaises(ValueError):
            read_app(assistant, fetch_page=lambda url: json.dumps({"results": [
                {"trackId": assistant["app_id"], "trackName": "豆包爱学"}]}).encode())
        app = {"trackId": assistant["app_id"], "trackName": "豆包 - AI 助手", "version": "1.2.3",
               "currentVersionReleaseDate": "2026-11-26T00:00:00Z"}
        self.assertEqual(read_app(assistant, fetch_page=lambda url: json.dumps({"results": [app]}).encode()), app)
        release = store_release(dict(assistant, region="中国"), app)
        self.assertEqual(default_rules().classify("research_directions", release)["category"], "产品发布")
        self.assertEqual(release["source_id"], f"appstore-{assistant['app_id']}-1.2.3")

    def test_public_store_page_rejects_editorial_entries_and_other_apps(self):
        review = {"$kind": "Review", "id": "51", "rating": 3, "contents": "实际应用体验", "date": "2026-11-02"}
        payload = {"data": [{"intent": {"storefront": "cn", "id": "101"}, "data": {"items": [
            {"sourceType": "user", "review": review},
            {"sourceType": "editorsChoice", "review": dict(review, id="52")},
            {"sourceType": "user", "review": dict(review, id="53", moreAction={"pageData": {"adamId": "102"}})},
        ]}}]}
        html = '<script id="serialized-server-data">' + json.dumps(payload) + '</script>'
        reviews = listed_app_reviews(html, 101)
        self.assertEqual([(row["comment_id"], row["source_metric"]) for row in reviews], [("51", "3 星")])
        self.assertEqual(reviews[0]["comment_time_source"], "appstore_product_page_review_date")
        with self.assertRaises(ValueError):
            listed_app_reviews(html, 100)

    def test_policy_discovery_normalizes_link_duplicates_and_rejects_drafts_and_reposts(self):
        config = json.loads((ROOT / "rules/institutions/collection.json").read_text("utf-8"))["miit"]
        path = lambda digit: "/zwgk/zcwj/wjfb/tz/art/2026/art_" + digit * 32 + ".html"
        page = (f'<a href="{path("a")}">关于印发新一代通信网建设实施方案的通知</a>'
                f'<a href="http://www.miit.gov.cn{path("a")}">关于印发新一代通信网建设实施方案的通知</a>'
                f'<a href="{path("b")}">卫星通信管理办法（征求意见稿）</a>'
                f'<a href="https://example.com{path("c")}">关于印发人工智能发展规划的通知</a>'
                f'<a href="{path("d")}">关于开展人工智能赋能中小企业活动的通知</a>')
        self.assertEqual(miit_candidates(page, config), ["https://wap.miit.gov.cn" + path(x) for x in "ad"])
        rules = default_rules()
        row = {"title": "三部门关于印发《新一代通信网建设实施方案》的通知", "region": "中国",
               "publisher": "工业和信息化部"}
        labels = rules.classify("economic_policies", row)
        self.assertEqual((labels["industry"], labels["category"]), ("信息产业与通信", "产业经济政策"))
        self.assertNotEqual(rules.classify("research_directions", row)["industry"], labels["industry"])
        self.assertEqual(rules.classify("financial_reports", {"industry": "通信与网络设备"})["industry"], "通信与网络设备")

    def test_cninfo_subtracts_cumulative_adjacent_periods_and_keeps_unknown_publication_dates(self):
        item = dict(SECCODE="000063", yr=2026, Q1=30000, Q2=61000, Q3=None, Q4=120000)
        rows = cumulative_revenues([item], "中兴通讯", "000063", date(2027, 1, 1))
        self.assertEqual([(row["period_label"], row["revenue"]) for row in rows],
                         [("2026 Q1", "30000000000"), ("2026 Q2", "31000000000")])
        self.assertNotIn("published_at", rows[1])

    def test_sec_derives_fourth_quarter_only_for_a_complete_contiguous_fiscal_year(self):
        def row(fp, start, end, filed, val):
            return dict(fp=fp, start=start, end=end, filed=filed, val=val, fy=2025, accn="001-25-1",
                        form="10-K" if fp == "FY" else "10-Q")

        reports = [row("FY", "2025-01-01", "2025-12-31", "2026-02-01", 500),
                   row("Q1", "2025-01-01", "2025-03-31", "2025-04-21", 100),
                   row("Q2", "2025-04-01", "2025-06-30", "2025-07-21", 110),
                   row("Q3", "2025-07-01", "2025-09-30", "2025-10-21", 120)]
        payload = {"cik": 1, "facts": {"us-gaap": {"Sales": {"units": {"USD": reports}}}}}
        config = {"cik": 1, "revenue_tag": "Sales"}
        rows = consolidated_reports(payload, "Example", config, date(2026, 12, 2))
        q4, = [row for row in rows if row["period_label"].endswith(" Q4")]
        self.assertEqual(q4["revenue"], "170")
        self.assertIn("全年 500", q4["revenue_evidence"])
        reports[2]["start"] = "2025-04-02"
        self.assertFalse(any(row["period_label"].endswith(" Q4") for row in consolidated_reports(payload, "Example", config, date(2026, 12, 2))))
