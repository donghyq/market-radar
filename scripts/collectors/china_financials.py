"""Read the public CNINFO company snapshot, preserving its million-yuan precision."""
import calendar
import json
import re
from datetime import date
from decimal import Decimal
from functools import partial
from urllib.parse import urlencode

from collectors.public_institutions import fetch


def cumulative_revenues(items, company, code, as_of):
    rows = []
    for item in items:
        if item["SECCODE"] != code:
            raise ValueError(f"巨潮证券代码与档案不一致：{code}")
        year = int(item["yr"])
        if year < as_of.year - 2:
            continue
        for quarter in range(1, 5):
            month = quarter * 3
            end = date(year, month, calendar.monthrange(year, month)[1])
            current = item.get(f"Q{quarter}")
            previous = 0 if quarter == 1 else item.get(f"Q{quarter-1}")
            if end > as_of or current is None or previous is None:
                continue
            amount = Decimal(str(current)) - Decimal(str(previous))
            if not amount.is_finite() or amount < 0:
                continue
            label = f"{year} Q{quarter}"
            evidence = ("上市公司概览合并营业收入，来源精度为百万元。"
                        + (f"本期累计 {current} − 上期累计 {previous} 百万元。" if quarter > 1 else "一季度累计值。"))
            rows.append(dict(entity=company, region="中国", publisher="巨潮资讯网",
                             source_url=f"https://www.cninfo.com.cn/new/snapshot/companyDetailCn?code={code}",
                             source_id=f"cninfo-{code}-{end}", title=f"{company} · {label}业绩", period_kind="quarter",
                             period_label=label, period_end=end.isoformat(), currency="CNY", revenue=str(amount * 10**6),
                             revenue_evidence=evidence, status="上市公司概览汇总", source_topic="合并营收快照"))
    return rows


def financial_reports(company, code, *, read=fetch):
    base = "https://www.cninfo.com.cn/data/yellowpages/"

    def read_jsonp(path, **params):
        query = urlencode(dict(scode=code, type=1, jsonpCallback="radar", **params))
        payload = read(base + path + "?" + query).decode("utf-8").strip()
        match = re.fullmatch(r"radar\((\{.*\})\)\s*;?", payload, re.S)
        if not match:
            raise ValueError(f"巨潮未返回公开概览数据：{code}")
        return json.loads(match[1])

    identity = read_jsonp("getIndexData")["codeInfo"]
    if identity["SECCODE"] != code:
        raise ValueError(f"巨潮证券代码与档案不一致：{code}")
    payload = read_jsonp("singleStockData", sign=identity["F003N"], mergerMark="incomeData")
    return cumulative_revenues(payload["incomeData"], company, code, date.today())


def sources(root, profiles):
    path = root / "rules" / "enterprise" / "quarterly_sources.json"
    if not path.is_file():
        return ()
    companies = json.loads(path.read_text(encoding="utf-8"))["cninfo_companies"]
    work = []
    for company in companies:
        code = profiles.get(company, {}).get("listing", {}).get("code", "")
        if not re.fullmatch(r"\d{6}", code):
            raise ValueError(f"巨潮采集配置缺少已核实的上市证券代码：{company}")
        work.append((company + " 巨潮合并营收", partial(financial_reports, company, code)))
    return work
