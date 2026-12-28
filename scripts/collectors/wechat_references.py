"""Optional same-headline publication links. Never substitute them for WeChat text."""
from datetime import datetime
from html import unescape
import json
import re

from collectors.wechat_quality import assessment, select_excerpt
from signal_time import MARKET_TIMEZONE, source_day, source_time


SITES = {
    "AI前线": ("InfoQ", r"https://www\.infoq\.cn/article/[A-Za-z0-9_-]{8,64}", " - InfoQ"),
    "爱范儿": ("爱范儿", r"https://www\.ifanr\.com/\d{6,10}", " | 爱范儿"),
}


def normalize(text):
    return "".join(unescape(text).split())


def verify(row, url, page):
    """Check the publisher's own dated page, independently of snippets from search results."""
    account = row.get("author_or_app")
    if account not in SITES or row.get("channel") != "微信公众号" or row.get("content"):
        return "ineligible"
    name, pattern, suffix = SITES[account]
    if not re.fullmatch(pattern, url):
        return "wrong_site"
    titles = re.findall(r"<title\b[^>]*>([^<]*)</title>", page, re.I)
    if len(titles) != 1 or normalize(titles[0].removesuffix(suffix)) != normalize(row["title"]):
        return "title_mismatch"
    if name == "InfoQ":
        dates = re.findall(r'<ul class="read-time"[^>]*>\s*<li[^>]*>(20\d\d-\d\d-\d\d)<', page)
    else:
        dates = re.findall(r'<meta property="article:published_time" content="([^"]+)"', page)
    if len(dates) != 1 or not source_day(dates[0]) or source_day(dates[0]) != source_day(row["source_published_at"]):
        return "date_mismatch"
    articles = re.findall(r"<article\b[^>]*>(.*?)</article>", page, re.S | re.I)
    if len(articles) != 1:
        return "invalid_body"
    for check in (url, None):
        text, _ = select_excerpt(articles[0], row["title"], "", author_url=check)
        if text and not assessment(row["title"], text, url, excerpt=True)[0]:
            return "verified"
    return "insufficient_detail"


def same_article(row, reference):
    """A third-party copy is a separate link, even with the exact original and minute."""
    if (not reference or row.get("author_or_app") != reference["account"]
            or not re.fullmatch(r"https://www\.xinfinite\.net/t/topic/[1-9]\d{0,8}", reference["url"])
            or row["source_url"] != reference["source_url"]):
        return False
    # Discourse renders the corner brackets in original titles as lenticular brackets.
    headline = normalize(reference["title"]).replace("〖", "【").replace("〗", "】")
    stamp, precision = source_time(row.get("source_published_at"))
    return (precision == "timestamp" and headline == normalize(row["title"])
            and datetime.fromisoformat(stamp).astimezone(MARKET_TIMEZONE).strftime("%Y-%m-%d %H:%M")
            == reference["minute"])


def attach(root, signals):
    path = root / "data/wechat_references.json"
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    by_id = {item["id"]: item for item in data["references"]}
    copies = {item["source_url"]: item for item in data.get("reprints", [])}
    for row in signals:
        match = by_id.get(row["id"])
        if (row.get("channel") != "微信公众号" or row.get("content")
                or row.get("published_time_source") != "wechat_archive_pubdate"):
            continue
        copy = copies.get(row["source_url"])
        if same_article(row, copy):
            row["reprint_url"] = copy["url"]
        if not match:
            continue
        site = SITES.get(row.get("author_or_app"))
        if (site and re.fullmatch(site[1], match["url"]) and match["source_url"] == row["source_url"]
                and match["title"] == row["title"] and match["day"] == source_day(row["source_published_at"])):
            row["related_article"] = {"publisher": site[0], "url": match["url"]}
