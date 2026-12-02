"""Bounded snapshots of the same public job searches exposed by employer websites."""
import datetime as dt
import html
import json
import re
from functools import partial
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from collectors.public_institutions import fetch, plain
from employment_refresh import employment_disclosures, employment_refresh
from institution_rules import default_rules


PAGE_SIZE = 10
CHINA_TZ = dt.timezone(dt.timedelta(hours=8))
MEITUAN = "https://zhaopin.meituan.com"
JD = "https://zhaopin.jd.com"
XIAOMI = "https://hr.xiaomi.com"
DEEPSEEK = "https://talent.deepseek.com/"


def deepseek():
    page = fetch(DEEPSEEK).decode("utf-8")
    script = re.search(r'<script\b[^>]*src="(/static/main\.[^"/]+\.js)"', page)
    if not script:
        raise ValueError("深度求索招聘页未提供职位数据入口")
    code = fetch(urljoin(DEEPSEEK, script[1])).decode("utf-8")
    return deepseek_jobs(code)


def deepseek_jobs(code):
    match = re.search(r"""JSON\.parse\('(\{"crawledAt":(?:\\.|[^'\\])*?)'\)""", code)
    if not match:
        raise ValueError("深度求索招聘页未提供公开职位清单")
    # Vite embeds the public feed as a quoted JavaScript string. Decode the
    # escapes as data, without executing the site bundle.
    def unescape(escape):
        value = escape[1]
        if len(value) > 1:
            return chr(int(value[1:], 16))
        return value

    payload = json.loads(re.sub(r"""\\(x[\da-fA-F]{2}|u[\da-fA-F]{4}|['"\\/])""", unescape, match[1]))
    jobs = payload["jobs"]
    listed = {job["id"] for job in jobs}
    if len(jobs) != payload["total"] or len(jobs) != len(listed):
        raise ValueError("深度求索招聘清单不完整")
    rows = []
    for job in jobs:
        url = payload["sourceUrl"].rstrip("/") + "/job/" + job["id"]
        if urlsplit(url).hostname != "app.mokahr.com":
            raise ValueError("深度求索职位来源变更")
        description = plain(html.unescape(job.get("descriptionHtml") or ""))
        if not job["locations"]:
            continue
        rows.append(dict(source_url=url, source_id=job["id"], entity="深度求索", publisher="深度求索 招聘",
                         region="中国", category="招聘岗位", source_topic=job["functionName"], title=job["title"],
                         location="、".join(job["locations"]), summary=description[:700], status="公开职位快照",
                         source_refs="官网职位清单更新时间 " + payload["crawledAt"][:10]))
    return rows, listed


def read_public_json(url, data=None, content_type=None):
    headers = {"Content-Type": content_type} if content_type else None
    return json.loads(fetch(url, data=data, headers=headers, follow_redirects=False))


def meituan(keyword):
    params = dict(page={"pageNo": 1, "pageSize": PAGE_SIZE}, jobShareType="1", keywords=keyword,
                  cityList=[], department=[], jfJgList=[], jobType=[], typeCode=[], specialCode=[])
    payload = read_public_json(MEITUAN + "/api/official/job/getJobList", json.dumps(params).encode(), "application/json")
    if payload["status"] != 1 or payload["data"]["page"]["pageNo"] != 1:
        raise ValueError(f"美团公开岗位列表不可用：{keyword}")
    for row in payload["data"]["list"]:
        if row["jobStatus"] != "000":
            continue
        ident = row["jobUnionId"]
        url = MEITUAN + "/web/position/detail?" + urlencode({"jobUnionId": ident})
        updated = row.get("refreshTime")
        published = row.get("firstPostTime")
        yield dict(source_id=ident, source_url=url, title=row["name"],
                   places=[c["name"] for c in row.get("cityList", [])],
                   published_at=dt.datetime.fromtimestamp(int(published)/1000, CHINA_TZ).date().isoformat() if published else "",
                   updated_on=dt.datetime.fromtimestamp(int(updated)/1000, CHINA_TZ).date().isoformat() if updated else "",
                   summary=row.get("jobDuty"), skills=row.get("jobRequirement"))


