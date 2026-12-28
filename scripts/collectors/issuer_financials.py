"""Read quarterly revenue from an issuer's public HTML or PDF consolidated income statement."""

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from html import unescape
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from collection_audit import decode_response, error_code
from collectors import issuer_pdf
from collectors.institution_http import AccessPaused
from collectors.public_institutions import fetch, plain
from domain_libraries import archive_rows
from signal_time import market_today


DEFAULT_INDEX = "/rss/PressRelease.aspx?LanguageId=1"
QUARTER = re.compile(r"\b(?:quarter|q[1-4])\b", re.I)
RESULT = re.compile(r"\b(?:results|earnings|reports [\w ]{0,60}net sales)\b", re.I)
NOTICE = re.compile(r"\b(?:to announce|to report|to release|date of|sets the date|conference call|webcast|preliminary|estimates?)\b", re.I)
STATEMENT = re.compile(r"\bconsolidated (?:condensed )?(?:statements? of (?:income|operations|earnings)|income statements?)\b", re.I)
QUARTER_HEADER = re.compile(r"\b(?:three months ended|quarter ended|[1-4](?:st|nd|rd|th) qtr\.)", re.I)
LONG_PERIOD = re.compile(r"\b(?:(?:six|nine|twelve) months|year) ended\b", re.I)
REVENUE_LABEL = re.compile(r"(?:total )?(?:(?:net|operating) )?(?:revenues?|sales):?", re.I)
NUMBER = re.compile(r"\$?\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)")
MONTH_DAY = re.compile(r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
                       r"Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
                       r"(\d{1,2}),?(20\d{2})?$", re.I)
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def valid_url(url, host):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.netloc == host and not parsed.query
            and not parsed.fragment and parsed.path.startswith("/") and ".." not in parsed.path
            and not parsed.path.lower().endswith((".pdf", ".zip", ".xls", ".xlsx")))


def release_links(raw, source):
    """Use a public RSS, sitemap or issuer homepage only to discover first-party HTML."""
    host = source["host"]
    index = source.get("index", DEFAULT_INDEX)
    if source.get("format") in ("html", "wire") or index.endswith(".aspx"):
        links = re.findall(r"""<a\b[^>]*?\bhref=["']([^"']+)""", raw, re.I)
    else:
        if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
            raise ValueError("Invalid issuer index")
        root = ET.fromstring(raw)
        links = [(n.text or "").strip() for n in root.findall(".//{*}loc")]
        links.extend((n.text or "").strip() for n in root.findall(".//item/link"))
    if source.get("initial"):
        links.append(source["initial"])
    seen = set()
    for link in links:
        url = urljoin("https://" + host + index, unescape(link))
        if url.startswith("http://" + host + "/"):
            url = "https:" + url[5:]
        slug = re.sub(r"[-_/]+", " ", urlsplit(url).path)
        if (url in seen or not valid_url(url, host) or not QUARTER.search(slug)
                or not RESULT.search(slug) or NOTICE.search(slug)):
            continue
        seen.add(url)
        yield url


def publication_date(page):
    patterns = (
        r"""<(?:span|div)\b[^>]*(?:spanDate|news-date-text|module_date-text|module-details_date)[^>]*>\s*([^<]{4,40})""",
        r""""datePublished"\s*:\s*"(20\d\d-\d\d-\d\d)""",
        r"""<time\b[^>]*datetime=["'](20\d\d-\d\d-\d\d)""",
    )
    for pattern in patterns:
        if hit := re.search(pattern, page, re.I):
            for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%m/%d/%Y"):
                try:
                    return datetime.strptime(hit[1].strip().replace(".", ""), fmt).date()
                except ValueError:
                    pass
    # Some investor newsrooms put the posting date in the page title.
    match = re.search(r"<title\b[^>]*>[^<]* - ([A-Za-z]{3} \d{1,2}, 20\d{2})\s*</title>", page, re.I)
    if match:
        try:
            return datetime.strptime(match[1], "%b %d, %Y").date()
        except ValueError:
            pass
    return None


