import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import collect_institutions as cli
from collectors import issuer_financials as web
from domain_libraries import domain_snapshot
from enterprise_profiles import enterprise_profiles


SOURCE = {"host": "ir.example.com", "brand": "Example", "cik": 42}
URL = "https://ir.example.com/news/Example-Third-Quarter-Results/"
RSS = f"<rss><channel><item><link>{URL}</link></item></channel></rss>"
TODAY = date(2026, 12, 28)
HEADER = """<title>Example Reports Third Quarter Results</title>
<time datetime="2026-11-03"></time><p>Outlook: Total revenue $900 billion</p>"""
TABLE = """<table><tr><th>Condensed Consolidated Statements of Operations (in millions)</th></tr>
<tr><th>Three months ended S eptember 30,</th><th>Nine months ended September 30,</th></tr>
<tr><th>2025</th><th>2026</th><th>2025</th><th>2026</th></tr>
<tr><td>Subscription revenue</td><td>456</td><td>400</td></tr>
<tr><td>Total net revenue</td><td>$</td><td>984</td><td>$</td><td>1,286.5</td>
<td>2,600</td><td>3,458</td></tr></table>"""
PAGE = HEADER + TABLE


def parse(page=PAGE):
    return web.parse_release(page, URL, SOURCE, "Example", TODAY)


class OfficialStatementTests(unittest.TestCase):
    def test_reversed_dates_quarter_before_ytd_and_decimal_scale(self):
        row = parse()
        self.assertEqual(row["revenue"], "1286500000")
        self.assertEqual(row["source_id"], "issuer-42-quarter-2026-09-30")
        self.assertEqual(row["published_at"], "2026-11-03")
        self.assertEqual(row["source_url"], URL)
        self.assertIn("1,286.5", row["revenue_evidence"])

    def test_external_caption_date_and_distinct_share_units(self):
        url = URL.replace("Results", "Earnings")
        links = web.release_links(f'<a href="{url}">Q3</a>', dict(SOURCE, index="/news/", format="html"))
        self.assertEqual(list(links), [url])
        header = ("<title>Example Q3 Earnings - Oct 28, 2026</title>"
                  "<h2>Consolidated Condensed Statements of Operations</h2>"
                  "<p>In millions, shares in thousands</p>")
        table = ("<table><tr><th>Quarter Ended</th></tr>"
                 "<tr><td>Sep. 30, 2026</td><td>Sep. 30, 2025</td></tr>"
                 "<tr><td>Service revenue</td><td>3</td><td>1</td></tr>"
                 "<tr><td>Lease revenue</td><td>7</td><td>4</td></tr>"
                 "<tr><td>Total revenue</td><td>10</td><td>5</td></tr></table>")
        parts = {}
        row = web.parse_release(header + table, url, SOURCE, "Example", TODAY, breakdown=parts)
        self.assertEqual((row["revenue"], row["published_at"]), ("10000000", "2026-10-28"))
        self.assertEqual(parts, {"Service revenue": "3000000", "Lease revenue": "7000000"})
        self.assertEqual(web.component_amounts([["Service revenue", "3"], ["Lease revenue", "6"]], 0, 1, 10), {})
        for invalid in ("<table><tr><td>Other</td></tr></table>", "Non-GAAP", "In thousands", "Preliminary"):
            self.assertIsNone(parse(header + invalid + table), invalid)

    def test_quarter_end_with_split_dates_and_full_year_columns(self):
        result = web.statement([
            ["Consolidated Statements of Income (in thousands)"],
            ["Quarter Ended", "Year Ended"],
            ["October 31,", "November 1,", "October 31,", "November 1,"],
            ["2026", "2025", "2026", "2025"],
            ["Net sales", "$ 329,100", "335,600", "1,333,333", "1,123,456"]
        ], TODAY)
        self.assertEqual(result[:2], (date(2026, 10, 31), "329100000"))

    def test_reject_wrong_company_unsupported_or_ambiguous_disclosures(self):
        for page in (PAGE.replace("Example", "Other"), PAGE.replace("Reports", "To Announce"),
                     PAGE.replace("in millions", "in euros"), PAGE.replace("in millions", "EUR in millions"),
                     PAGE.replace("2026-11-03", "2026-12-30"), PAGE.replace("2026-11-03", "2025-11-03"),
                     PAGE.replace("Three months", "Six months"), PAGE.replace("1,286.5", ""),
                     PAGE.replace("Consolidated", "Non-GAAP Consolidated"),
                     PAGE.replace("Total net revenue", "Segment revenue"),
                     PAGE + TABLE.replace("1,286.5", "1,286.6")):
            with self.subTest(page=page):
                self.assertIsNone(parse(page))

    def test_first_party_links_only_and_no_announcement_of_future_call(self):
        homepage = dict(SOURCE, index="/overview/default.aspx")
        a = lambda url: f'<a href="{url}">results</a>'
        index = "".join(a(url) for url in (URL.replace("ir.", "evil."), URL + "results.pdf",
                        URL.replace("Example-", "Example-to-announce-"), URL + "?token=abc",
                        URL.replace("https:", "http:"), URL))
        self.assertEqual(list(web.release_links(index, homepage)), [URL])
        self.assertEqual(list(web.release_links(RSS, SOURCE)), [URL])
        sitemap = f'<urlset xmlns="urn:map"><url><loc>{URL}</loc></url></urlset>'
        self.assertEqual(list(web.release_links(sitemap, dict(SOURCE, index="/sitemap.xml"))), [URL])

    def test_site_restrictions_and_bad_index_are_isolated(self):
        for exc, reason, status, requests in (
            (web.AccessPaused("cooldown"), "cooldown_or_budget", "skipped", 0),
            (HTTPError(URL, 403, "Denied", {}, None), "http_403", "failed", 1),
            (ValueError("unreadable"), "parse_error", "failed", 1),
        ):
            def denied(url):
                raise exc
            entry, row = web.read_issuer("Example", SOURCE, TODAY, denied)
            self.assertIsNone(row)
            self.assertEqual((entry["reason"], entry["status"], entry["requests"]), (reason, status, requests))
        entry, _ = web.read_issuer("Example", SOURCE, TODAY, lambda url: "<rss/>")
        self.assertEqual(entry["reason"], "no_recent_release")

    def test_all_configured_issuers_have_unique_sec_profiles(self):
        path = ROOT / "rules/enterprise/quarterly_sources.json"
        sites = json.loads(path.read_text(encoding="utf-8"))["issuer_web"]
        ciks = [int(p["sec"]["cik"]) for p in enterprise_profiles(ROOT).values() if p.get("sec")]
        self.assertEqual(len(set(s["cik"] for s in sites)), len(sites))
        for site in sites:
            self.assertEqual(ciks.count(site["cik"]), 1)
            self.assertRegex(site["host"], r"^[a-z0-9.-]+$")
            self.assertNotEqual(site["host"], "data.sec.gov")


class IssuerCollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "rules/enterprise").mkdir(parents=True)
        (self.root / "data").mkdir()
        (self.root / "rules/enterprise/quarterly_sources.json").write_text(
            json.dumps({"issuer_web": [SOURCE]}), encoding="utf-8")
        self.profiles = {"Example": {"sec": {"cik": 42}}, "Other": {"sec": {"cik": 99}}}
        (self.root / "data/enterprise_profiles.json").write_text(
            json.dumps({"companies": self.profiles}), encoding="utf-8")
        self.row = parse()
        self.sec = dict(self.row, source_id="sec-42-quarter-2026-09-30", publisher="SEC EDGAR",
                        source_url="https://www.sec.gov/Archives/42/test.htm", accounts_receivable="85")
        self.clock = patch.object(web, "market_today", return_value=TODAY)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def store(self, row, stamp):
        return domain_snapshot(self.root, "enterprise", [("financial_reports", [row], None, stamp)])["financial_reports"]

    def test_sec_precedence_in_both_orders_even_if_older(self):
        self.store(self.row, "2026-12-10")
        self.store(self.sec, "2026-12-01")
        result = self.store(self.row, "2026-12-20")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["publisher"], "SEC EDGAR")
        self.assertEqual(result[0]["accounts_receivable"], "85")
        annual = dict(self.sec, source_id="sec-42-annual-2026-09-30", period_kind="annual")
        self.assertEqual(len(self.store(annual, "2026-12-22")), 2)

    def test_existing_sec_matches_or_differences_never_overwrite_it(self):
        self.store(self.sec, "2026-12-01")
        for value, outcome in (("42", "conflict"), (self.row["revenue"], "confirmed")):
            summary, entries = {}, [{"status": "read"}]
            self.assertFalse(web.reconcile(self.root, [dict(self.row, revenue=value)], entries, summary))
            self.assertEqual(summary[outcome], 1)
            self.assertEqual(entries[0]["outcome"], outcome)

    def test_conflict_reason_preserves_previous_and_official_basis(self):
        self.store(dict(self.sec, revenue="3000", revenue_evidence="全年减前三季度"), "2026-12-01")
        for value, parts, reason in [("10000", {"Service revenue": "3000", "Lease revenue": "7000"},
                                     "prior_matches_component"),
                                    ("2000", {}, "possible_derived_quarter_rounding"),
                                    ("6000", {}, "different_amount")]:
            entries = [{"status": "read", "revenue_components_usd": parts}]
            row = dict(self.row, revenue=value, revenue_evidence="Total revenues in thousands USD")
            self.assertFalse(web.reconcile(self.root, [row], entries, {}))
            self.assertEqual(entries[0]["review_reason"], reason)
            self.assertEqual(entries[0]["previous_revenue_usd"], "3000")
            self.assertEqual(entries[0]["issuer_basis"], row["revenue_evidence"])

    def test_only_supplement_missing_issuers(self):
        rows, entries, summary = web.collect_reports(self.root, self.profiles, missing={"Other"},
                                                     read=lambda _: self.fail("Unexpected request"))
        self.assertEqual((rows, entries, summary["uncovered"]), ([], [], 1))

    def test_standalone_and_repeat_do_not_request_sec(self):
        with patch.object(web, "read_page", side_effect=[RSS, PAGE] * 2), \
                patch.object(cli.sec, "collect_reports", side_effect=AssertionError), \
                patch.object(cli, "write_collection_coverage") as log:
            for accepted in (1, 0):
                self.assertEqual(cli.collect_issuer_web(self.root), 0)
                _, channel, report = log.call_args.args
                self.assertEqual(channel, "issuer-web")
                self.assertEqual(report["issuer_web"]["accepted"], accepted)
        self.assertEqual(len(domain_snapshot(self.root, "enterprise")["financial_reports"]), 1)

    def test_sample_reads_one_release_without_publishing_or_contacting_sec(self):
        self.store(self.sec, "2026-11-04")
        archive = self.root / "data/enterprise.json"
        before = archive.read_bytes()
        with (patch.object(web, "read_page", side_effect=[RSS, PAGE]) as read,
              patch.object(cli.sec, "collect_reports", side_effect=AssertionError),
              patch.object(cli, "write_collection_coverage", side_effect=AssertionError)):
            self.assertEqual(cli.collect_issuer_sample("Example", self.root), 0)
        self.assertEqual(read.call_count, 2)
        result = json.loads((self.root / ".market-radar/issuer-sample.json").read_text(encoding="utf-8"))
        self.assertEqual(result["filing"]["source_url"], URL)
        self.assertEqual(result["comparison"]["confirmed"], 1)
        self.assertEqual(archive.read_bytes(), before)

    def test_sample_does_not_expand_when_source_or_release_is_missing(self):
        with patch.object(web, "read_page", return_value="<rss/>") as read:
            with self.assertRaises(ValueError):
                cli.collect_issuer_sample("Other", self.root)
            read.assert_not_called()
            self.assertEqual(cli.collect_issuer_sample("Example", self.root), 1)
            read.assert_called_once()
        self.assertFalse((self.root / "data/enterprise.json").exists())

    def test_routine_uses_issuer_sites_without_sec_requests_or_skipped_filings(self):
        for contact in ("", "existing@example.org"):
            with (self.subTest(contact=contact),
                  patch.dict(os.environ, MARKET_RADAR_SEC_ARCHIVE="", MARKET_RADAR_SEC_CONTACT=contact),
                  patch.dict(cli.SOURCES, enterprise=()), patch.object(cli.china_hiring, "sources", return_value=[]),
                  patch.object(cli.china_hiring, "deepseek", return_value=([], set())),
                  patch.object(cli.sec, "fetch", side_effect=AssertionError("SEC API disabled")),
                  patch.object(web, "read_page", side_effect=[RSS, PAGE]) as read,
                  patch.object(cli, "write_collection_coverage") as log):
                self.assertEqual(cli.collect("enterprise", self.root), 0)
                report = log.call_args.args[2]
                self.assertEqual(report["sec"]["mode"], "disabled")
                self.assertEqual((report["sec"]["attempted"], report["sec"]["skipped"]), (0, 0))
                self.assertFalse(any("SEC 财报" in item["source"] for item in report["sources"]))
                self.assertEqual(read.call_count, 2)
        self.assertEqual(len(domain_snapshot(self.root, "enterprise")["financial_reports"]), 1)

    def test_api_pause_supplements_while_archive_stays_offline(self):
        for mode in ("archive", "api"):
            summary = dict(mode=mode, failed=0, skipped=2, empty=0, paused_reason="cooldown")
            with patch.dict(cli.SOURCES, enterprise=()), patch.object(cli.china_hiring, "sources", return_value=[]), \
                    patch.object(cli.china_hiring, "deepseek", return_value=([], set())), \
                    patch.object(cli.sec, "collect_reports", return_value=([], [], summary)), \
                    patch.object(web, "read_page", side_effect=[RSS, PAGE]) as read, \
                    patch.object(cli, "write_collection_coverage") as log:
                self.assertEqual(cli.collect("enterprise", self.root), 1)
                report = log.call_args.args[2]
                self.assertEqual(report["sec"]["skipped"], 2)
                self.assertEqual(read.call_count, 2 if mode == "api" else 0)
                self.assertEqual(report.get("issuer_web", {}).get("accepted", 0), int(mode == "api"))