def xiaomi(keyword):
    params = dict(keyword=keyword, cityZhNames="", pageNum=1, pageSize=PAGE_SIZE)
    payload = read_public_json(XIAOMI + "/website/api/agent/searchJobPage?" + urlencode(params))
    if payload["code"] != 0 or payload["data"]["pageNum"] != 1:
        raise ValueError(f"小米公开岗位列表不可用：{keyword}")
    for row in payload["data"]["list"]:
        yield dict(source_id=str(row["jobPostId"]), source_url=row["url"], title=row["title"],
                   places=row.get("cityZhNames") or [], published_at=row.get("publishTime") or "",
                   summary=row.get("description"), skills=row.get("requirement"))


def jd(keyword):
    params = dict(pageIndex=1, pageSize=PAGE_SIZE, workCityJson="[]", jobTypeJson="[]",
                  depTypeJson="[]", jobSearch=keyword)
    payload = read_public_json(JD + "/web/job/job_list", urlencode(params).encode(), "application/x-www-form-urlencoded")
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, list):
        raise ValueError(f"京东公开岗位列表不可用：{keyword}")
    for row in payload:
        ident = str(row["requirementId"])
        yield dict(source_id=ident, source_url=JD + "/web/job/job_info_list/3",
                   title=row["positionNameOpen"] or row["positionName"],
                   places=re.split(r"[、，,；;|]", row.get("workCity") or ""),
                   published_at=row.get("formatPublishTime") or "", summary=row.get("workContent"),
                   skills=row.get("qualification"), source_refs=f"在官网按岗位名称搜索 · 职位编号 {ident}")


def sample(company, read, keywords, known):
    rules = default_rules()
    jobs = {}
    for keyword in keywords:
        for row in read(keyword):
            ident = row["source_id"]
            locations = [place for place in dict.fromkeys(p.strip() for p in row.pop("places") if p)
                         if rules.geography("job_postings", {"location": place})[0] == ["CN"]
                         or rules.local_places.get(place) or rules.local_places.get(place + "市")]
            if not locations or ident in jobs:
                continue
            prior = known.get(ident)
            if prior:
                row.update(source_url=prior["source_url"], source_id=prior["source_id"])
            jobs[ident] = dict(row, entity=company, publisher=company + " 官方招聘", region="中国",
                               location="、".join(locations), category="招聘岗位", status="公开职位快照",
                               source_topic="官网岗位采样 · " + keyword)
    return list(jobs.values())


def sources(root, *, today=None):
    day = today if today is not None else dt.datetime.now(dt.timezone.utc).date()
    prior = employment_disclosures(employment_refresh(root)).get("job_postings", [])
    settings = (("美团", meituan, ("物流", "零售", "商家", "客服", "产品经理", "财务")),
                ("小米", xiaomi, ("零售", "供应链", "家电", "手机", "汽车", "芯片", "影像", "操作系统", "端侧", "物联网")),
                ("京东", jd, ("物流", "运营", "采购", "财务", "客服", "产品")))
    for company, read, keywords in settings:
        known = {}
        for row in prior:
            if row["entity"] != company:
                continue
            url = urlsplit(row["source_url"])
            if company == "美团" and url.hostname == "zhaopin.meituan.com":
                native_id = parse_qs(url.query).get("jobUnionId", [""])[0]
            elif company == "小米" and url.hostname == "xiaomi.jobs.f.mioffice.cn" and url.path.endswith("/detail"):
                native_id = url.path.split("/")[-2]
            else:
                continue
            if native_id:
                known[native_id] = row
        keyword = keywords[day.toordinal() % len(keywords)]
        yield f"{company} 官网岗位采样 · {keyword}", partial(sample, company, read, (keyword,), known)
