"""Collect public Chinese and US sources into their respective domain stores."""
import argparse
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from collection_audit import write_collection_coverage, write_json, error_code
from collectors.institution_http import AccessPaused
from collectors import public_institutions as sources
from collectors import china_hiring, filing_archive, issuer_financials
from collectors import enterprise_news as news
from collectors import institution_history as history
from collectors import policy_notices
from collectors import political_events as events
from collectors import sec_financials as sec
from collectors.local_subsidies import local_subsidy_rows
from domain_libraries import TABLES, domain_snapshot
from enterprise_profiles import enterprise_profiles
from signal_time import market_today


ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "policy": (("economic_policies", sources.ndrc, None), ("economic_policies", sources.fed, None),
               ("economic_policies", sources.beijing_policies, None),
               ("economic_policies", sources.us_energy, None),
               ("political_events", sources.beijing, None), ("political_events", sources.us_orders, None),
               ("political_events", events.personnel, None), ("political_events", events.discipline, None),
               ("political_events", events.nominations, None), ("political_events", events.integrity_cases, None),
               ("political_events", events.apec_leaders, None)),
    "enterprise": (("research_directions", sources.tencent_releases, None),
                   ("research_directions", news.qwen_announcements, None), ("research_directions", news.product_announcements, None),
                   ("research_directions", news.deepseek_announcements, None),
                   ("financial_reports", news.nio_earnings, None), ("research_directions", sources.brave_news, None)),
}


def supplement_reports(root, profiles, batches, report, stamp, *, missing=None):
    rows, entries, summary = issuer_financials.collect_reports(root, profiles, missing=missing)
    accepted = issuer_financials.reconcile(root, rows, entries, summary)
    if accepted:
        batches.append(("financial_reports", accepted, None, stamp))
    report["sources"].extend(entries)
    report["issuer_web"] = summary
    print(f"[企业公告财报] {summary}", flush=True)
    return bool(summary["failed"] or summary["skipped"] or summary["empty"])


def collect_issuer_web(root=ROOT):
    """Read only the configured investor relations pages, without calling EDGAR."""
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    batches, report = [], {"sources": []}
    failed = supplement_reports(root, enterprise_profiles(root), batches, report, stamp)
    if batches:
        domain_snapshot(root, "enterprise", batches)
    write_collection_coverage(root, "issuer-web", report)
    return int(failed or not report["issuer_web"]["read"])


def collect_issuer_sample(company, root=ROOT):
    """Check one first-party HTML release without publishing a daily batch."""
    profile = enterprise_profiles(root).get(company, {})
    cik = profile.get("sec", {}).get("cik")
    config = json.loads((root / "rules/enterprise/quarterly_sources.json").read_text(encoding="utf-8"))
    sources = [s for s in config["issuer_web"] if cik and s["cik"] == int(cik)
               and s.get("format", "html") == "html"]
    if len(sources) != 1:
        raise ValueError("小规模采集需要唯一的企业官网 HTML 来源")
    entry, row = issuer_financials.read_issuer(company, sources[0], market_today(), issuer_financials.read_page)
    summary = {}
    issuer_financials.reconcile(root, [row] if row else [], [entry], summary)
    write_json(root / ".market-radar/issuer-sample.json", dict(source=entry, filing=row, comparison=summary))
    print(f"{company} · 官网请求 {entry['requests']} 次 · 读取 {int(row is not None)} 份 · "
          f"{entry.get('outcome') or entry.get('reason') or entry['status']}")
    if row:
        print(f"\n[季度业绩公告]({row['source_url']}) · 截至 {row['period_end']} · 仅核对，未发布")
    return int(row is None)


