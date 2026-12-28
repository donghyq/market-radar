"""Quarterly statements in public investor PDFs. Only configured issuer layouts are accepted."""
import calendar
from datetime import date, datetime
from html import unescape
from io import BytesIO
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlsplit

from collectors.public_institutions import plain


MONEY = r"(\d{1,3}(?:,\d{3})+|\d+)"
QUARTERS = ("First", "Second", "Third", "Fourth")


DEERE_ASSET = re.compile(
    r"https://johndeere\.widen\.net/content/[a-z0-9]+/original/deere-[1-4]q\d{2}-earnings-release\.pdf\?u=[a-z0-9]+"
)


def deere_link(raw, source):
    if source["host"] != "www.deere.com" or source["cik"] != 315189:
        return None
    # Investor pages embed links in an HTML-escaped document. Keep only the stable
    # public asset link, never its signed CDN redirect.
    links = set(DEERE_ASSET.findall(unescape(raw)))
    return links.pop() if len(links) == 1 else None


def deere(cover, statement):
    dates = re.search(
        r"MOLINE, (?:Illinois|Ill\.) \(([A-Za-z]+ \d{1,2}, 20\d\d)\).{0,14}Deere & Company reported "
        r"net income.{1,80}for the (first|second|third|fourth) quarter ended ([A-Za-z]+ \d{1,2}, 20\d\d)", cover)
    if not dates:
        return None
    issued, end = calendar_date(dates[1]), calendar_date(dates[3])
    prefix = (rf"^DEERE & COMPANY {dates[2].upper()} QUARTER {end.year} PRESS RELEASE "
              rf"\(In millions of dollars\) Unaudited Three Months Ended Years Ended "
              rf"{end:%B} {end.day} [A-Za-z]+ \d+ % {end:%B} {end.day} [A-Za-z]+ \d+ % "
              rf"{end.year} {end.year - 1} Change {end.year} {end.year - 1} Change Net sales and revenues: ")
    if not re.match(prefix, statement):
        return None
    labels = ("Production & Precision Ag net sales", "Small Ag & Turf net sales",
              "Construction & Forestry net sales", "Financial Services revenues",
              "Other revenues", "Total net sales and revenues")
    amounts = []
    for label in labels:
        values = re.findall(re.escape(label) + r" (?:\$ )?" + MONEY + " ", statement)
        if len(values) != 1:
            return None
        amounts.append(amount(values[0]))
    if sum(amounts[:-1]) == amounts[-1]:
        return issued, end, amounts[-1], labels[-1]
    return None


def release(raw, source):
    if source["layout"] == "deere":
        return deere_link(raw, source)
    host = source["host"]
    for href, label in re.findall(r"""<a\b[^>]*?\bhref=["']([^"']+)["'][^>]*>(.*?)</a>""", raw, re.I | re.S):
        url = urljoin("https://" + host + source["index"], unescape(href).partition("#")[0])
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != host or parsed.query:
            continue
        if source["layout"] == "adobe":
            if (plain(label).casefold() == "earnings press release"
                    and re.fullmatch(r"/cc-shared/assets/investor-relations/pdfs/[a-zA-Z0-9_/-]+\.pdf", parsed.path)):
                return url
        elif source["layout"] == "att" and re.fullmatch(
                r"/~/media/Files/A/ATT-IR-V2/financial-reports/quarterly-earnings/20\d{2}/[1-4]Q-20\d{2}/"
                r"[1-4]Q\d{2}_ATT_Financial_and_Operational_Schedules_and_Non_GAAP_Reconciliations\.pdf", parsed.path):
            return url
    return None


