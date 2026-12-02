"""Repeatable historical backfill from dated, first-party archive indexes."""
import datetime as dt
import hashlib
import io
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

from collectors.public_institutions import fed_decision, fetch, metadata, plain
from institution_rules import default_rules


START = 1978
CACHE = Path(__file__).resolve().parents[2] / ".market-radar/history-cache"
WHEEL = "https://files.pythonhosted.org/packages/9d/b5/36b52010264f40f35fcd469f62586c0d88753c16682f2e156c42347f884b/pypdf-7.2.0-py3-none-any.whl"
SHA = "5edb9b033dd55cecead9303370e6854c1a3b979669bde1c46024cde0228405b1"


def pdf_reader():
    try:
        from pypdf import PdfReader
    except ImportError:
        path = CACHE.parent / "tools" / WHEEL.split("/")[-1]
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != SHA:
            raw = fetch(WHEEL)
            if hashlib.sha256(raw).hexdigest() != SHA:
                raise ValueError("PDF 解析依赖校验失败")
            path.write_bytes(raw)
        sys.path.insert(0, str(path))
        from pypdf import PdfReader
    return PdfReader


def government_catalog(year):
    url = f"https://www.gov.cn/zhengce/pdfFile/{year}_PDF.pdf"
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"gov-{year}.pdf"
    raw = cache.read_bytes() if cache.exists() else fetch(url)
    reader = pdf_reader()(io.BytesIO(raw))
    rows = []
    for page_no, page in enumerate(reader.pages, 1):
        text = re.sub(r"\s+", "", page.extract_text(extraction_mode="layout"))
        for item in text.split("索引号：")[1:]:
            match = re.match(r"([\d/-]+)主题分类：(.+?)发布机构：(.+?)成文日期：(\d{4})年(\d{1,2})月(\d{1,2})日名称：(.+?)文号：(.*?)(?:主题词：|[.]{3}|$)",item)
            if not match:
                continue
            ident, topic, entity, y, m, d, title, document = match.groups()
            if int(y) != year or not default_rules().catalog_economy.search(topic):
                continue
            rows.append(dict(source_url=url+"#page="+str(page_no), source_id=ident, document_no=document,
                             title=title, region="中国", entity=entity, publisher="国务院办公厅政府信息公开目录",
                             reference_date=dt.date(year,int(m),int(d)).isoformat(), source_topic=topic,
                             status="目录收录 · 日期为成文日"))
    if not rows:
        raise ValueError(f"{year} 年国务院目录未解析出经济文件")
    if not cache.exists():
        cache.write_bytes(raw)
    return rows


def fed_history():
    base = "https://www.federalreserve.gov/monetarypolicy/"
    index = fetch(base+"fomc_historical_year.htm").decode()
    years = sorted({int(y) for y in re.findall(r'href="[^"]*fomchistorical(\d{4})\.htm"',index) if int(y)>=START})
    if START not in years:
        raise ValueError("美联储历史索引缺少年份")
    rows = {}
    def year_links(y):
        html = fetch(base+f"fomchistorical{y}.htm").decode()
        for href, label in re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>',html,re.I|re.S):
            label = plain(label)
            if not re.match(r"^(record of policy actions|statement(?:\s|\(|$)|minutes(?: of (?:actions|the))?)",label,re.I):
                continue
            date = re.search(rf"({y})(\d{{2}})(\d{{2}})",href)
            if date:
                day = dt.date(*map(int,date.groups())).isoformat()
                # Prefer the published statement / policy action record when several documents cover the same meeting.
                rank = 1 if label.lower().startswith("minutes") else 0
                yield day, rank, dict(source_url=urljoin(base,href), source_id="fomc-"+day, region="美国",
                            entity="联邦公开市场委员会",publisher="美联储",geo="US",geo_basis="联邦货币政策会议",
                            title=f"FOMC 货币政策会议 · {day} · {label.split(' (')[0]}", reference_date=day,
                            status="美联储会议档案")
    def read_year(y):
        return list(year_links(y))
    with ThreadPoolExecutor(max_workers=3) as pool:
        for meeting in pool.map(read_year,years):
            for day, rank, row in meeting:
                if day not in rows or rank < rows[day][0]:
                    rows[day] = rank,row
    calendar = fetch(base+"fomccalendars.htm").decode()
    for href,y,m,d in re.findall(r'href="(/newsevents/pressreleases/monetary((?:19|20)\d\d)(\d\d)(\d\d)a\.htm)"',calendar):
        day = dt.date(int(y),int(m),int(d)).isoformat()
        if day not in rows:
            rows[day] = 0,dict(source_url=urljoin(base,href),region="美国",entity="联邦公开市场委员会",
                               publisher="美联储",title=f"FOMC 货币政策声明 · {day}",published_at=day,
                               geo="US",geo_basis="联邦货币政策声明",status="美联储声明")
    modern = [r for _,r in rows.values() if r.get("published_at")]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(fed_decision,modern))
    return [r for _,r in rows.values()]


