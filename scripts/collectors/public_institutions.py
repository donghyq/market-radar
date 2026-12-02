"""Public Chinese and US policy, official event, product and hiring sources."""
from institution_rules import default_rules

import datetime as dt
import html
import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urljoin


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MarketRadar/0.3.2"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if attempt or exc.code not in (502,503,504):
                raise
        except (TimeoutError,urllib.error.URLError) as exc:
            if attempt or not isinstance(getattr(exc,"reason",exc), TimeoutError):
                raise
        time.sleep(1)


def plain(value):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value or "")).split()).strip("\u200b ")


def articles(url):
    page = fetch(url).decode("utf-8")
    links = {urljoin(url, link): plain(title) for link, title in re.findall(
        r'<a\b[^>]*href="(\./20\d{4}/t\d{8}_\d+\.html)"[^>]*>(.*?)</a>', page, re.S)}
    if not links:
        raise ValueError("栏目未找到文章")
    return links.items()


def metadata(url):
    page = fetch(url).decode("utf-8")
    meta = {k.lower(): plain(v) for k, v in re.findall(
        r'<meta\s+(?:name|property)="([^"]+)"\s+content="([^"]*)"', page, re.I)}
    if not meta.get("articletitle") or not meta.get("pubdate"):
        raise ValueError(f"缺少文章标题或发布日期 {url}")
    return meta, page


def ndrc():
    rows = []
    for url, title in list(articles("https://www.ndrc.gov.cn/xxgk/zcfb/tz/"))[:14]:
        meta, page = metadata(url)
        doc = re.search(r"[\u4e00-\u9fff]+〔\d{4}〕\d+号", title)
        # Use the signed issuer when named in the masthead, not the publishing website.
        body = re.search(r'class=["\x27]?TRS_Editor[^>]*>(.*?)(?:class="attachment"|</article>)', page, re.S)
        lead = plain(body[1]) if body else ""
        issuer = re.match(r"((?:国家|国务院)[^。；《]{1,85}?)\s*关于", lead)
        effective = re.search(r"自(\d{4})年(\d{1,2})月(\d{1,2})日起施行", lead)
        scope_rules = default_rules().nationwide
        nationwide = scope_rules["title"].search(title) or scope_rules["body"].search(lead)
        rows.append(dict(source_url=url, title=meta["articletitle"], region="中国",
                         publisher="国家发展改革委", entity=issuer[1].strip() if issuer else "",
                         published_at=meta["pubdate"][:10], document_no=doc[0] if doc else "",
                         status="效力待核验",
                         geo="CN" if nationwide else "",
                         geo_basis="文件标题或实施条款明确提及全国" if nationwide else "",
                         effective_on=dt.date(*map(int, effective.groups())).isoformat() if effective else ""))
    return rows


def fed():
    items = ET.fromstring(fetch("https://www.federalreserve.gov/feeds/press_monetary.xml")).findall(".//item")
    rows = [dict(source_url=item.findtext("link"), title=item.findtext("title"), publisher="美联储",
                 entity="联邦公开市场委员会", region="美国", scope="美国货币政策",
                 geo="US", geo_basis="联邦公开市场委员会货币政策声明",
                 status="已发布声明", published_at=parsedate_to_datetime(item.findtext("pubDate")).date().isoformat())
            for item in items if "issues FOMC statement" in item.findtext("title", "")]
    return [fed_decision(row) for row in rows]


def fed_decision(row):
    match=default_rules().fomc_decision.search(plain(fetch(row["source_url"]).decode()))
    if match:
        row["decision_excerpt"]=match[0]
    return row


def beijing():
    rows = []
    for url, title in articles("https://www.beijing.gov.cn/gongkai/ldhd/"):
        if not re.search(r"本市.*选举|市政协.*议政|北京市.*会议|市人大常委会.*会议|市政府常务会", title):
            continue
        meta, _ = metadata(url)
        published = dt.date.fromisoformat(meta["pubdate"][:10])
        lead = meta.get("description") or meta.get("og:description", "")
        match = re.match(r"(\d{1,2})月(\d{1,2})日", lead)
        occurred = ""
        if match:
            for year in (published.year, published.year - 1):
                try:
                    date = dt.date(year, *map(int, match.groups()))
                except ValueError:
                    continue
                if 0 <= (published - date).days <= 14:
                    occurred = date.isoformat()
                    break
        rows.append(dict(source_url=url, title=title, publisher="北京市人民政府门户网站", region="中国",
                         entity="北京市政协" if "市政协" in title else "",
                         published_at=published.isoformat(), occurred_on=occurred, summary=lead, geo="city:北京",
                         geo_basis="报道中的北京市选举或市级会议",
                         status="事件日期已核对" if occurred else "事件日期待核验"))
    return rows


