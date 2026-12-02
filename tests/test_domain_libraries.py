import json
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import radar_cli
from collectors.china_hiring import deepseek_jobs, sample as sample_china_jobs, sources as china_job_sources
from collectors.enterprise_news import earnings_row
from collectors.public_institutions import ashby_jobs, greenhouse
from collectors.sec_financials import consolidated_reports
from database_paths import database_path
from domain_libraries import domain_snapshot, technology_snapshot
from import_employment import FILES, import_employment
from institution_rules import default_rules


class DomainLibrariesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_china_job_sources_rotate_one_public_query_per_site_each_day(self):
        with patch.multiple("collectors.china_hiring", meituan=lambda _: (), xiaomi=lambda _: (), jd=lambda _: ()):
            days = [list(china_job_sources(self.root, today=date(2026, 12, 2) + timedelta(days=offset)))
                    for offset in range(10)]
        self.assertTrue(all(len(day) == 3 for day in days))
        self.assertTrue(all(len(read.args[2]) == 1 for day in days for _, read in day))
        self.assertEqual([len({day[site][0] for day in days}) for site in range(3)], [6, 10, 6])

    def test_market_cap_is_replayed_without_becoming_revenue(self):
        rules = self.root / "rules" / "enterprise"
        rules.mkdir(parents=True)
        (rules / "industries.json").write_text(json.dumps(
            {"sectors":{"tech":{"industries":{"models":"大模型"}}}}), encoding="utf-8")
        data = self.root / "data"
        data.mkdir()
        valuation = dict(kind="market_cap", as_of="2026-12-01", ticker="TEST", currency="HKD",
                         close="1.055", shares=101, share_date="2026-11-20",
                         source="https://example.org/quotes", evidence="按已发行股本估算",
                         sources=[dict(label="股本", url="https://example.org/shares")])
        (data / "enterprise_profiles.json").write_text(json.dumps(
            {"verified_on":"2026-12-02","companies":{"Example":{"country":"CN","industry":"models",
                                                               "valuations":[valuation]}}}), encoding="utf-8")
        result = domain_snapshot(self.root,"enterprise")
        self.assertEqual(result, domain_snapshot(self.root,"enterprise"))
        row, = result["financial_reports"]
        self.assertEqual((row["equity_value"],row["revenue"],row["classification"]["category"]),
                         ("106.555","","上市市值"))
        self.assertEqual(json.loads(row["valuation_sources"]),valuation["sources"])

    def test_deepseek_public_job_links_and_incomplete_feed(self):
        job = dict(id="sample",title="模型工程师",functionName="AI 研发",locations=["北京市"],
                   descriptionHtml="<p>构建训练数据。</p>")
        payload = dict(crawledAt="2026-12-01T00:00:00Z",sourceUrl="https://app.mokahr.com/jobs#/",
                       total=1,jobs=[job])
        def bundle():
            return "JSON.parse('" + json.dumps(payload, ensure_ascii=False).replace("<",r"\x3C") + "')"
        rows, listed = deepseek_jobs(bundle())
        self.assertEqual(listed,{"sample"})
        self.assertEqual(rows[0]["source_url"],"https://app.mokahr.com/jobs#/job/sample")
        self.assertEqual(rows[0]["summary"],"构建训练数据。")
        payload["total"] = 2
        with self.assertRaises(ValueError):
            deepseek_jobs(bundle())

    def test_existing_market_wal_and_legacy_callers_share_ids_after_migration(self):
        legacy = self.root / "radar.db"
        with closing(sqlite3.connect(legacy)) as old, old:
            old.execute("PRAGMA journal_mode=WAL")
            old.execute("CREATE TABLE prior(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)")
            old.execute("INSERT INTO prior VALUES(42, 'old')")
        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda _: database_path(self.root, "market"), range(4)))
        self.assertEqual(set(paths), {self.root / "db/market.db"})
        self.assertFalse(legacy.exists())
        with closing(radar_cli.get_conn(legacy)) as conn, conn:
            self.assertEqual(conn.execute("INSERT INTO prior(name) VALUES('new')").lastrowid, 43)
        with closing(radar_cli.get_conn(paths[0])) as conn:
            self.assertEqual([r[0] for r in conn.execute("SELECT id FROM prior ORDER BY id")], [42, 43])

    def test_conflicting_databases_are_preserved(self):
        old = self.root / "radar.db"
        new = database_path(self.root, "market")
        for path, marker in [(old, 1), (new, 2)]:
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute(f"PRAGMA user_version={marker}")
        with self.assertRaises(FileExistsError):
            database_path(self.root, "market")
        for path, marker in [(old, 1), (new, 2)]:
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], marker)

    def test_archive_roundtrip_dedup_and_job_status_use_complete_source_only(self):
        row = dict(title="Engineer", entity="company", publisher="board", source_url="https://example.com/job/1",
                   source_id="1", region="美国", status="在招")
        def run(rows, board, day):
            complete = (board, {r["source_id"] for r in rows}) if board else None
            return domain_snapshot(self.root, "enterprise", [("job_postings", rows, complete, day)])["job_postings"]
        self.assertEqual(len(run([row, row], "board", "2026-11-01")), 1)
        self.assertEqual(run([], None, "2026-11-02")[0]["status"], "在招")
        moved = domain_snapshot(self.root, "enterprise", [("job_postings", [], ("board", {"1"}), "2026-11-02")])
        self.assertEqual(moved["job_postings"][0]["status"], "地点移出采集范围")
        self.assertEqual(run([], "board", "2026-11-03")[0]["status"], "已下架")
        self.assertEqual(run([row], "board", "2026-11-02")[0]["status"], "已下架")
        live = run([dict(row, source_url="https://example.com/job/reopened")], "board", "2026-11-04")
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["status"], "在招")
        (self.root / "db/enterprise.db").unlink()
        self.assertEqual(domain_snapshot(self.root,"enterprise")["job_postings"], live)
        self.assertFalse((self.root / "db/market.db").exists())

    def test_annual_employment_capture_replays_roles_and_keeps_source_dates(self):
        (self.root / "data").mkdir()
        snapshot = {"year": 2026, "observed_on": "2026-12-02", "companies": {
            "甲公司": {"sources": [
                {"url": "https://example.com/jobs", "publisher": "甲公司官网", "kind": "官方职位",
                 "published_on": "2026-11-30", "roles": [["软件工程师", "北京"], ["测试工程师", "上海"]]},
                {"url": "https://example.com/campaign", "publisher": "甲公司官网", "kind": "招聘公告"}
            ]}}}
        manifest = self.root / "data/employment_2026.json"
        manifest.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        first = domain_snapshot(self.root, "enterprise")["job_postings"]
        self.assertEqual(len(first), 2)
        self.assertEqual({r["published_at"] for r in first}, {"2026-11-30"})
        self.assertEqual({r["observed_at"] for r in first}, {"2026-12-02"})
        self.assertEqual({r["location"] for r in first}, {"北京", "上海"})
        self.assertEqual(domain_snapshot(self.root, "enterprise")["job_postings"], first)
        original = next(row for row in first if row["title"] == "软件工程师")
        sources = snapshot["companies"]["甲公司"]["sources"]
        sources[0]["roles"].pop(0)
        sources.append({"url": "https://example.com/jobs/official", "publisher": "甲公司官网", "kind": "官方职位",
                        "roles": [{"title": "软件工程师", "locations": ["深圳"], "source_id": original["source_id"]}]})
        manifest.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        updated = domain_snapshot(self.root, "enterprise")["job_postings"]
        self.assertEqual(len(updated), 2)
        official = next(row for row in updated if row["source_id"] == original["source_id"])
        self.assertEqual(official["source_url"], "https://example.com/jobs/official")
        self.assertEqual(official["location"], "深圳")
        self.assertEqual(domain_snapshot(self.root, "enterprise")["job_postings"], updated)

    def test_policy_document_number_and_existing_technology_archive(self):
        row = dict(title="政策", region="中国", publisher="发布机关", document_no="例〔2025〕12号",
                   source_url="https://example.com/one")
        domain_snapshot(self.root, "policy", [("economic_policies", [row], None, "2026-10-01")])
        snap = domain_snapshot(self.root, "policy", [("economic_policies", [dict(row, source_url="https://example.com/two")],
                                                      None, "2026-11-01")])
        self.assertEqual(len(snap["economic_policies"]), 1)
        self.assertEqual(snap["political_events"], [])
        tech = dict(name="工具", url="https://example.com/tool", stars=42)
        (self.root / "data/tech_radar.json").write_text(json.dumps({"items":[tech]}))
        self.assertEqual(technology_snapshot(self.root), [tech])
        self.assertEqual(technology_snapshot(self.root, [dict(tech, stars=44)])[0]["stars"], 44)

    def test_scope_move_is_atomic_and_distinct_source_ids_can_share_an_archive_url(self):
        row = dict(source_id="a",title="任免",source_url="https://example.org/archive",publisher="机构",region="中国")
        batch = lambda rows,day: domain_snapshot(self.root,"policy",[("political_events",rows,None,day)])
        batch([row,dict(row,source_id="b")],"2026-11-01")
        batch([dict(row,region="Canada")],"2026-11-02")
        batch([row],"2026-11-01")
        with closing(sqlite3.connect(self.root/"db/policy.db")) as db:
            for part,ident in (("domestic","b"),("international","a")):
                self.assertEqual(db.execute(f"SELECT source_id FROM political_events_{part}").fetchall(),[(ident,)])
            self.assertEqual(db.execute("SELECT count(*) FROM political_events").fetchone(),(2,))
        archive=json.loads((self.root/"data/policy.json").read_text(encoding="utf8"))
        self.assertEqual(archive["international"]["political_events"][0]["classification"]["countries"],["CA"])

    def test_rules_keep_investigation_separate_from_judgment_and_ignore_old_labels(self):
        rules=default_rules()
        row=dict(title="某干部接受纪律审查和监察调查",region="中国",industry="错误标签",category="错误标签")
        tags=rules.classify("political_events",row)
        self.assertEqual(tags["case_stages"],["审查调查"])
        self.assertNotIn("贪腐案件",tags["event_types"])
        self.assertEqual(tags["industry"],"司法与执法")
        acquitted=rules.classify("political_events",dict(title="Official acquitted of bribery",region="美国"))
        self.assertEqual(acquitted["case_stages"],["无罪或撤诉"])
        self.assertEqual(rules.classify("job_postings",dict(region="中国",location="Pittsburgh, PA"))["partition"],"international")
        self.assertEqual(rules.classify("economic_policies",dict(title="研究美国政策"))["partition"],"unresolved")
        policy=rules.classify("economic_policies",{"title":"关于提振消费的通知","source_topic":"财政、金融、审计"})
        self.assertIn("消费与内需",policy["orientation"])
        self.assertIn("扶持与促进",policy["policy_actions"])
        self.assertEqual(rules.classify("economic_policies",{"title":"不再禁止进口"})["policy_actions"],[])

    def test_small_business_theme_collects_subsidies_and_explicit_support(self):
        rules = default_rules()
        classify = lambda **fields: rules.classify("economic_policies", fields)
        topics = rules.policy_focus["micro_business_support"]["topics"]
        self.assertEqual(topics, ["小微企业扶持"])
        self.assertTrue(set(topics) <= set(rules.policy_topic_groups["orientation"]["消费、流通与市场"]))
        self.assertIn("小微企业扶持", classify(title="关于发放小微企业就业补贴的通知")["orientation"])
        self.assertIn("小微企业扶持", classify(title="加强信用信息共享应用促进中小微企业融资实施方案")["orientation"])
        self.assertIn("小微企业扶持", classify(
            title="税收优惠申报指南", summary="符合条件的小型微利企业可按规定享受所得税优惠")["orientation"])
        combined = classify(title="关于支持小微企业健康发展并发放就业补贴的通知")
        self.assertEqual(combined["orientation"].count("小微企业扶持"), 1)
        self.assertTrue({"orientation.小微企业补贴","orientation.小微企业综合扶持"}
                        <= {item["rule"] for item in combined["matches"]})
        self.assertNotIn("小微企业扶持", classify(title="关于统计本市小微企业登记数量的通知")["orientation"])

    def test_fed_policy_stance_requires_a_disclosed_decision(self):
        rules = default_rules()
        row = dict(title="FOMC 货币政策声明", publisher="美联储")
        self.assertEqual(rules.classify("economic_policies", row)["policy_actions"], [])
        for verb, label in (("lower", "货币宽松"), ("raise", "货币收紧"), ("maintain", "维持利率")):
            sentence = f"The Committee decided to {verb} the target range for the federal funds rate at 4.25 percent."
            excerpt = rules.fomc_decision.search(sentence)[0]
            self.assertEqual(excerpt, sentence[:-1])
            self.assertEqual(rules.classify("economic_policies", dict(row, decision_excerpt=excerpt))["policy_actions"], [label])

    def test_policy_geography_distinguishes_applicability_from_issuer(self):
        rules = default_rules()
        row = dict(region="中国", entity="国务院")
        classify = lambda **fields: rules.classify("economic_policies", dict(row, **fields))
        national = classify(title="中华人民共和国外商投资法实施条例")
        self.assertEqual(national["places"], ["CN"])
        self.assertIn("geo.national_law", [m["rule"] for m in national["matches"]])
        local = classify(title="国务院关于同意杭州市开展电子商务试点的批复")
        self.assertEqual(local["places"], ["city:杭州"])
        self.assertIn("零售与电子商务", local["orientation"])
        verified = classify(title="国务院关于在浙江省实施某项试点的批复", geo="city:杭州")
        self.assertEqual(verified["places"], ["city:杭州"])
        ambiguous = classify(title="国务院关于杭州市报告有关工作的批复", source_topic="财政、金融、审计\\税务")
        self.assertEqual(ambiguous["places"], [])
        self.assertEqual(ambiguous["jurisdiction"], "中央发文")
        self.assertEqual(ambiguous["industry"], "财税与预算")
        self.assertEqual(classify(title="事项说明", source_topic="工业、交通\\其他")["industry"], "产业待核验")
        coastal = classify(title="国务院关于浙江省海洋功能区划的批复", source_topic="国土资源、能源\\海洋")
        self.assertEqual(coastal["places"], ["CN-ZJ"])
        self.assertIn("土地与自然资源", coastal["orientation"])
        self.assertIn("orientation.catalog.土地与自然资源", [m["rule"] for m in coastal["matches"]])
        multi = classify(title="国务院关于在北京市、天津市实施试点工作的通知")
        self.assertEqual(multi["places"], ["CN-BJ", "CN-TJ"])
        self.assertEqual(classify(title="国务院关于该措施不在全国实施的通知")["places"], [])
        airport = classify(title="国务院关于机场报废的批复", source_topic="工业、交通\\航天、航空")
        self.assertIn("航空与航天", airport["orientation"])
        self.assertNotIn("航空航天与卫星", airport["orientation"])

    def test_international_meeting_category_tracks_venue_and_legal_stages_remain_distinct(self):
        rules = default_rules()
        for region, partition in (("中国", "domestic"), ("韩国", "international")):
            event = rules.classify("political_events", dict(title="2026 APEC Leaders’ Declaration", region=region))
            self.assertEqual(event["partition"], partition)
            self.assertIn("国际会议与多边协调", event["event_types"])
            self.assertIn("联合声明与协定", event["event_types"])
            self.assertEqual(event["case_stages"], [])
        investigation = rules.classify("political_events", {"title":"某干部接受纪律审查和监察调查"})
        self.assertIn("监察与立案调查", investigation["event_types"])
        self.assertNotIn("裁判与量刑", investigation["event_types"])

    def test_policy_sectors_respect_activity_and_leave_cross_sector_measures_separate(self):
        rules = default_rules()
        cases = (
            ("稳定粮食生产的通知", "", "农业"),
            ("加强粮食流通的通知", "商贸、海关、旅游\\国内贸易（含供销）", "服务业"),
            ("推进农业生产托管", "农业、林业、水利\\农业、畜牧业、渔业", "服务业"),
            ("扶持农产品加工和建筑业", "", "工业"),
            ("扶持粮食生产及农产品加工", "", "跨产业"),
            ("会议简报", "工业、交通\\其他", "归属待核验"),
        )
        for title, topic, expected in cases:
            tags = rules.classify("economic_policies", {"title": title, "source_topic": topic})
            self.assertEqual(tags["sector"], expected, title)
        fed = rules.classify("economic_policies", {"title": "FOMC 货币政策声明", "publisher": "美联储"})
        self.assertEqual(fed["sector"], "跨产业")

    def test_quarterly_revenue_uses_original_currency_and_requires_disclosure(self):
        page = ('<script>{"datePublished":"2025-10-30"}</script><p>Fiscal 2025 fourth quarter ended '
                'September 27, 2025. Annual revenue of $550 billion. Quarterly revenue of $100.7 billion.</p>')
        usa = earnings_row("https://example.org/apple", page, "Apple")
        self.assertEqual((usa["period_label"], usa["currency"], usa["revenue"]), ("2025 财年 Q4", "USD", "100700000000"))
        cn = earnings_row("https://example.org/nio", "March 10, 2026, Shanghai. Fourth quarter ended December 31, 2025. "
                          "Total revenues were RMB 25,123.4 million.", "蔚来")
        self.assertEqual((cn["currency"], cn["revenue"]), ("CNY", "25123400000"))
        newsroom = earnings_row("https://example.org/nio", "2026-12-02 NIO Inc. Reports Unaudited Third Quarter 2026 "
                                "Financial Results. Total revenues were RMB 33,954.6 million.", "蔚来")
        self.assertEqual((newsroom["published_at"], newsroom["period_end"], newsroom["revenue"]),
                         ("2026-12-02", "2026-09-30", "33954600000"))
        with self.assertRaises(ValueError):
            earnings_row("https://example.org/apple", page.replace("Quarterly revenue", "Estimate"), "Apple")

    def test_sec_financials_keep_the_filing_period_and_skip_cumulative_revenue(self):
        q2 = dict(form="10-Q", fy=2026, fp="Q2", start="2026-04-01", end="2026-06-30",
                  filed="2026-08-01", accn="0000000042-26-000002", val=200)
        annual = dict(form="10-K", fy=2025, fp="FY", start="2025-01-01", end="2025-12-31",
                      filed="2026-02-01", accn="0000000042-26-000001", val=800)
        reported_items = [q2, dict(q2, start="2026-01-01", val=400), annual,
                          dict(q2, filed="2027-08-01", fy=2027)]
        payload = {"cik":42,"facts":{"us-gaap":{
            "Revenues":{"units":{"USD":reported_items}},
            "AccountsReceivableNetCurrent":{"units":{"USD":[
                {"accn":q2["accn"],"end":q2["end"],"val":50}]}}}}}
        rows = consolidated_reports(payload,"Example",{"cik":42,"revenue_tag":"Revenues"},date(2026,12,2))
        self.assertEqual([(r["period_kind"],r["revenue"]) for r in rows], [("annual","800"),("quarter","200")])
        self.assertEqual(rows[1]["accounts_receivable"],50)
        self.assertTrue(rows[1]["source_url"].endswith("0000000042-26-000002-index.htm"))

    def test_incomplete_job_response_rejected_before_reconciliation(self):
        with patch("collectors.public_institutions.fetch", return_value=b'{"jobs":[], "meta":{"total":5}}'):
            with self.assertRaises(ValueError):
                greenhouse("board","Enterprise","education")

    def test_job_board_uses_the_official_office_location_when_work_mode_is_generic(self):
        row = {"id":23,"title":"Analyst","absolute_url":"https://example.org/jobs/23",
               "location":{"name":"Hybrid"},"offices":[{"location":"Austin, TX, United States"}]}
        payload = {"jobs":[row,dict(row,id=24,offices=[{"location":"Sydney, Australia"}])],"meta":{"total":2}}
        with patch("collectors.public_institutions.fetch", return_value=json.dumps(payload).encode()):
            records, ids = greenhouse("board","Enterprise")
        self.assertEqual(ids,{"23","24"})
        self.assertEqual([(r["source_id"],r["region"],r["location"]) for r in records],
                         [(23,"美国","Austin, TX, United States")])

    def test_ashby_uses_supported_locations_and_keeps_unlisted_jobs_out(self):
        job = {"id":"role-1","title":"Researcher","jobUrl":"https://jobs.ashbyhq.com/example/role-1",
               "isListed":True,"location":"Paris","address":{"postalAddress":{"addressCountry":"France"}},
               "secondaryLocations":[{"location":"San Francisco","address":{"postalAddress":{"addressCountry":"United States"}}}],
               "publishedAt":"2026-12-01T12:00:00Z","descriptionPlain":"Responsibilities\nEvaluate models"}
        rows, listed = ashby_jobs({"jobs":[job,dict(job,id="role-2",isListed=False)]}, "Example")
        self.assertEqual(listed,{"role-1"})
        self.assertEqual([(r["location"],r["region"],r["published_at"],r["summary"]) for r in rows],
                         [("San Francisco, United States","美国","2026-12-01","Evaluate models")])

    def test_china_job_sampling_preserves_prior_identity_and_requires_a_mainland_location(self):
        def read(_):
            return [dict(source_id="1",source_url="https://example.org/jobs/1",title="岗位",places=["北京", "新加坡"]),
                    dict(source_id="2",source_url="https://example.org/jobs/2",title="岗位",places=["新加坡"])]
        prior = {"1": {"source_id":"old-1", "source_url":"https://example.org/job/old-1"}}
        rows = sample_china_jobs("公司", read, ["物流","运营"], prior)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["location"],"北京")
        self.assertEqual(rows[0]["source_id"],"old-1")
        self.assertEqual(rows[0]["source_url"],prior["1"]["source_url"])

    def test_historical_roles_merge_across_sheets_and_stay_local_with_survey_denominators(self):
        sheet_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        for name in FILES[:3]:
            with ZipFile(self.root / name, "w") as z:
                z.writestr("xl/workbook.xml", f'<workbook xmlns="{sheet_ns}" xmlns:r="{rel_ns}"><sheets><sheet name="秋招" r:id="s"/></sheets></workbook>')
                z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="s" Target="worksheets/sheet1.xml"/></Relationships>')
                z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{sheet_ns}" xmlns:r="{rel_ns}"><sheetData>'
                           '<row r="2"><c r="A2" t="inlineStr"><is><t>甲公司</t></is></c><c r="F2" t="inlineStr"><is><t>测试岗</t></is></c></row>'
                           '<row r="3"><c r="F3" t="inlineStr"><is><t>运营岗</t></is></c></row></sheetData>'
                           '<mergeCells><mergeCell ref="A2:A3"/></mergeCells><hyperlinks><hyperlink ref="K2" r:id="job"/></hyperlinks></worksheet>')
                z.writestr("xl/worksheets/_rels/sheet1.xml.rels", '<Relationships><Relationship Id="job" Target="https://example.com/#/job/123"/></Relationships>')
        def para(text):
            return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
        def word_row(values):
            return "<w:tr>" + "".join("<w:tc>" + para(v) + "</w:tc>" for v in values) + "</w:tr>"
        with ZipFile(self.root / FILES[3], "w") as z:
            z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' +
                       "".join(map(para, ["个人就业探索情况", "甲公司：实习岗（过）", "关于就业岗位调研", "每20条中数量"])) +
                       "<w:tbl>" + word_row(["企业","2024.12 开发岗位","2024.12 AI岗位","2025.3 开发岗位","2025.3 AI岗位"]) +
                       word_row(["甲公司","10","10","6","14"]) + "</w:tbl>" + para("岗位需求分析") + "</w:body></w:document>")
        for _ in range(2):
            import_employment(self.root)
        local = domain_snapshot(self.root, "enterprise", include_history=True)
        self.assertEqual(len(local["job_postings"]), 3)
        job = next(r for r in local["job_postings"] if r["title"] == "测试岗")
        self.assertEqual((job["entity"], job["source_url"], len(job["source_refs"].splitlines())),
                         ("甲公司", "https://example.com/#/job/123", 3))
        self.assertEqual([r["sample_size"] for r in local["employment_surveys"]], [20,20])
        public = domain_snapshot(self.root, "enterprise", imported={})
        self.assertEqual(public, {"job_postings": [], "research_directions": [], "financial_reports": [], "public_discussions": []})
        self.assertNotIn("甲公司", (self.root / "data/enterprise.json").read_text(encoding="utf-8"))
