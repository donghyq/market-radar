"""Collect consolidated revenues from companies' SEC EDGAR filings."""
import json
from datetime import date, timedelta

from collectors.public_institutions import fetch
from collection_audit import decode_response


def consolidated_reports(payload, company, config, as_of):
    cik = int(config["cik"])
    if int(payload["cik"]) != cik:
        raise ValueError(f"SEC CIK 与公司配置不一致：{company}")
    gaap = payload["facts"]["us-gaap"]
    tag = config["revenue_tag"]
    revenue = gaap[tag]["units"]["USD"]
    receivables = {(r["accn"], r["end"]): r["val"] for r in
                   gaap.get("AccountsReceivableNetCurrent", {}).get("units", {}).get("USD", [])}
    relevant = {}
    for item in revenue:
        if item.get("form") not in ("10-K", "10-Q") or not item.get("start"):
            continue
        end, start, filed = (date.fromisoformat(item[field]) for field in ("end", "start", "filed"))
        if end.year < 2025 or filed > as_of or not 0 <= (filed - end).days <= 120:
            continue
        span = (end - start).days + 1
        fiscal_period = item.get("fp")
        if item["form"] == "10-K" and fiscal_period == "FY" and 350 <= span <= 380:
            kind = "annual"
        elif item["form"] == "10-Q" and fiscal_period in ("Q1", "Q2", "Q3") and 75 <= span <= 105:
            kind = "quarter"
        else:
            continue
        # A later filing may repeat a comparative figure under that later filing's fiscal label.
        key = (kind, item["end"])
        prior = relevant.get(key)
        if prior is None or item["filed"] < prior["filed"]:
            relevant[key] = item

    derived = {}
    for (kind, end), annual in relevant.items():
        if kind != "annual" or ("quarter", end) in relevant:
            continue
        preceding = [row for (report_kind, _), row in relevant.items()
                     if report_kind == "quarter" and row["fy"] == annual["fy"]
                     and annual["start"] <= row["start"] < row["end"] < end]
        preceding.sort(key=lambda row: row["start"])
        if [row["fp"] for row in preceding] != ["Q1", "Q2", "Q3"] or preceding[0]["start"] != annual["start"]:
            continue
        next_day = lambda row: date.fromisoformat(row["end"]) + timedelta(days=1)
        if any(next_day(a).isoformat() != b["start"] for a, b in zip(preceding, preceding[1:])):
            continue
        start = next_day(preceding[-1])
        if not 75 <= (date.fromisoformat(end) - start).days + 1 <= 105:
            continue
        amount = annual["val"] - sum(row["val"] for row in preceding)
        if amount < 0:
            continue
        derived[("quarter", end)] = dict(annual, fp="Q4", start=start.isoformat(), val=amount,
            basis=f"同一 SEC 合并报表营收标签 {tag}，全年 {annual['val']} 美元减前三季度 "
                  + "、".join(str(row["val"]) for row in preceding) + " 美元。")
    rows = []
    relevant.update(derived)
    for (kind, end), item in sorted(relevant.items()):
        fy = item["fy"]
        label = f"{fy} 财年" if kind == "annual" else f"{fy} 财年 {item['fp']}"
        accession = item["accn"]
        index_url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"
        rows.append(dict(entity=company, region="美国", publisher="SEC EDGAR",
                         source_url=index_url, source_id=f"sec-{cik}-{kind}-{end}",
                         title=f"{company} · {label}业绩", status="企业已披露",
                         published_at=item["filed"], period_label=label, period_kind=kind, period_end=end,
                         currency="USD", revenue=str(item["val"]),
                         accounts_receivable=receivables.get((accession, end), ""),
                         revenue_evidence=item.get("basis") or f"{item['form']} 合并报表（{tag}，{item['start']} 至 {end}）"))
    return rows


def financial_reports(company, config):
    cik = int(config["cik"])
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    payload = json.loads(decode_response(fetch(url), limit=64 * 1024 * 1024))
    return consolidated_reports(payload, company, config, date.today())
