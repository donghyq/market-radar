"""Collect public Chinese and US sources into their respective domain stores."""
import argparse
import os
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from collection_audit import write_collection_coverage, error_code
from collectors.institution_http import AccessPaused
from collectors import public_institutions as sources
from collectors import china_hiring
from collectors import enterprise_news as news
from collectors import institution_history as history
from collectors import policy_notices
from collectors import political_events as events
from collectors import sec_financials as sec
from collectors.local_subsidies import local_subsidy_rows
from domain_libraries import TABLES, domain_snapshot
from enterprise_profiles import enterprise_profiles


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
        sources_to_read.extend(
            ("financial_reports", partial(sec.financial_reports, company, profile["sec"]), None, company + " SEC 财报")
            for company, profile in profiles.items() if profile.get("sec"))
    with ThreadPoolExecutor(max_workers=4) as pool:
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
    snapshot = domain_snapshot(root, domain, batches)
    report = {"sources": coverage}
    if domain == "enterprise":
        report["sec_contact_configured"] = bool(os.getenv("MARKET_RADAR_SEC_CONTACT", "").strip())
        sec_rows = [entry for entry in coverage if entry["source"].endswith(" SEC 财报")]
        report["sec"] = {status: sum(entry["status"] == status for entry in sec_rows)
                         for status in ("read", "empty", "failed", "skipped")}
        report["sec"]["first_error"] = next((e["reason"] for e in sec_rows if e["status"] == "failed"), None)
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
    args = parser.parse_args()
    if args.local_subsidies:
        if args.domain != "policy":
            parser.error("--local-subsidies 仅适用于 policy")
        raise SystemExit(import_local_subsidies())
    raise SystemExit((backfill if args.history else collect)(args.domain))
