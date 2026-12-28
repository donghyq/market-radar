"""Cross-check existing EDGAR filings against a pinned public XBRL extract.

The archive reports month-end dates, so it cannot provide an exact date for a
new filing. Only confirm an already archived accession, never import a number
or move the live SEC collection cursor.
"""
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import io
import json
import re

from collectors.institution_http import client
from domain_libraries import archive_rows


REVISION = "1c86cdf0a31277986441d068dc4abdb9a001244e"
DIGEST = "19bf953e421cb661f7e21ea6cfcdc0cf6b92c936ede72a876c00ea4d87924797"
URL = ("https://huggingface.co/datasets/CyberMax-tools/figurewell-sec-xbrl-financials/"
       f"resolve/{REVISION}/data/key_metrics.csv")
CUTOFF = date(2026, 9, 30)


def snapshot(root, fetch=client.fetch):
    path = root / ".market-radar" / "filings" / (DIGEST + ".csv")
    raw = path.read_bytes() if path.is_file() else fetch(URL, follow_redirects=True)
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("财报快照校验失败")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))


def verify(row, company, prior):
    """Require the identity of the filing as well as the amount, type and filing day."""
    try:
        cik = int(row["cik"])
        accession = row["adsh"]
        annual = row["form"] == "10-K"
        kind = "annual" if annual else "quarter"
        if (not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
                or row["form"] not in ("10-Q", "10-K")
                or row["fiscal_period"] not in (("FY",) if annual else ("Q1", "Q2", "Q3"))
                or row["currency"] != "USD" or row["amended_later"] != "False"):
            return "invalid"
        url = (f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
               f"{accession}-index.htm")
        end, filed = date.fromisoformat(row["period_end"]), date.fromisoformat(row["filed_date"])
        amount = Decimal(row["revenue"])
        if (row["filing_url"] != url or not end <= filed <= CUTOFF or not amount.is_finite()
                or amount < 0 or amount != amount.to_integral_value()):
            return "invalid"
        archived = prior.get((url, kind))
        if not archived:
            return "missing"
        period = date.fromisoformat(archived["period_end"])
        if (archived["source_id"] != f"sec-{cik}-{kind}-{period}" or archived["entity"] != company
                or archived["currency"] != "USD" or archived["publisher"] != "SEC EDGAR"
                or archived["published_at"] != filed.isoformat() or abs((end - period).days) > 7):
            return "identity_mismatch"
        if Decimal(archived["revenue"]) != amount:
            return "conflict"
        return "exact" if period == end else "same_filing"
    except (ValueError, TypeError, KeyError, InvalidOperation):
        return "invalid"


def reconcile(profiles, archive, records):
    companies = {int(p["sec"]["cik"]): name for name, p in profiles.items() if p.get("sec")}
    prior, disclosures = {}, {}
    for item in archive_rows(archive, "financial_reports"):
        if item.get("source_id", "").startswith("issuer-"):
            disclosures[item["source_id"]] = item
        if item.get("publisher") == "SEC EDGAR":
            key = item["source_url"], item["period_kind"]
            prior[key] = item if key not in prior else None
    latest = defaultdict(list)
    for row in records:
        if row["cik"].isdigit() and int(row["cik"]) in companies and row["form"] in ("10-Q", "10-K"):
            latest[int(row["cik"])].append(row)
    results = []
    for cik, company in sorted(companies.items()):
        rows = latest[cik]
        entry = dict(cik=cik, company=company, status="absent")
        if rows:
            row = max(rows, key=lambda r: r["filed_date"])
            status = verify(row, company, prior)
            if sum(r["filed_date"] == row["filed_date"] for r in rows) != 1:
                status = "ambiguous"
            # Independent first-party report for a quarter missing from the EDGAR archive.
            if status == "missing" and row["form"] == "10-Q":
                official = disclosures.get(f"issuer-{cik}-quarter-{row['period_end']}")
                if (official and official["entity"] == company and official["period_kind"] == "quarter"
                        and official["period_end"] == row["period_end"] and official["currency"] == "USD"
                        and row["period_end"] <= official["published_at"] <= row["filed_date"]
                        and official["publisher"] == company + " 官方业绩公告"
                        and official["source_url"].startswith("https://")
                        and Decimal(official["revenue"]) == Decimal(row["revenue"])):
                    status = "issuer_match"
                    entry.update(issuer_url=official["source_url"], issuer_usd=official["revenue"],
                                 snapshot_usd=row["revenue"], source_url=row["filing_url"])
            entry.update(status=status, filed=row["filed_date"], form=row["form"],
                         accession=row["adsh"], snapshot_period=row["period_end"])
            archived = prior.get((row["filing_url"], "quarter" if row["form"] == "10-Q" else "annual"))
            if archived and status in ("conflict", "same_filing", "exact"):
                entry.update(archived_period=archived["period_end"], source_url=row["filing_url"],
                             archived_usd=archived["revenue"], snapshot_usd=row["revenue"])
        results.append(entry)
    counts = Counter(item["status"] for item in results)
    return dict(source=URL, sha256=DIGEST, through=CUTOFF.isoformat(), companies=len(companies),
                confirmed=counts["exact"] + counts["same_filing"] + counts["issuer_match"],
                outcomes=dict(counts), sources=results)


def check(root, profiles, *, fetch=client.fetch):
    archive = json.loads((root / "data/enterprise.json").read_text(encoding="utf-8"))
    return reconcile(profiles, archive, snapshot(root, fetch))
