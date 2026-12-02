"""Load sourced enterprise profiles and project their disclosures into the enterprise library."""
import json
from decimal import Decimal

from employment_refresh import employment_coverage, employment_refresh
from institution_rules import default_rules
from rules.institutions.classifier import normalized


def profile_archive(root):
    path = root / "data" / "enterprise_profiles.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def enterprise_profiles(root):
    return profile_archive(root).get("companies", {})


def enterprise_directory(root):
    rules_path = root / "rules" / "enterprise" / "industries.json"
    rules = json.loads(rules_path.read_text(encoding="utf-8")) if rules_path.is_file() else {}
    directory = {**rules, "profiles": enterprise_profiles(root)}
    institutions_path = root / "data" / "research_institutions.json"
    if institutions_path.is_file():
        institutions = json.loads(institutions_path.read_text(encoding="utf-8"))
        if institutions.get("institutions"):
            directory["academia"] = institutions
    topics_path = rules_path.with_name("development_topics.json")
    if topics_path.is_file():
        topics = json.loads(topics_path.read_text(encoding="utf-8"))
        if topics:
            directory["development_topics"] = topics
    from collectors.product_feedback import product_manifest
    products = product_manifest(root)["products"]
    if products:
        directory["products"] = products
    hiring = employment_coverage(employment_refresh(root))
    if hiring:
        directory["employment"] = hiring
    return directory


def enterprise_industry_index(root):
    path = root / "rules" / "enterprise" / "industries.json"
    if not path.is_file():
        return {}
    spec = json.loads(path.read_text(encoding="utf-8"))
    industries = {key: label for sector in spec["sectors"].values()
                  for key, label in sector["industries"].items()}
    index = {}
    for company, profile in enterprise_profiles(root).items():
        industry = industries.get(profile.get("industry"))
        if industry:
            for name in [company, *profile.get("aliases", [])]:
                key = normalized(name)
                # Leave an alias shared by different industries unassigned.
                index[key] = industry if index.get(key, industry) == industry else ""
    return index


def enterprise_disclosures(root):
    archive = profile_archive(root)
    profiles = archive.get("companies", {})
    rules_path = root / "rules" / "enterprise" / "industries.json"
    if not profiles or not rules_path.is_file():
        return {}
    rules = json.loads(rules_path.read_text(encoding="utf-8"))
    industries = {key: name for sector in rules["sectors"].values() for key, name in sector["industries"].items()}
    country_names = default_rules().country_names
    verified_on = archive["verified_on"]
    rows = {"financial_reports": [], "research_directions": [], "public_discussions": []}
    for company, profile in profiles.items():
        common = dict(entity=company, region=country_names[profile["country"]], industry=industries[profile["industry"]],
                      status="企业已披露")
        reports = [(quarter["period"], "quarter", f"{company}-quarter-{quarter['end']}", quarter)
                   for quarter in profile.get("quarterly", [])]
        annual = profile.get("annual")
        if annual:
            reports.append((f"{annual['year']} 年度", "annual", f"{company}-annual-{annual['year']}", annual))
        for label, kind, source_id, report in reports:
            revenue = report.get("revenue", "")
            rows["financial_reports"].append(dict(
                common, source_url=report["source"], source_id=source_id,
                title=f"{company} · {label}{'业绩' if revenue else '报告'}", publisher=f"{company} {'年度' if kind == 'annual' else '季度'}披露",
                published_at=report["published"], observed_at=report.get("verified_on", verified_on), period_label=label,
                period_kind=kind, period_end=report["end"], currency=report.get("currency", ""), revenue=revenue,
                source_topic=report.get("source_topic", ""),
                revenue_evidence=report["evidence"], accounts_receivable=report.get("receivable", "")))
        for valuation in profile.get("valuations", []):
            kind, as_of = valuation["kind"], valuation["as_of"]
            market_cap = kind == "market_cap"
            label = "收盘市值估算" if market_cap else "投后估值" if kind == "post_money" else "融资估值"
            amount = valuation.get("amount")
            evidence = valuation["evidence"]
            if market_cap and "shares" in valuation:
                amount = format(Decimal(valuation["close"]) * valuation["shares"], "f")
                evidence = (f"{valuation['ticker']} 收盘价 {valuation['close']} {valuation['currency']} × "
                            f"{valuation['share_date']} 股本 {valuation['shares']:,} 股。{evidence}")
            rows["financial_reports"].append(dict(
                common, source_url=valuation["source"], source_id=f"{company}-equity-{kind}-{as_of}",
                title=f"{company} · {label}", publisher=f"{company} 市值与估值资料",
                published_at=as_of, observed_at=valuation.get("verified_on", verified_on), period_end=as_of,
                currency=valuation["currency"], equity_value=amount, valuation_kind=kind,
                valuation_qualifier=valuation.get("qualifier", ""), summary=evidence,
                valuation_sources=json.dumps(valuation.get("sources", []), ensure_ascii=False),
                source_topic="上市市值快照" if market_cap else "融资估值披露"))
        for fact in profile.get("research", []):
            rows["research_directions"].append(dict(
                common, source_url=fact["source"], source_id=f"{company}-{fact['id']}", title=fact["title"],
                summary=fact["summary"], publisher=fact.get("publisher") or f"{company} 官方披露",
                source_topic=fact.get("source_topic", "年报研发披露"),
                published_at=fact["published"], observed_at=fact.get("verified_on", verified_on),
                status=fact.get("status", common["status"])))
        for article in profile.get("media", []):
            rows["public_discussions"].append(dict(
                common, source_url=article["source"], source_id=f"{company}-{article['id']}", title=article["title"],
                summary=article["summary"], publisher=article["publisher"], source_topic="公开媒体报道", status="媒体报道",
                published_at=article["published"], observed_at=article.get("verified_on", verified_on)))
    return rows