def federal_register(conditions, fields):
    query = urlencode(conditions + [("per_page", 12), ("order", "newest")] + [("fields[]", f) for f in fields])
    return json.loads(fetch("https://www.federalregister.gov/api/v1/documents.json?" + query))["results"]


def us_energy():
    fields = ("title", "html_url", "document_number", "publication_date", "effective_on", "action")
    items = federal_register([("conditions[type][]", "RULE"),
                              ("conditions[agencies][]", "federal-energy-regulatory-commission")], fields)
    return [dict(source_url=i["html_url"], document_no=i["document_number"], title=i["title"],
                 publisher="美国联邦公报", entity="联邦能源监管委员会", region="美国",
                 scope="美国联邦能源监管", published_at=i["publication_date"],
                 geo="US", geo_basis="美国联邦能源监管规则的管辖层级",
                 effective_on=i["effective_on"], status="最终规则已公布") for i in items
            if re.match(r"final rule\b", i.get("action") or "", re.I)]


def us_orders():
    fields = ("title", "html_url", "document_number", "signing_date", "publication_date", "executive_order_number")
    items = federal_register([("conditions[presidential_document_type]", "executive_order")], fields)
    return [dict(source_url=i["html_url"], source_id=i["document_number"], title=i["title"],
                 publisher="美国联邦公报", region="美国", entity="美国总统",
                 document_no=i["executive_order_number"], published_at=i["publication_date"], occurred_on=i["signing_date"],
                 geo="US", geo_basis="美国联邦行政事件，具体签署地点未定位",
                 status="签署日期已核对" if i["signing_date"] else "签署日期待核验") for i in items]


def tencent_releases():
    rows = []
    for project in ("MMKV", "ncnn"):
        releases = json.loads(fetch(f"https://api.github.com/repos/Tencent/{project}/releases?per_page=5"))
        for r in releases:
            if r["draft"] or r["prerelease"]:
                continue
            rows.append(dict(source_url=r["html_url"], source_id=str(r["id"]), title=project + " " + r["tag_name"],
                             entity="腾讯", publisher="腾讯开源", region="中国",
                             published_at=r["published_at"][:10], summary=(r.get("body") or "")[:500], status="正式发布"))
    return rows


def beijing_policies():
    base = "https://www.beijing.gov.cn/zhengce/zfwj/"
    links = re.findall(r'<a[^>]*href="(\./zfwj2016/szfwj/[^"]+\.html)"[^>]*>(.*?)</a>', fetch(base).decode(), re.S)
    rows = []
    for href, title in dict(links).items():
        title = plain(title)
        if "北京市" not in title or not re.search("规划|产业|消费|经济", title):
            continue
        url = urljoin(base,href)
        meta, _ = metadata(url)
        rows.append(dict(source_url=url,title=meta["articletitle"],published_at=meta["pubdate"][:10],region="中国",
                         entity="北京市人民政府",publisher="北京市人民政府",scope="北京市",geo="CN-BJ",
                         geo_basis="市政府文件标题明确适用于北京市",status="效力待核验"))
        if len(rows) == 6:
            break
    return rows


def brave_news():
    items = ET.fromstring(fetch("https://brave.com/blog/index.xml")).findall(".//item")
    categories = {"Brave Search news", "Privacy updates", "AI news & features", "Browser performance", "New products & features"}
    return [dict(source_url=i.findtext("link"), title=i.findtext("title"), publisher="Brave 官方博客",
                 entity="Brave", region="美国",
                 published_at=parsedate_to_datetime(i.findtext("pubDate")).date().isoformat(),
                 summary=plain(i.findtext("description"))[:280], status="企业已披露")
            for i in items if i.findtext("category") in categories]


def tencent_jobs():
    base = "https://careers.tencent.com/tencentcareer/api/post/"
    payload = json.loads(fetch(base + "Query?countryId=1&pageIndex=1&pageSize=12&language=zh-cn"))
    if payload["Code"] != 200:
        raise ValueError("腾讯招聘列表不可用")
    rows = []
    for post in payload["Data"]["Posts"]:
        if post["CountryName"] != "中国":
            continue
        ident = post["PostId"]
        details = json.loads(fetch(base + "ByPostId?" + urlencode({"postId": ident, "language": "zh-cn"})))
        if details["Code"] != 200 or str(details["Data"]["PostId"]) != str(ident):
            raise ValueError(f"腾讯岗位详情不匹配 {ident}")
        d = details["Data"]
        updated = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", d.get("LastUpdateTime", ""))
        rows.append(dict(source_url=f"https://careers.tencent.com/jobdesc.html?postId={ident}", source_id=ident,
                         title=d["RecruitPostName"], publisher="腾讯招聘", entity="腾讯", region="中国",
                         location=d["LocationName"], category=d["CategoryName"],
                         summary=plain(d["Responsibility"]), skills=plain(d["Requirement"]),
                         updated_on=dt.date(*map(int, updated.groups())).isoformat() if updated else "",
                         status="在招" if post["IsValid"] else "已下架"))
    return rows


