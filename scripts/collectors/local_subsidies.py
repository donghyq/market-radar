"""Load reviewed city-level small-business subsidy sources."""
import csv
from datetime import date
from urllib.parse import urlsplit

from institution_rules import default_rules


def local_subsidy_rows(root):
    rules = default_rules()
    rows = []
    with (root / "config" / "local_subsidy_policies.csv").open(encoding="utf-8", newline="") as stream:
        for entry in csv.DictReader(stream):
            city = entry.pop("city")
            url = urlsplit(entry["source_url"])
            if url.scheme != "https" or not (url.hostname or "").endswith(".gov.cn"):
                raise ValueError(f"小微企业补贴来源须为政府公开链接 {entry['source_url']}")
            if entry["published_at"]:
                date.fromisoformat(entry["published_at"])
            else:
                date(int(entry["reference_date"]), 1, 1)
            row = dict(entry, region="中国", geo="city:"+city, geo_basis="原文适用范围 · "+entry["scope"],
                       source_topic="地方惠企政策")
            matches = rules.classify("economic_policies", row)["matches"]
            if not city or not any(item["rule"] == "orientation.小微企业补贴" for item in matches):
                raise ValueError(f"缺少城市或可核对的补贴依据 {entry['title']}")
            rows.append(row)
    return rows
