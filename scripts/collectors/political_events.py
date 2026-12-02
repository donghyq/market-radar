"""Collect dated public event notices from official and public-service indexes."""
import datetime as dt
import re
from urllib.parse import urljoin

from collectors.public_institutions import fetch, plain
from institution_rules import default_rules


APEC_DECLARATIONS = "https://www.apec.org/meeting-papers/leaders-declarations"


def notices(base, pattern, publisher, region, limit=25):
    html = fetch(base).decode("utf-8")
    seen = set()
    for m in re.finditer(pattern, html, re.S | re.I):
        url = urljoin(base, m["url"])
        title = plain(m["title"])
        day = m["date"]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            day = dt.datetime.strptime(day, "%B %d, %Y").date().isoformat()
        if not title or (title,day) in seen and "whitehouse.gov" not in base and "12371.cn" not in base:
            continue
        if url in seen:
            continue
        seen.update((url,(title,day)))
        yield dict(source_url=url, title=title, published_at=day, publisher=publisher, region=region,
                   status="公开通报 · 日期为发布日")
        limit -= 1
        if not limit:
            return


def personnel():
    base = "https://www.12371.cn/special/rsrm/"
    pattern = r'<a href="(?P<url>https://www\.12371\.cn/\d{4}/\d{2}/\d{2}/ARTI\d+\.shtml)"[^>]*>(?P<title>[^<]+)</a>\s*<span>(?P<date>[\d-]+)'
    return list(notices(base,pattern,"共产党员网人事任免","中国"))


def discipline():
    base = "https://www.news.cn/legal/ffu/lzzx/index.html"
    pattern = r'<div class="tit"><a href="(?P<url>/[^"]+/c\.html)"[^>]*>(?P<title>[^<]+)</a></div>(?:(?!<div class="tit">).){0,450}?<div class="time">(?P<date>[\d-]+)'
    return list(notices(base,pattern,"新华网廉政资讯","中国"))


def nominations():
    base = "https://www.whitehouse.gov/presidential-actions/nominations-appointments/"
    pattern = r'<h2[^>]*><a href="(?P<url>https://www\.whitehouse\.gov/presidential-actions/\d{4}/[^"]+)"[^>]*>(?P<title>[^<]+)</a></h2>(?:(?!</li>).){0,2600}?<time datetime="(?P<date>[\d-]+)T'
    return list(notices(base,pattern,"美国白宫提名与任命公告","美国",12))


def integrity_cases():
    base = "https://oig.justice.gov/investigations/criminal_and_civil_cases"
    pattern = r'class="views-field views-field-field-date"><div class="field-content">(?P<date>[A-Z][a-z]+ \d{1,2}, \d{4})</div></div>[^<]*(?:<[^>]+>){2}<a href="(?P<url>/news/press-release/[^"]+)"[^>]*>(?P<title>[^<]+)</a>'
    return list(notices(base,pattern,"美国司法部监察长办公室","美国",20))


def apec_leaders():
    index = fetch(APEC_DECLARATIONS).decode("utf-8")
    pattern = (r'<a\s+href="(?P<url>(?:https://www\.apec\.org)?/meeting-papers/leaders-declarations/20\d{2}/[^"/]+)"[^>]*>'
               r'(?:(?!</a>).){0,3800}?class="eyd-card(?:-featured)?__location">(?P<location>[^<]+)</span>'
               r'(?:(?!</a>).){0,150}?class="eyd-card(?:-featured)?__date">(?P<date>\d{1,2} \w+ 20\d{2})')
    rows = []
    for card in list(re.finditer(pattern, index, re.S))[:3]:
        url = urljoin(APEC_DECLARATIONS, plain(card["url"]))
        page = fetch(url).decode("utf-8")
        title = re.search(r"<h4[^>]*>([^<]*APEC[^<]*Declaration[^<]*)</h4>", page, re.I)
        venue = plain(card["location"])
        lead = re.search(r"We, the Economic Leaders of APEC, (?:gathered|met) in (?P<venue>[^.]{5,110}?),? "
                         r"(?:on|from) (?P<dates>[^.]{5,75})\.", plain(page), re.I)
        if not title or not lead:
            raise ValueError(f"APEC 会议标题或发生日期待核对 {url}")
        dates = re.search(r"([A-Z][a-z]+) (\d{1,2})(?:\s*(?:to|[–-])\s*(\d{1,2}))?, (20\d{2})$", lead["dates"])
        if not dates:
            raise ValueError(f"APEC 会议结束日待核对 {url}")
        month, start_day, end_day, year = dates.groups()
        day = dt.datetime.strptime(f"{month} {end_day or start_day}, {year}", "%B %d, %Y").date()
        published = dt.datetime.strptime(card["date"], "%d %B %Y").date()
        city, _, country = venue.rpartition(", ")
        region = default_rules().aliases.get(country.casefold())
        if day > published or not city or not region:
            raise ValueError(f"APEC 公布日或会址待核对 {url}")
        rows.append(dict(source_url=url, source_id=f"leaders-{year}", title=plain(title[1]),
                         published_at=published.isoformat(), occurred_on=day.isoformat(), publisher="APEC 官方会议档案",
                         entity="APEC 经济领导人会议", region=region, geo="city:深圳" if city=="Shenzhen" and region=="CN" else "",
                         geo_basis="会议档案 · "+venue, summary="会址 "+venue+" · 会议日期 "+lead["dates"],
                         status="会议已举行 · 发生日期为会议最后一天"))
    return rows