def collect(domain, root=ROOT):
    batches, coverage = [], []
    failures = []
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    sources_to_read = [(table, read, board, board or read.__name__) for table, read, board in SOURCES[domain]]
    if domain == "policy":
        sources_to_read.extend(("economic_policies", read, None, label) for label, read in policy_notices.sources(root))
    if domain == "enterprise":
        profiles = enterprise_profiles(root)
        sources_to_read.extend(("job_postings", read, None, label) for label, read in china_hiring.sources(root))
        sources_to_read.extend(
            ("job_postings", partial(sources.greenhouse, profile["greenhouse"], company), company + " 招聘", company + " 招聘")
            for company, profile in profiles.items() if profile.get("greenhouse"))
        sources_to_read.extend(
            ("job_postings", partial(sources.ashby, profile["ashby"], company), company + " 招聘", company + " 招聘")
            for company, profile in profiles.items() if profile.get("ashby"))
        sources_to_read.extend(
            ("job_postings", partial(sources.lever, profile["lever"], company), company + " 招聘", company + " 招聘")
            for company, profile in profiles.items() if profile.get("lever"))
        sources_to_read.append(("job_postings", china_hiring.deepseek, "深度求索 招聘", "深度求索 招聘"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        # Routine collection uses company sites. Keep local Company Facts imports offline.
        financials = pool.submit(sec.collect_reports, root, profiles, allow_api=False) if domain == "enterprise" else None
        work = [(table, pool.submit(read), board, label) for table, read, board, label in sources_to_read]
        for table, task, board, label in work:
            try:
                result = task.result()
                rows, complete = (result[0], (board, result[1])) if board else (result, None)
                if not rows and not board and table != "public_discussions":
                    failures.append(label)
                    coverage.append(dict(source=label, table=table, status="empty", rows=0))
                    print(f"[{domain}] {label} 本轮未返回匹配记录", flush=True)
                    continue
                batches.append((table, rows, complete, stamp))
                observed = dict(source=label, table=table, status="read", rows=len(rows))
                if complete:
                    observed["listed_jobs"] = len(complete[1])
                coverage.append(observed)
            except Exception as exc:
                failures.append(label)
                if isinstance(exc, AccessPaused):
                    reason = "budget" if "上限" in str(exc) else "cooldown"
                    coverage.append(dict(source=label, table=table, status="skipped", reason=reason))
                else:
                    coverage.append(dict(source=label, table=table, status="failed", reason=error_code(exc)))
                print(f"[{domain}] {label} 未完成：{exc}", flush=True)
    report = {"sources": coverage}
    if domain == "enterprise":
        reports, entries, summary = financials.result()
        batches.extend(("financial_reports", rows, None, stamp) for rows in reports)
        coverage.extend(entries)
        report["sec"] = summary
        if summary["failed"] or summary["skipped"] or summary["empty"]:
            failures.append("SEC")
        print(f"[SEC] {summary}", flush=True)
        if summary["mode"] != "archive":
            covered = {rows[0]["entity"] for rows in reports if rows}
            missing = {name for name, profile in profiles.items() if profile.get("sec")} - covered
            if missing and supplement_reports(root, profiles, batches, report, stamp, missing=missing):
                failures.append("官网财报")
    snapshot = domain_snapshot(root, domain, batches)
    write_collection_coverage(root, domain, report)
    print(f"[{domain}] " + "，".join(f"{k}={len(v)}" for k, v in snapshot.items()), flush=True)
    return int(bool(failures))


def backfill(domain, root=ROOT):
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    failures, batches = [], []
    if domain == "policy":
        # This government catalogue series currently publishes 1978–2023 in this layout.
        work = [(str(y), lambda y=y: {"economic_policies":history.government_catalog(y)}) for y in range(history.START,2024)]
        work.append(("美联储", lambda: {"economic_policies":history.fed_history()}))
        work.append(("国务院消费政策",lambda: {"economic_policies":history.consumption_policy()}))
        work.extend((("国内高新技术与消费市场公文", lambda: {"economic_policies": history.domestic_focus_policies()}),
                     ("国外高新技术与消费市场公文", lambda: {"economic_policies": history.foreign_focus_policies()})))
        work += [("中央党史和文献研究院大事记",lambda: {"political_events":history.historical_events()}),
                 ("美联储理事名录",lambda: {"political_events":history.fed_appointments()})]
    else:
        work = [("企业档案",history.corporate_history),("招商局",lambda: {"research_directions":history.merchants_history()}),
                ("中国银行年报",lambda: {"financial_reports":history.bank_filings()})]
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = [(name,pool.submit(read)) for name,read in work]
        for name,task in tasks:
            try:
                for table, records in task.result().items():
                    batches.append((table,records,None,stamp))
            except Exception as exc:
                print(f"[{domain}] 历史档案 {name}: {exc}",flush=True)
                failures.append(name)
    result = domain_snapshot(root,domain,batches)
    print(f"[{domain}] 历史回补完成 " + "，".join(f"{k}={len(v)}" for k,v in result.items()),flush=True)
    return int(bool(failures))


def import_local_subsidies(root=ROOT):
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    rows = local_subsidy_rows(root)
    domain_snapshot(root, "policy", [("economic_policies", rows, None, stamp)])
    print(f"[policy] 已更新 {len(rows)} 条地方小微企业补贴来源，覆盖 {len({row['geo'] for row in rows})} 个城市。")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("domain", choices=TABLES)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history",action="store_true")
    mode.add_argument("--local-subsidies", action="store_true")
    mode.add_argument("--issuer-web", action="store_true", help="仅采集配置的官网或公司署名业绩公告")
    mode.add_argument("--issuer-sample", metavar="COMPANY", help="只核对一家企业的一份官网季报，不写入正式归档")
    mode.add_argument("--check-filings", action="store_true", help="按申报编号核对公开财报历史快照，只生成报告")
    args = parser.parse_args()
    if args.issuer_sample is not None:
        if args.domain != "enterprise":
            parser.error("--issuer-sample 仅适用于 enterprise")
        raise SystemExit(collect_issuer_sample(args.issuer_sample))
    if args.check_filings:
        if args.domain != "enterprise":
            parser.error("--check-filings 仅适用于 enterprise")
        audit = filing_archive.check(ROOT, enterprise_profiles(ROOT))
        write_collection_coverage(ROOT, "filing-archive", audit)
        print(f"[财报历史核验] {audit['through']}  共 {audit['companies']} 家，{audit['outcomes']}")
        raise SystemExit(int(not audit["confirmed"]))
    if args.issuer_web:
        if args.domain != "enterprise":
            parser.error("--issuer-web 仅适用于 enterprise")
        raise SystemExit(collect_issuer_web())
    if args.local_subsidies:
        if args.domain != "policy":
            parser.error("--local-subsidies 仅适用于 policy")
        raise SystemExit(import_local_subsidies())
    raise SystemExit((backfill if args.history else collect)(args.domain))
