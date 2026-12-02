"""Public issuer announcements, quarterly disclosures, and separately attributed discussions."""
import calendar
import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urljoin

from collectors.public_institutions import fetch, plain
from institution_rules import default_rules


def apple_feed():
    return ET.fromstring(fetch("https://www.apple.com/newsroom/rss-feed.rss")).findall("{*}entry")


def product_announcements():
    rows = []
    for entry in apple_feed():
        title = plain(entry.findtext("{*}title"))
        row = dict(title=title, source_url=entry.findtext("{*}id"), published_at=entry.findtext("{*}updated")[:10],
                   summary=plain(entry.findtext("{*}content"))[:240], entity="Apple", region="美国",
                   publisher="Apple Newsroom", status="企业已披露")
        if default_rules().classify("research_directions",row)["category"] != "待核验":
            rows.append(row)
    return rows


def qwen_announcements():
    items = ET.fromstring(fetch("https://qwenlm.github.io/blog/index.xml")).findall(".//item")
    rows = []
    for item in items[:20]:
        title = plain(item.findtext("title"))
        description = plain(item.findtext("description"))
        rows.append(dict(title=title, source_url=item.findtext("link"), entity="阿里巴巴", region="中国",
                         published_at=parsedate_to_datetime(item.findtext("pubDate")).date().isoformat(),
                         summary=description[:240], publisher="通义千问团队", status="企业已披露"))
    return rows


def model_release(company, url, ident, published="", title=""):
    page = fetch(url).decode("utf-8")
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.S)
    if not title and not heading:
        raise ValueError(f"缺少模型公告标题：{url}")
    if not published:
        date = re.search(r"<time\b[^>]*>\s*(\d{4}-\d{2}-\d{2})\s*</time>", page)
        published = date[1] if date else ""
    summary = re.search(r'<meta\b[^>]*name="description"\s+content="([^"]*)"', page)
    return dict(entity=company, publisher=company+" 官方披露", region="中国", source_url=url,
                source_id=f"{company}-{ident}", title=plain(title or heading[1]), published_at=published,
                summary=plain(summary[1])[:240] if summary else "", status="公开研发方向", source_topic="官网研发公告")


def deepseek_announcements():
    base = "https://api-docs.deepseek.com/"
    locations = ET.fromstring(fetch(base+"sitemap.xml")).findall(".//{*}loc")
    releases = {loc.text: match[1] for loc in locations
                if (match := re.fullmatch(re.escape(base)+r"news/news(\d{6})/?", loc.text or ""))}
    return [model_release("深度求索", url, "news"+stamp, dt.datetime.strptime(stamp, "%y%m%d").date().isoformat())
            for url, stamp in sorted(releases.items(), key=lambda item:item[1], reverse=True)[:10]]


def minimax_announcements():
    base = "https://www.minimax.io"
    posts = json.loads(fetch(base+"/api/recent-research?locale=en&limit=12"))["items"]
    return [model_release("MiniMax", base+post["link"], post["link"].rsplit("/",1)[1], title=post["title"])
            for post in posts if re.fullmatch(r"/blog/[\w-]+", post["link"])
            and re.search(r"multimodal|speech|image|music|frontier coding|\bH3\b|\bM3\b|MiniMax Code|MaxProof", post["title"], re.I)]


