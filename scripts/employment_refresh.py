"""Replay a verified public recruitment snapshot into the enterprise library."""
import hashlib
import json
from datetime import date

ROLE_STATUS = {
    "公开职位快照": "公开职位快照",
    "官方职位": "职位收录",
    "第三方公开职位快照": "第三方职位快照",
    "第三方公开刊登": "第三方刊登",
}


def employment_refresh(root):
    path = root / "data" / "employment_2026.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def employment_disclosures(snapshot):
    if not snapshot:
        return {}
    year = snapshot["year"]
    observed = date.fromisoformat(snapshot["observed_on"])
    if observed.year != year:
        raise ValueError("就业采集日期与调查年份不一致")
    jobs = []
    for company, target in snapshot["companies"].items():
        for source in target.get("sources", []):
            reported = source.get("published_on", "")
            if reported and not date(year, 1, 1) <= date.fromisoformat(reported) <= observed:
                raise ValueError(f"{company} 的招聘日期超出调查范围")
            for role in source.get("roles", []):
                if isinstance(role, dict):
                    title, locations = role["title"], role["locations"]
                    # Keep the stored identifier when an official listing replaces an earlier source.
                    source_id = role["source_id"]
                else:
                    title, *locations = role if isinstance(role, list) else [role]
                    key = hashlib.sha256(f"{source['url']}\n{title}\n{'/'.join(locations)}".encode()).hexdigest()[:20]
                    source_id = f"employment-{year}-{key}"
                jobs.append(dict(entity=company, publisher=source["publisher"], source_url=source["url"],
                                 source_id=source_id, title=title, category="招聘岗位",
                                 source_topic=f"{year} 就业调研 · {source['kind']}", published_at=reported,
                                 observed_at=observed.isoformat(), location="、".join(locations),
                                 summary=source.get("evidence", ""),
                                 status=ROLE_STATUS.get(source["kind"], "公告收录")))
    return {"job_postings": jobs}


def employment_coverage(snapshot):
    if not snapshot:
        return {}
    targets = []
    for company, target in snapshot["companies"].items():
        targets.append(dict(company=company, aliases=target.get("aliases", []), industry=target.get("industry", ""),
                            country=target.get("country", ""), finding=target.get("finding", ""),
                            sources=[{key:value for key,value in source.items() if key != "roles"} |
                                     {"role_count": len(source.get("roles", []))}
                                     for source in target.get("sources", [])]))
    return {"year": snapshot["year"], "observed_on": snapshot["observed_on"], "targets": targets}
