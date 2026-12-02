"""Import the April 2025 employment research from its original OOXML files."""
import datetime as dt
import hashlib
import json
import posixpath
import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from domain_libraries import canonical_url, domain_snapshot, save_row
from institution_rules import PARTITIONS, default_rules
from database_paths import database_path

FILES = ("国企、公务员、研究所25届秋招信息.xlsx", "民企、海外25届秋招信息.xlsx",
         "（计算机）民企、海外就职25届秋招信息.xlsx", "关于AI就业方向调查报告.docx")
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
COHORT = "2025年4月就业调研"


def sheet_rows(path):
    with ZipFile(path) as book:
        strings = ["".join(t.text or "" for t in item.iter(X+"t")) for item in
                   ET.fromstring(book.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in book.namelist() else []
        rels = {i.get("Id"): i.get("Target") for i in ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))}
        for sheet in ET.fromstring(book.read("xl/workbook.xml")).iter(X+"sheet"):
            target = rels[sheet.get(R+"id")]
            name = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            page = ET.fromstring(book.read(name))
            relname = posixpath.join(posixpath.dirname(name), "_rels", posixpath.basename(name)+".rels")
            links = {i.get("Id"): i.get("Target") for i in ET.fromstring(book.read(relname))} if relname in book.namelist() else {}
            cells, urls = {}, {}
            for c in page.iter(X+"c"):
                val = c.findtext(X+"v", "")
                if c.get("t") == "s" and val:
                    val = strings[int(val)]
                elif c.get("t") == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter(X+"t"))
                if val.strip():
                    cells[c.get("r")] = val.strip()
            for link in page.iter(X+"hyperlink"):
                dest = links.get(link.get(R+"id"))
                if dest:
                    urls[link.get("ref")] = dest
            # Only propagate an actual vertical merge. Some separator rows span all 16,384 columns.
            for merge in page.iter(X+"mergeCell"):
                match = re.fullmatch(r"([A-M])(\d+):\1(\d+)", merge.get("ref"))
                if match:
                    col, first, last = match.groups()
                    for row in range(int(first)+1, int(last)+1):
                        ref, anchor = f"{col}{row}", col+first
                        if anchor in cells:
                            cells[ref] = cells[anchor]
                        if anchor in urls:
                            urls[ref] = urls[anchor]
            for row in page.iter(X+"row"):
                n = row.get("r")
                if n == "1" or not any(c.find(X+"v") is not None or c.find(X+"is") is not None for c in row.findall(X+"c")):
                    continue
                values = {col: cells.get(col+n, "") for col in "ABCDEFGHIJKLM"}
                if any(values.values()):
                    yield sheet.get("name"), int(n), values, {col: urls.get(col+n, "") for col in "BK"}


def report_rows(path):
    with ZipFile(path) as doc:
        body = ET.fromstring(doc.read("word/document.xml")).find(W+"body")
    def words(element):
        return "".join(t.text or "" for t in element.iter(W+"t")).strip()
    paragraphs = [words(p) for p in body.findall(W+"p")]
    table = body.find(W+"tbl")
    header, *data = [[words(c) for c in r.findall(W+"tc")] for r in table.findall(W+"tr")]
    if header != ["企业", "2024.12 开发岗位", "2024.12 AI岗位", "2025.3 开发岗位", "2025.3 AI岗位"] or not any(
            "每20条" in p for p in paragraphs):
        raise ValueError("调查表口径发生变化")
    surveys = []
    for n, (entity, *values) in enumerate(data, 2):
        for month, dev, ai in (("2024-12", *values[:2]), ("2025-03", *values[2:])):
            if int(dev) + int(ai) != 20:
                raise ValueError(f"{entity} 样本数不符")
            surveys.append((entity, month, int(dev), int(ai), 20, f"{path.name} · 表1 第{n}行"))
    roles = []
    for n, p in enumerate(paragraphs[:paragraphs.index("关于就业岗位调研")], 1):
        m = re.fullmatch(r"([^：]+)：(.+?)（[^（）]+）", p)
        if m:
            roles.append((n, m[1], m[2]))
    return roles, surveys, paragraphs[paragraphs.index("岗位需求分析"):]


