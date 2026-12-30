"""Collect consolidated revenues from companies' SEC EDGAR filings."""
from collections import Counter
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from zipfile import BadZipFile, ZipFile
from datetime import date, timedelta

from collectors.public_institutions import fetch
from collection_audit import decode_response, error_code
from collectors.institution_http import AccessPaused
from signal_time import market_today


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
    return consolidated_reports(payload, company, config, market_today())


def archive_reports(archive, company, config):
    """Read just one official Company Facts entry without extracting paths to disk."""
    try:
        info = archive.getinfo(f"CIK{int(config['cik']):010d}.json")
    except KeyError as exc:
        raise FileNotFoundError("缺少该公司的 SEC 条目") from exc
    limit = 64 * 1024 * 1024
    if info.file_size > limit:
        raise ValueError("SEC 文件超出读取上限")
    with archive.open(info) as file:
        payload = json.loads(decode_response(file.read(limit + 1), limit=limit))
    return consolidated_reports(payload, company, config, market_today())


def collect_reports(root, profiles, *, allow_api=False):
    """Read local filings by default. API access requires an explicit opt-in and contact."""
    configured = os.getenv("MARKET_RADAR_SEC_ARCHIVE", "").strip()
    path = Path(configured) if configured else root / ".market-radar/sec/companyfacts.zip"
    contact = os.getenv("MARKET_RADAR_SEC_CONTACT", "").strip()
    archive = None
    pause = None
    mode = "archive" if configured or path.is_file() else "api"
    if mode == "api" and not allow_api:
        return [], [], dict(mode="disabled", attempted=0, read=0, empty=0, failed=0, skipped=0,
                            first_error=None, paused_reason=None, latest_filing="")
    if mode == "archive":
        try:
            archive = ZipFile(path)
        except (OSError, BadZipFile):
            pause = "archive_unavailable"
    elif not contact:
        pause = "missing_contact"
    elif not contact.isascii() or not contact.isprintable() or "@" not in contact:
        pause = "invalid_contact"
    entries, batches = [], []
    attempted = 0
    first_error = None
    try:
        for company, profile in profiles.items():
            config = profile.get("sec")
            if not config:
                continue
            entry = dict(source=company + " SEC 财报", table="financial_reports")
            entries.append(entry)
            if pause:
                entry.update(status="skipped", reason=pause)
                continue
            try:
                attempted += 1
                rows = (archive_reports(archive, company, config) if archive is not None
                        else financial_reports(company, config))
                entry.update(status="read" if rows else "empty", rows=len(rows))
                if rows:
                    entry["latest_filing"] = max(row["published_at"] for row in rows)
                    batches.append(rows)
            except AccessPaused as exc:
                attempted -= 1
                pause = "budget" if "上限" in str(exc) else "cooldown"
                entry.update(status="skipped", reason=pause)
            except (OSError, ValueError, KeyError, TypeError, BadZipFile, RuntimeError) as exc:
                reason = "archive_entry_missing" if archive and isinstance(exc, FileNotFoundError) else error_code(exc)
                entry.update(status="failed", reason=reason)
                first_error = first_error or reason
                if archive is None and isinstance(exc, OSError):
                    if not isinstance(exc, HTTPError) or exc.code in (401, 403, 429) or exc.code >= 500:
                        pause = reason
    finally:
        if archive is not None:
            archive.close()
    counts = Counter(item["status"] for item in entries)
    summary = {key: counts[key] for key in ("read", "empty", "failed", "skipped")}
    summary.update(mode=mode, attempted=attempted, first_error=first_error, paused_reason=pause,
                   latest_filing=max((item.get("latest_filing", "") for item in entries), default=""))
    return batches, entries, summary