def text_pages(raw):
    if not isinstance(raw, bytes) or not raw.startswith(b"%PDF-") or len(raw) > 10 * 1024 * 1024:
        raise ValueError("无效财报 PDF")
    local = str(Path(__file__).resolve().parents[2] / ".market-radar" / "issuer-pdf")
    if Path(local).is_dir() and local not in sys.path:
        sys.path.append(local)
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        pdf = PdfReader(BytesIO(raw))
        if not 1 <= len(pdf.pages) <= 80:
            raise ValueError("不支持的财报页数")
        return [" ".join(page.extract_text().split())[:24_000] for page in pdf.pages[:8]]
    except (PyPdfError, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("财报 PDF 不可读") from exc


def calendar_date(value):
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(value.replace(".", ""), fmt).date()
        except ValueError:
            continue
    raise ValueError("无效财报日期")


def amount(value):
    return int(value.replace(",", ""))


def adobe(cover, statement):
    posted = re.search(r"SAN JOSE, Calif\.\s*[–—-]\s*([A-Za-z]+\.? \d{1,2}, 20\d\d)\s*[–—-]\s*Adobe\b", cover)
    dates = re.search(r"Three Months Ended (?:Six Months Ended |Nine Months Ended |Twelve Months Ended )?"
                      r"([A-Za-z]+ \d{1,2}, 20\d\d) ([A-Za-z]+ \d{1,2}, 20\d\d)", statement)
    if not posted or not dates or not re.search(r"financial results for its (?:first|second|third|fourth) quarter", cover, re.I):
        return None
    end = calendar_date(dates[1])
    if not 350 <= (end - calendar_date(dates[2])).days <= 380:
        return None
    amounts = []
    for label in ("Subscription", "Product", "Services and other", "Total revenue"):
        row = re.search(r"\b" + label + r"[ .]+\$? *" + MONEY + r"(?= )", statement)
        if not row:
            return None
        amounts.append(amount(row[1]))
    if sum(amounts[:3]) != amounts[3]:
        return None
    return calendar_date(posted[1]), end, amounts[3], "Total revenue"


def att(cover, statement):
    posted = re.search(r"Reconciliations ([A-Za-z]+ \d{1,2}, 20\d\d)", cover)
    quarter = re.search(r"\b([1-4])Q(20\d\d)\b", cover)
    if not posted or not quarter or not statement.startswith("AT&T Inc. Financial Data "):
        return None
    q, year = int(quarter[1]), int(quarter[2])
    if not re.search(QUARTERS[q - 1] + rf" Quarter Percent .{{0,48}}?{year} {year-1} Change", statement):
        return None
    month = q * 3
    end = date(year, month, calendar.monthrange(year, month)[1])
    amounts = []
    for label in ("Service", "Equipment", "Total Operating Revenues"):
        row = re.search(r"\b" + label + r" \$? *" + MONEY + r"(?= )", statement)
        if not row:
            return None
        amounts.append(amount(row[1]))
    if sum(amounts[:2]) != amounts[2]:
        return None
    return calendar_date(posted[1]), end, amounts[2], "Total operating revenues"


def parse(pages, layout, as_of):
    if not pages:
        return None
    parser = {"adobe": adobe, "att": att, "deere": deere}[layout]
    statements = [(n, text) for n, text in enumerate(pages, 1)
                  if (text.startswith("DEERE & COMPANY ") if layout == "deere" else
                      re.match(r"^(?:AT&T Inc\. Financial Data |Condensed )?Consolidated Statements of Income\b", text))]
    if len(statements) != 1:
        return None
    number, statement = statements[0]
    header = statement[:700]
    if ("in millions" not in header.lower() or re.search(
            r"\b(?:billions|thousands|preliminary|non.gaap|forecast|EUR|GBP|CAD|JPY|CNY)\b|[€£¥]", header, re.I)):
        return None
    result = parser(pages[0][:2000], header)
    if result:
        issued, end, millions, label = result
        if 0 <= (as_of - issued).days <= 180 and 0 <= (issued - end).days <= 120 and millions > 0:
            return issued, end, str(millions * 1_000_000), f"PDF p.{number}, {label} {millions:,} millions USD"
    return None