def earnings_row(url, page, company):
    body = plain(re.sub(r"<(?:script|style)\b[^>]*>.*?</(?:script|style)>", "", page, flags=re.S | re.I))
    period = re.search(r"(first|second|third|fourth) quarter ended ([A-Za-z]+ \d{1,2}, \d{4})", body, re.I)
    quarters = ("first", "second", "third", "fourth")
    nio_newsroom = None
    if period:
        end = dt.datetime.strptime(period[2], "%B %d, %Y").date()
        quarter = quarters.index(period[1].lower()) + 1
    elif company == "蔚来" and (nio_newsroom := re.search(
            r"(\d{4}-\d{2}-\d{2}) NIO Inc\. Reports (?:Unaudited )?(First|Second|Third|Fourth) Quarter "
            r"(20\d{2}) Financial Results", body, re.I)):
        quarter = quarters.index(nio_newsroom[2].lower()) + 1
        year, month = int(nio_newsroom[3]), quarter * 3
        end = dt.date(year, month, calendar.monthrange(year, month)[1])
    else:
        raise ValueError(f"缺少季度截止日 {url}")
    if company == "Apple":
        revenue_pattern = r"(?:quarterly |quarter |posted (?:record )?)revenue of \$\s*([\d,.]+) (billion|million)"
        fiscal = re.search(r"fiscal (\d{4}) (?:first|second|third|fourth) quarter", body, re.I)
        issued = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', page)
        year = fiscal[1] if fiscal else None
        published = issued[1] if issued else None
        region, currency = "美国", "USD"
    else:
        revenue_pattern = r"total revenues were RMB\s*([\d,.]+) (million|billion)"
        issued = re.search(r"([A-Za-z]+ \d{1,2}, \d{4}),\s*Shanghai", body, re.I)
        published = dt.datetime.strptime(issued[1], "%B %d, %Y").date().isoformat() if issued else None
        if nio_newsroom:
            published = dt.date.fromisoformat(nio_newsroom[1]).isoformat()
        year = end.year
        region, currency = "中国", "CNY"
    revenue = re.search(revenue_pattern, body, re.I)
    if not revenue or not published or not year:
        raise ValueError(f"缺少可核实的季度营收或披露日期 {url}")
    amount = Decimal(revenue[1].replace(",", "")) * (10**9 if revenue[2].lower()=="billion" else 10**6)
    margin = re.search(r"(?:company )?gross margin was ([\d.]+)\s*(?:percent|%)", body, re.I)
    label = f"{year} 财年 Q{quarter}" if company=="Apple" else f"{year} Q{quarter}"
    return dict(source_url=url, source_id=f"{company}-{end}", title=f"{company} · {label} 业绩",
                entity=company, publisher=company+" 官方业绩公告", status="企业已披露",
                region=region, period_end=end.isoformat(), period_label=label, period_kind="quarter",
                published_at=published, currency=currency, revenue=str(int(amount)), gross_margin=margin[1] if margin else "",
                revenue_evidence=revenue[0])


def apple_earnings():
    archive = ["2026/04/apple-reports-second-quarter-results/", "2026/07/apple-reports-third-quarter-results/",
               "2026/11/apple-reports-fourth-quarter-results/"]
    urls = {urljoin("https://www.apple.com/newsroom/", path) for path in archive}
    urls.update(e.findtext("{*}id") for e in apple_feed() if re.search("reports .*quarter results", e.findtext("{*}title"), re.I))
    return [earnings_row(url, fetch(url).decode(), "Apple") for url in sorted(urls)]


def nio_earnings():
    base = "https://www.nio.com"
    paths = {"/news/20260521001", "/news/20260901002"}
    for url, content in re.findall(r'<a[^>]+href="(/news/\d+)"[^>]*>(.*?)</a>', fetch(base+"/news").decode(), re.S):
        if re.search(r"reports .*quarter.*financial results", plain(content), re.I):
            paths.add(url)
    return [earnings_row(base+path, fetch(base+path).decode(), "蔚来") for path in sorted(paths)]


def public_discussion(company, query, *, recent_days=None, limit=None):
    params = {"tags":"story", "query":query, "hitsPerPage":35}
    if recent_days is not None:
        start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=recent_days)
        params["numericFilters"] = f"created_at_i>={int(start.timestamp())}"
    hits = json.loads(fetch("https://hn.algolia.com/api/v1/search_by_date?" + urlencode(params)))["hits"]
    rows = []
    for hit in hits:
        title = hit.get("title") or ""
        subject = default_rules().discussion_entity(title, [company])
        if not subject or not hit.get("num_comments"):
            continue
        ident = hit["objectID"]
        rows.append(dict(title=title, source_id=ident, source_url="https://news.ycombinator.com/item?id="+ident,
                         article_url=hit.get("url") or "", entity=company, region=subject[1],
                         published_at=hit["created_at"][:10], publisher="Hacker News",
                         replies=str(hit["num_comments"]), points=str(hit["points"]), status="公开讨论"))
    return rows[:limit]


def v2ex_discussions():
    rows = {}
    for node in ("apple", "qna"):
        items = json.loads(fetch("https://www.v2ex.com/api/topics/show.json?node_name="+node))
        for item in items:
            if not item["replies"]:
                continue
            subject = default_rules().discussion_entity(item["title"], ["腾讯","Apple"])
            if subject:
                ident = str(item["id"])
                rows[ident] = dict(title=item["title"], source_url="https://www.v2ex.com/t/"+ident, source_id=ident,
                                   entity=subject[0], region=subject[1], publisher="V2EX", status="公开讨论",
                                   replies=str(item["replies"]), published_at=dt.datetime.fromtimestamp(
                                       item["created"],dt.timezone(dt.timedelta(hours=8))).date().isoformat())
    return list(rows.values())