def consumption_policy():
    url = "https://www.mee.gov.cn/zcwj/gwywj/202408/t20240806_1083436.shtml"
    meta, page = metadata(url)
    doc = re.search(r"国发〔\d{4}〕\d+号",page)
    return [dict(title=meta["articletitle"],published_at=meta["pubdate"][:10],document_no=doc[0],
                 source_url=url,region="中国",publisher="生态环境部政府信息公开",entity="国务院",status="国务院文件")]


def domestic_focus_policies():
    miit = "https://www.miit.gov.cn"
    sources = (
        ("/xwfb/szyw/art/2025/art_f8bd63905b384841a84e643c1b9455c7.html", "国务院", "国发〔2025〕11号"),
        ("/jgsj/kjs/wjfb/art/2024/art_a9950c3b3cbe47b4b45519ce4a376687.html", "工业和信息化部等七部门", "工信部联科〔2024〕11号"),
        ("/xwfb/szyw/art/2025/art_f391ff814a2e4a14913602f51759d593.html", "国务院办公厅", "国办发〔2024〕53号"),
        ("https://most.gov.cn/xxgk/xinxifenlei/fdzdgknr/fgzc/gfxwj/gfxwj2026/202610/t20261021_197540.html", "中共中央办公厅 国务院办公厅", ""),
        ("https://shca.miit.gov.cn/xwdt/szyw/art/2025/art_830ac731175c491db00549ab32e3b48b.html", "中共中央办公厅 国务院办公厅", ""),
        ("https://www.ndrc.gov.cn/xxgk/zcfb/tz/202512/t20251230_1402851.html", "国家发展改革委 财政部", "发改环资〔2025〕1745号"),
    )
    results = []
    for href, entity, document in sources:
        url = urljoin(miit, href)
        meta, page = metadata(url)
        if document and document not in page:
            raise ValueError(f"公文文号未能核对 {url}")
        date = dt.date.fromisoformat(meta["pubdate"][:10]).isoformat()
        results.append(dict(source_url=url, title=meta["articletitle"], published_at=date,
                            publisher=meta.get("sitename") or entity, entity=entity, region="中国",
                            document_no=document, status="公开公文 · 日期为来源页发布日"))
    return results


def foreign_focus_policies():
    base = "https://www.federalregister.gov/api/v1/documents/"
    results = []
    for document in ("2023-20471", "2024-28270", "2025-14218", "2024-18519",
                     "2026-23529", "2026-00789", "2026-02866", "2026-04952"):
        item = json.loads(fetch(base+document+".json"))
        if item["document_number"] != document:
            raise ValueError(f"美国联邦公报编号未能核对 {document}")
        agencies = item["agencies"]
        results.append(dict(source_url=item["html_url"], title=item["title"], published_at=item["publication_date"],
                            effective_on=item.get("effective_on") or "", document_no=document,
                            publisher="美国联邦公报", entity=agencies[-1]["name"], region="美国",
                            geo="US", geo_basis="联邦公报所载文件的发布层级",
                            status=item.get("action") or "联邦公报已刊载"))
    return results


def merchants_history():
    url="https://www.cmhk.com/main/gyzsj/qyls/zsls/index.html"
    cache=CACHE/"merchants-index.html"
    fresh=cache.exists() and time.time()-cache.stat().st_mtime<86400
    page=cache.read_text(encoding="utf8") if fresh else fetch(url).decode()
    rows=[]
    for year, body in re.findall(r'<li\b[^>]*\btag="t(\d{4})"[^>]*>.*?<span>(.*?)</span>',page,re.S|re.I):
        summary=plain(body)
        if int(year)>=START and summary:
            rows.append(dict(title=f"招商局集团 {year} 年业务大事记",summary=summary[:240],reference_date=year,
                             publisher="招商局集团档案",entity="招商局集团",region="中国",source_url=url,
                             source_id="cmhk-"+year,status="企业历史年表"))
    if not rows:
        raise ValueError("招商局年表缺少年份")
    if not fresh:
        CACHE.mkdir(parents=True,exist_ok=True)
        cache.write_text(page,encoding="utf8")
    return rows


def bank_filings():
    url="https://www.boc.cn/investor/ir3/"
    index=fetch(url).decode()
    pages=int(re.search(r"createPageHTML\((\d+),",index)[1])
    filings={}
    for n in range(pages):
        html=fetch(url+f"index_{n}.html").decode() if n else index
        for href,title,date in re.findall(r'<a\s+href="(\./[^"]+)"\s+title="([^"]+)"[^>]*>[^<]+</a>\s*<span>\[\s*([\d-]+)',html):
            year=re.match(r"(20\d\d)年?(?:年度报告|年报)",title)
            if year and not re.search("摘要|英文|H股|公告|监事会",title):
                filings.setdefault(year[1],dict(title="中国银行 · "+title,source_url=urljoin(url,href),publisher="中国银行投资者关系",
                                      source_id="boc-annual-"+year[1],entity="中国银行",region="中国",
                                      reference_date=year[1],published_at=date,status="官方年度报告"))
    if not filings:
        raise ValueError("中国银行年度报告目录未匹配")
    return list(filings.values())