def web_url(*candidates):
    for url in candidates:
        if re.match(r"^[\w.-]+\.(?:com|cn)/", url, re.I):
            url = "https://" + url
        if re.match(r"^https?://[^\s]+$", url, re.I):
            return canonical_url(url)
    return ""


def historical_region(location):
    rules = default_rules()
    codes, _ = rules.geography("job_postings", {"location": location})
    return "、".join(rules.country_names[c] for c in codes) or "待核验"


def import_employment(root):
    for name in FILES:
        if not (root / name).is_file():
            raise FileNotFoundError(name)
    grouped = {}
    refs = defaultdict(list)
    observations = []
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for name in FILES[:3]:
        for sheet, n, v, links in sheet_rows(root/name):
            ref = f"{name} · {sheet} 第{n}行"
            entity, role, specialty = v["A"], v["F"], v["G"]
            title = " · ".join(dict.fromkeys(x for x in (role, specialty) if x))
            link = web_url(links["K"], v["K"])
            org_link = web_url(links["B"], v["B"])
            region = historical_region(v["L"])
            eligible = bool(entity and title and title not in ("无", "暂无", "/", "暂无信息"))
            raw = dict(v, job_link=link, company_link=org_link)
            key = ""
            if eligible:
                # Campuses often reuse a landing page for many specialisms and cities.
                job_detail = re.search(r"[?&](?:jobid|postid|jobadid|id)=|/(?:position|job|jobs)/[\w-]+/detail|#/job/", link, re.I)
                identity = [entity, title, link or org_link, "" if job_detail else v["L"], v["I"][:100] if not link else ""]
                key = hashlib.sha256("\n".join(re.sub(r"\s+", "", x).casefold() for x in identity).encode()).hexdigest()
                row = dict(entity=entity, title=title, publisher="秋招信息汇总", region=region, category=v["E"],
                           location=v["L"], source_url=link or org_link, source_id=key, summary=v["I"], skills=v["J"],
                           cohort=COHORT, status="历史样本", observed_at=stamp)
                grouped.setdefault(key, row)
                refs[key].append(ref)
            observations.append((ref, key, json.dumps(raw, ensure_ascii=False)))
    roles, surveys, analysis = report_rows(root/FILES[3])
    for n, entity, title in roles:
        key = f"报告-{entity}-{title}"
        grouped[key] = dict(entity=entity, title=title, region="待核验", publisher="个人就业调查报告",
                            source_id=key, status="历史自述", cohort=COHORT, category="实习岗位", observed_at=stamp)
        refs[key].append(f"{FILES[3]} · 第{n}段")
    domain_snapshot(root, "enterprise")
    with closing(sqlite3.connect(database_path(root, "enterprise"), timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS employment_source_rows(ref TEXT PRIMARY KEY, role_id TEXT, fields TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS employment_surveys(entity TEXT,month TEXT,dev_count INTEGER,ai_count INTEGER,sample_size INTEGER,source_ref TEXT,PRIMARY KEY(entity,month))")
        conn.execute("CREATE TABLE IF NOT EXISTS employment_report_notes(source TEXT PRIMARY KEY, notes TEXT)")
        conn.row_factory = sqlite3.Row
        for part in PARTITIONS:
            conn.execute(f"DELETE FROM job_postings_{part} WHERE cohort=?", (COHORT,))
        conn.execute("DELETE FROM employment_source_rows")
        conn.execute("DELETE FROM employment_surveys")
        for key, r in grouped.items():
            save_row(conn, "job_postings", dict(r, source_refs="\n".join(refs[key])))
        conn.executemany("INSERT INTO employment_source_rows VALUES(?,?,?)", observations)
        conn.executemany("INSERT INTO employment_surveys VALUES(?,?,?,?,?,?)", surveys)
        conn.execute("INSERT OR REPLACE INTO employment_report_notes VALUES(?,?)", (FILES[3], "\n".join(analysis)))
    print(f"原表有效内容行 {len(observations)}，对应岗位行 {sum(bool(r[1]) for r in observations)}，"
          f"去重后历史岗位 {len(grouped)}（含报告自述 {len(roles)}），企业月份样本 {len(surveys)}")


if __name__ == "__main__":
    import_employment(Path(__file__).resolve().parents[1])
