"""Collect published industry instruments from official policy listings."""
import json
import re
from datetime import date
from urllib.parse import urlsplit

from collectors.public_institutions import federal_register, fetch, metadata, plain


def miit_candidates(page, rules):
    path, instruments, subjects, exclude = (re.compile(rules[key], re.I) for key in
                                           ("path", "instruments", "subjects", "exclude"))
    found = {}
    for href, raw_title in re.findall(r'<a\b[^>]*href=[\x22\x27]([^\x22\x27]+)[\x22\x27][^>]*>(.*?)</a>', page, re.S | re.I):
        link = urlsplit(href)
        title = plain(raw_title)
        if link.netloc not in ("", "www.miit.gov.cn", "wap.miit.gov.cn") or not path.fullmatch(link.path):
            continue
        if title:
            found.setdefault(link.path, title)
    if not found:
        raise ValueError("工信部首页未找到政策公文入口")
    return ["https://wap.miit.gov.cn" + key for key, title in found.items()
            if instruments.search(title) and subjects.search(title) and not exclude.search(title)][:rules["limit"]]


def miit(rules):
    page = fetch(rules["index"]).decode("utf-8")
    rows = []
    for url in miit_candidates(page, rules):
        meta, _ = metadata(url)
        title, lead = meta["articletitle"], meta.get("description", "")
        document = re.search(r"[\u4e00-\u9fff]{2,14}〔\d{4}〕\d+\s*号", lead)
        rows.append(dict(source_url=url, title=title, publisher="工业和信息化部", region="中国",
                         published_at=date.fromisoformat(meta["pubdate"][:10]).isoformat(),
                         document_no=document[0].replace(" ", "") if document else "",
                         source_topic="工信部政策文件", summary=lead[:300], status="已发布"))
    return rows


def fcc(rules):
    fields = ("title", "html_url", "document_number", "publication_date", "effective_on", "action", "abstract")
    items = federal_register([("conditions[type][]", "RULE"), ("conditions[agencies][]", rules["agency"])], fields)
    return [dict(source_url=item["html_url"], document_no=item["document_number"], title=item["title"],
                 publisher="美国联邦公报", entity="美国联邦通信委员会", region="美国", geo="US",
                 geo_basis="美国联邦通信委员会的监管管辖层级", published_at=item["publication_date"],
                 effective_on=item.get("effective_on") or "", industry="信息产业与通信", summary=plain(item.get("abstract"))[:300],
                 status="最终规则已公布") for item in items if re.search(rules["action"], item.get("action") or "", re.I)]


def sources(root):
    path = root / "rules" / "institutions" / "collection.json"
    if not path.is_file():
        return ()
    spec = json.loads(path.read_text(encoding="utf-8"))
    return (("工信部产业政策", lambda: miit(spec["miit"])), ("美国 FCC 最终规则", lambda: fcc(spec["fcc"])))