def greenhouse(board, company, industry=None):
    payload = json.loads(fetch(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"))
    jobs = payload["jobs"]
    if payload.get("meta", {}).get("total") != len(jobs) or len({j["id"] for j in jobs}) != len(jobs):
        raise ValueError("不完整的招聘清单")
    rows = []
    rules = default_rules()
    for j in jobs:
        location = j["location"]["name"]
        codes, _ = rules.geography("job_postings", {"location": location})
        if not codes:
            offices = dict.fromkeys(office["location"] for office in j.get("offices", []) if office.get("location"))
            if offices:
                location = "; ".join(offices)
                codes, _ = rules.geography("job_postings", {"location": location})
        if not codes or not set(codes).issubset(rules.job_countries):
            continue
        region = "、".join(rules.country_names[c] for c in codes)
        markup = html.unescape(j.get("content") or "")
        lines = [plain(x) for x in re.split(r"</(?:li|p|h[1-6])>", markup, flags=re.I) if plain(x)]
        def excerpt(pattern):
            idx = next((n for n, line in enumerate(lines) if len(line) < 90 and re.search(pattern, line, re.I)), None)
            return " ".join(lines[idx+1:idx+4])[:700] if idx is not None else ""
        rows.append(dict(source_url=j["absolute_url"], source_id=j["id"], title=j["title"],
                         publisher=company + " 招聘", entity=company, region=region, category="招聘岗位",
                         location=location, published_at=(j.get("first_published") or "")[:10],
                         updated_on=(j.get("updated_at") or "")[:10], status="在招",
                         summary=excerpt(r"responsibilities|you will|what you.ll do"),
                         skills=excerpt(r"requirements|qualifications|you have|good fit if")))
    return rows, {str(j["id"]) for j in jobs}


def ashby(board, company):
    payload = json.loads(fetch(f"https://api.ashbyhq.com/posting-api/job-board/{board}"))
    return ashby_jobs(payload, company)


def ashby_jobs(payload, company):
    jobs = payload["jobs"]
    if not isinstance(jobs, list) or len({job["id"] for job in jobs}) != len(jobs):
        raise ValueError("招聘清单有重复职位或格式异常")
    rules = default_rules()
    rows, listed = [], set()
    for job in jobs:
        if not job.get("isListed"):
            continue
        listed.add(job["id"])
        places, countries = {}, {}
        for site in [job, *job.get("secondaryLocations", [])]:
            address = (site.get("address") or {}).get("postalAddress", {})
            location = ", ".join(dict.fromkeys(part for part in (site.get("location"), address.get("addressCountry")) if part))
            codes, _ = rules.geography("job_postings", {"location": location})
            if codes and set(codes).issubset(rules.job_countries):
                places[location] = None
                countries.update(dict.fromkeys(codes))
        if not places:
            continue
        description = (job.get("descriptionPlain") or "").splitlines()
        duties = next((i for i, line in enumerate(description) if len(line)<90 and re.search(
            r"responsibilities|what you.ll do|in this role",line,re.I)), None)
        summary = plain(" ".join(description[duties+1:]))[:700] if duties is not None else ""
        rows.append(dict(source_id=job["id"], source_url=job["jobUrl"], entity=company, publisher=company+" 招聘",
                         title=job["title"].strip(), location="; ".join(places),
                         region="、".join(rules.country_names[code] for code in countries),
                         published_at=(job.get("publishedAt") or "")[:10], status="在招", summary=summary))
    return rows, listed


def lever(board, company):
    jobs = json.loads(fetch(f"https://api.lever.co/v0/postings/{board}?mode=json"))
    rules = default_rules()
    rows, listed = [], set()
    for job in jobs:
        ident = job["id"]
        if ident in listed:
            raise ValueError("招聘清单有重复职位")
        listed.add(ident)
        fields = job["categories"]
        places = fields.get("allLocations") or [fields.get("location")]
        locations, countries = {}, {}
        for place in filter(None, places):
            codes, _ = rules.geography("job_postings", {"location": place})
            if codes and set(codes).issubset(rules.job_countries):
                locations[place] = None
                countries.update(dict.fromkeys(codes))
        if not locations:
            continue
        sections = job.get("lists") or []
        duties = next((plain(s.get("content")) for s in sections if re.search(r"will|responsibilities", s.get("text") or "", re.I)),
                      plain(job.get("descriptionBodyPlain")))
        skills = next((plain(s.get("content")) for s in sections if re.search(r"requirements|qualifications", s.get("text") or "", re.I)), "")
        rows.append(dict(source_url=job["hostedUrl"], source_id=ident, title=job["text"], entity=company,
                         publisher=company+" 招聘", location="; ".join(locations),
                         region="、".join(rules.country_names[code] for code in countries), category="招聘岗位",
                         status="在招", summary=duties[:700], skills=skills[:700]))
    return rows, listed