def grids(page):
    # Issuer tables use separate cells for spacing, dollar signs, amounts and percentages.
    previous = 0
    for table in re.finditer(r"<table\b[^>]*>(.*?)</table>", page, re.I | re.S):
        raw = table[1]
        # Do not carry a caption across another table.
        heading = plain(page[max(previous, table.start() - 2048):table.start()])[-320:]
        previous = table.end()
        rows = []
        for line in re.findall(r"<tr\b[^>]*>(.*?)</tr>", raw, re.I | re.S):
            cells = [plain(text) for text in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", line, re.I | re.S)]
            if any(cells):
                rows.append([c for c in cells if c])
        if rows and QUARTER_HEADER.search(" ".join(rows[0])) and STATEMENT.search(heading):
            if not re.search(r"\b(?:balance sheets?|cash flows?|non.gaap|segment|reconciliation)\b", heading, re.I):
                rows.insert(0, [heading])
        yield rows


def quarter_columns(headers):
    """Read the statement dates in column order. Require quarterly data before YTD."""
    periods = years = None
    for cells in headers:
        if any(QUARTER_HEADER.search(cell) for cell in cells):
            headings = " ".join(cells)
            if LONG_PERIOD.search(headings[:QUARTER_HEADER.search(headings).start()]):
                return []
            periods, years = [], None
        if periods is None:
            continue
        dates = [hit.groups() for cell in cells if (hit := MONTH_DAY.search(re.sub(r"\s+", "", cell)))]
        if dates and not periods:
            periods = dates
        labels = [int(cell) for cell in cells if re.fullmatch(r"20\d\d", cell)]
        if labels and not years:
            years = labels
    if not periods:
        return []
    if all(year for _, _, year in periods):
        years = [int(year) for _, _, year in periods]
    if not years:
        return []
    if len(periods) < len(years) and len(set(periods)) == 1:
        periods = periods[:1] * len(years)
    if len(periods) != len(years):
        return []
    return [date(year, MONTHS.index(month[:3].lower()) + 1, int(day))
            for year, (month, day, _) in zip(years, periods)]


def component_amounts(rows, column, scale, total):
    """Explain a total only when labelled line items add up exactly in the same column."""
    parts = {}
    for row in rows:
        if not re.fullmatch(r"[\w &/-]{2,64} revenues?", row[0], re.I):
            continue
        values = [v for v in row[1:] if v != "$" and "%" not in v]
        if len(values) <= column or not (amount := NUMBER.fullmatch(values[column])):
            return {}
        value = Decimal(amount[1].replace(",", "")) * scale
        if row[0] in parts or value != value.to_integral_value():
            return {}
        parts[row[0]] = str(int(value))
    return parts if len(parts) >= 2 and sum(map(int, parts.values())) == total else {}


def statement(rows, issued, *, breakdown=None):
    first = " ".join(" ".join(r) for r in rows[:8])
    # Share counts often have a different scale from monetary fields.
    amounts = re.sub(r"\b(?:shares|share amounts,? which are reflected) in (?:thousands|millions|billions)\b",
                     "", first.lower())
    units = set(re.findall(r"(?:\bin\s+|\(\s*)(thousands|millions|billions)\b", amounts))
    if (not STATEMENT.search(first) or len(units) != 1 or re.search(r"\bpreliminary\b", first, re.I)
            or re.search(r"\b(?:outlook|forecast|non-gaap|guidance|reconciliation|segment information)\b", first, re.I)
            or re.search(r"\b(?:EUR|GBP|CAD|HKD|CNY|RMB|JPY|euros|yen|yuan)\b|[€£¥]", first, re.I)):
        return None
    unit = units.pop()
    for i, row in enumerate(rows[:24]):
        if not REVENUE_LABEL.fullmatch(row[0]) or len(row) < 2:
            continue
        ends = quarter_columns(rows[:i])
        if not ends:
            continue
        # The first pair may put last year first. Later columns can be cumulative.
        column = 1 if len(ends) > 1 and ends[1] > ends[0] else 0
        end = ends[column]
        if not 0 <= (issued - end).days <= 120:
            continue
        values = [v for v in row[1:] if v != "$" and "%" not in v]
        if sum(bool(NUMBER.fullmatch(v)) for v in values) < len(ends) or not (amount := NUMBER.fullmatch(values[column])):
            continue
        scale = {"thousands": 1000, "millions": 1000000, "billions": 1000000000}[unit]
        value = Decimal(amount[1].replace(",", "")) * scale
        if value <= 0 or value != value.to_integral_value():
            continue
        if breakdown is not None and row[0].lower().startswith("total "):
            breakdown.update(component_amounts(rows[:i], column, scale, value))
        return end, str(int(value)), f"{row[0]} {amount[1]} {unit} USD"
    return None


def parse_release(page, url, source, company, as_of, *, breakdown=None):
    if not valid_url(url, source["host"]):
        return None
    tag = re.search(r"<title\b[^>]*>(.*?)</title>", page, re.I | re.S)
    title = plain(tag[1]) if tag else ""
    if (not re.search(r"\b" + re.escape(source["brand"]) + r"\b", title, re.I)
            or not QUARTER.search(title) or not RESULT.search(title) or NOTICE.search(title)):
        return None
    if source.get("format") == "wire" and not wire_attribution(page, url, source):
        return None
    issued = publication_date(page)
    if not issued or issued > as_of or (as_of - issued).days > 180:
        return None
    body = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", page, flags=re.S | re.I)
    results = []
    for rows in grids(body):
        parts = {}
        if result := statement(rows, issued, breakdown=parts):
            results.append(result)
            if breakdown is not None and len(results) == 1:
                breakdown.update(parts)
    if not results or len({(end, value) for end, value, _ in results}) != 1:
        return None
    end, revenue, evidence = results[0]
    row = quarter_row(company, source, url, issued, end, revenue, evidence)
    if source.get("format") == "wire":
        row["publisher"] = source["publisher"] + "（PR Newswire 发布）"
        row["revenue_evidence"] = row["revenue_evidence"].replace("官网合并利润表", "企业署名公告合并利润表")
    return row


def wire_attribution(page, url, source):
    """A wire host is shared by different companies. Require issuer and stock identity."""
    if not re.fullmatch(r"https://www\.prnewswire\.com/news-releases/[a-z0-9-]+-\d+\.html", url):
        return False
    company = re.escape(source["publisher"])
    ticker = re.escape(source["ticker"])
    body = plain(re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", page, flags=re.S | re.I))
    return bool(re.search(r"\bNews provided by\s+" + company + r"(?=\s|$)", body)
                and re.search(r"\bSOURCE\s+" + company + r"(?=\s|$)", body)
                and re.search(company + r"\s*\((?:NASDAQ|NYSE):\s*" + ticker + r"\)", body))


def quarter_row(company, source, url, issued, end, revenue, evidence):
    label = f"截至 {end} 的季度"
    return dict(entity=company, region="美国", publisher=company + " 官方业绩公告", source_url=url,
                source_id=f"issuer-{source['cik']}-quarter-{end}", title=f"{company} · {label}业绩",
                status="企业已披露", published_at=issued.isoformat(), period_kind="quarter", period_label=label,
                period_end=end.isoformat(), currency="USD", revenue=revenue,
                revenue_evidence=f"官网合并利润表，{label}，{evidence}")


def read_page(url):
    if issuer_pdf.DEERE_ASSET.fullmatch(url):
        try:
            return fetch(url, follow_redirects=False)
        except HTTPError as exc:
            target = (exc.headers or {}).get("Location", "")
            if exc.code != 303 or not target.startswith("https://cf-store.widencdn.net/"):
                raise
            return fetch(target, follow_redirects=False)
    raw = fetch(url, follow_redirects=False)
    return raw if url.endswith(".pdf") else decode_response(raw, limit=10 * 1024 * 1024)


def read_issuer(company, source, as_of, read):
    entry = dict(source=company + " 官网财报", table="financial_reports", status="empty", requests=0)
    if source.get("format") == "wire":
        entry.update(source=company + " 公司署名公告", format="wire")
    try:
        entry["requests"] += 1
        is_pdf = source.get("format") == "pdf"
        if is_pdf:
            year = as_of.year - int(as_of.month <= 3)
            source = dict(source, index=source["index"].format(year=year))
            entry["format"] = "pdf"
        index = read("https://" + source["host"] + source.get("index", DEFAULT_INDEX))
        link = issuer_pdf.release(index, source) if is_pdf else next(release_links(index, source), None)
        if not link:
            entry["reason"] = "no_recent_release"
            return entry, None
        entry["requests"] += 1
        breakdown = {}
        if is_pdf:
            report = issuer_pdf.parse(issuer_pdf.text_pages(read(link)), source["layout"], as_of)
            row = quarter_row(company, source, link, *report) if report else None
        else:
            row = parse_release(read(link), link, source, company, as_of, breakdown=breakdown)
        if row:
            if breakdown:
                entry["revenue_components_usd"] = breakdown
            entry.update(status="read", rows=1, period_end=row["period_end"], latest_filing=row["published_at"],
                         source_url=link, revenue_usd=row["revenue"])
            return entry, row
        entry["reason"] = "unverified_statement"
    except ImportError:
        entry.update(status="skipped", reason="missing_pdf_reader")
    except AccessPaused:
        entry["requests"] -= 1
        entry.update(status="skipped", reason="cooldown_or_budget")
    except (OSError, ValueError, ET.ParseError) as exc:
        entry.update(status="failed", reason=error_code(exc))
    return entry, None


def collect_reports(root, profiles, *, missing=None, read=None):
    path = root / "rules/enterprise/quarterly_sources.json"
    sources = json.loads(path.read_text(encoding="utf-8")).get("issuer_web", []) if path.exists() else []
    companies = {int(p["sec"]["cik"]): name for name, p in profiles.items() if p.get("sec")}
    targets = [(companies[s["cik"]], s) for s in sources if s["cik"] in companies
               and (missing is None or companies[s["cik"]] in missing)]
    entries, rows = [], []
    as_of = market_today()
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(read_issuer, name, source, as_of, read or read_page) for name, source in targets]
        for task in tasks:
            entry, row = task.result()
            entries.append(entry)
            if row:
                rows.append(row)
    summary = dict(configured=len(sources), attempted=len(entries), read=len(rows),
                   uncovered=len(companies if missing is None else missing) - len(targets),
                   failed=sum(e["status"] == "failed" for e in entries),
                   skipped=sum(e["status"] == "skipped" for e in entries),
                   empty=sum(e["status"] == "empty" for e in entries))
    return rows, entries, summary


def reconcile(root, rows, entries, summary):
    """Compare only the same issuer and quarter. Never replace SEC disclosures with issuer HTML."""
    path = root / "data/enterprise.json"
    archive = json.loads(path.read_text(encoding="utf-8")) if rows and path.exists() else {}
    existing = {r["source_id"]: r for r in archive_rows(archive, "financial_reports")
                if r.get("source_id") and r.get("currency") == "USD"}
    accepted = []
    counts = Counter()
    for row, entry in zip(rows, (e for e in entries if e["status"] == "read"), strict=True):
        key = row["source_id"]
        prior = existing.get(key.replace("issuer-", "sec-", 1)) or existing.get(key)
        if prior:
            if prior["revenue"] == row["revenue"]:
                outcome = "confirmed" if prior["publisher"] == "SEC EDGAR" else "unchanged"
            else:
                outcome = "conflict"
                evidence = prior.get("revenue_evidence", "")
                source = row.get("revenue_evidence", "")
                delta = abs(Decimal(prior["revenue"]) - Decimal(row["revenue"]))
                reason = "different_amount"
                components = entry.get("revenue_components_usd", {})
                if prior["revenue"] in components.values():
                    reason = "prior_matches_component"
                    entry["matching_components"] = [k for k, v in components.items() if v == prior["revenue"]]
                elif ("RevenueFromContractWithCustomer" in evidence and
                      re.search(r"\boperating revenues?\b", source, re.I)):
                    reason = "different_revenue_definitions"
                elif "减前三季度" in evidence and "thousands USD" in source and delta <= 1000:
                    reason = "possible_derived_quarter_rounding"
                entry.update(previous_revenue_usd=prior["revenue"], previous_url=prior["source_url"],
                             difference_usd=str(delta), review_reason=reason, previous_basis=evidence,
                             issuer_basis=source)
        else:
            outcome = "accepted"
            accepted.append(row)
        entry["outcome"] = outcome
        counts[outcome] += 1
    summary.update({key: counts[key] for key in ("accepted", "confirmed", "unchanged", "conflict")})
    return accepted