def historical_events():
    url="https://www.12371.cn/2018/12/17/ARTI1545002856640593.shtml"
    year, rows = 0, []
    for html in re.findall(r"<p\b[^>]*>(.*?)</p>",fetch(url).decode(),re.I|re.S):
        text=plain(html)
        if re.fullmatch("[〇一二三四五六七八九]{4}年",text):
            year=int(text[:4].translate(str.maketrans("〇一二三四五六七八九","0123456789")))
            continue
        match=re.match(r"(\d{1,2})月(\d{1,2})日(?:[—－至]+(?:\d{1,2}月)?\d{1,2}日)?\s+([^。]+)",text)
        if year<START or not match:
            continue
        title=match[3]
        row=dict(title=title, source_url=url, region="中国",publisher="中央党史和文献研究院大事记",
                 occurred_on=dt.date(year,int(match[1]),int(match[2])).isoformat(),status="历史大事记 · 采用起始日期")
        if len(title)<=120 and default_rules().classify("political_events",row)["event_types"]:
            row["source_id"]="reform-"+row["occurred_on"]+"-"+hashlib.sha256(title.encode()).hexdigest()[:12]
            rows.append(row)
    if not rows or min(r["occurred_on"] for r in rows)[:4]!=str(START):
        raise ValueError("国内政治大事记起始年份核对失败")
    return rows


def fed_appointments():
    url="https://www.federalreserve.gov/aboutthefed/bios/board/boardmembership.htm"
    rows=[]
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>",fetch(url).decode(),re.I|re.S):
        cols=re.findall(r"<td\b[^>]*>(.*?)</td>",tr,re.I|re.S)
        if len(cols)!=3:
            continue
        person=re.match(r'\s*<a href="[^"]+"[^>]*>([^<]+)</a>',cols[0],re.I)
        date=re.fullmatch(r"([A-Za-z]+)\.? (\d{1,2}), (\d{4})",plain(cols[1]))
        if not person or not date or int(date[3])<START:
            continue
        month=dt.datetime.strptime(date[1][:3],"%b").month
        day=dt.date(int(date[3]),month,int(date[2])).isoformat()
        name=plain(person[1])
        rows.append(dict(source_url=url,source_id=f"oath-{name}-{day}",title=name+" 宣誓就任美联储理事",
                         occurred_on=day,entity="美联储理事会",publisher="美联储理事名录",region="美国",geo="US",
                         geo_basis="联邦机构理事就职",status="理事名录 · 日期为首次宣誓日"))
    if not rows or min(r["occurred_on"] for r in rows)[:4]!=str(START):
        raise ValueError("理事就职档案起始年份核对失败")
    return rows


def corporate_history():
    boc = "https://www.boc.cn/aboutboc/ab7/"
    letters = "https://www.berkshirehathaway.com/letters/"
    milestones, filings = [], []
    for href, title in re.findall(r'<a\s+href="(\./[^"]+\.html)"\s+title="([^"]+)"',fetch(boc).decode()):
        date = re.search(r"[（(](\d{4})年",title)
        if date and int(date[1])>=START:
            milestones.append(dict(title=plain(title),source_url=urljoin(boc,href),publisher="中国银行行史",
                                   entity="中国银行",region="中国",reference_date=date[1],status="企业行史 · 年份为起始年"))
    for href, year in re.findall(r'<a\s+href="([^"]+)"[^>]*>\s*(\d{4})\s*</a>',fetch(letters+"letters.html").decode("latin1"),re.I):
        if int(year)>=START:
            filings.append(dict(title=f"伯克希尔·哈撒韦 {year} 年度股东信",source_url=urljoin(letters,href),
                                entity="伯克希尔·哈撒韦",publisher="伯克希尔·哈撒韦",region="美国",reference_date=year,
                                status="官方股东信 · 年份为报告年度"))
    reports = "https://www.berkshirehathaway.com/reports.html"
    letter_years = {r["reference_date"] for r in filings}
    for href, year in re.findall(r'href="((20\d\d)ar/linksannual\d+\.html)"',fetch(reports).decode("latin1"),re.I):
        if year not in letter_years:
            filings.append(dict(title=f"伯克希尔·哈撒韦 {year} 年度报告",source_url=urljoin(reports,href),
                                publisher="伯克希尔·哈撒韦年度报告",entity="伯克希尔·哈撒韦",region="美国",
                                reference_date=year,status="官方年报目录 · 年份为报告年度"))
    if not all(any(r["reference_date"]==str(START) for r in group) for group in (filings,milestones)):
        raise ValueError("企业历史索引缺少起始年，请核查原始索引")
    return {"financial_reports":filings,"research_directions":milestones}
