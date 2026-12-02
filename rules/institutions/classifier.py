"""Offline classification of public policy and enterprise records."""
import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path


DATA = Path(__file__).parent
PARTITIONS = ("domestic", "international", "unresolved")


def normalized(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


class InstitutionRules:
    def __init__(self, directory=DATA):
        raw = (directory / "rules.json").read_bytes()
        countries = (directory / "countries.json").read_bytes()
        verification = (directory / "policy_verification.json").read_bytes()
        enterprise_path = directory.parent / "enterprise" / "institution_records.json"
        enterprise_raw = enterprise_path.read_bytes() if enterprise_path.is_file() else b""
        industries_path = enterprise_path.with_name("industries.json")
        industries_raw = industries_path.read_bytes() if industries_path.is_file() else b"{}"
        self.digest = hashlib.sha256(raw + countries + verification + enterprise_raw + industries_raw
                                     + Path(__file__).read_bytes()).hexdigest()
        spec = json.loads(raw)
        enterprise = json.loads(enterprise_raw) if enterprise_raw else spec
        policy = json.loads(verification)
        self.version = spec["rule_version"]
        self.enterprise_industries = {label for sector in json.loads(industries_raw).get("sectors", {}).values()
                                      for label in sector["industries"].values()}
        self.domestic = set(spec["domestic_codes"])
        self.job_countries = set(enterprise["job_source_countries"])
        self.nationwide = {k:re.compile(v) for k,v in spec["nationwide_policy_scope"].items()}
        geography = spec["geographic_verification"]
        self.local_places = {name: code for code, name in geography["provinces"].items()}
        self.local_places.update({name+"市": "city:"+name for name in geography["cities"].split()})
        self.geo_patterns = {key: re.compile(geography[key]) for key in
                             ("national_law", "nationwide_action", "central_issuer", "central_event")}
        locations = "|".join(map(re.escape, self.local_places))
        self.geo_patterns["local_action"] = re.compile(geography["local_action"].replace("{places}", locations))
        self.geo_patterns.update({key: re.compile(pattern.replace("{places}", locations).replace("{locations}", locations))
                                  for key, pattern in policy["geography"].items()})
        self.local_place_names = re.compile(locations)
        self.fomc_decision = re.compile(spec["fomc_decision_excerpt"],re.I)
        self.policy_action_negation = re.compile(spec["policy_action_negation"],re.I)
        self.country_names = {}
        self.aliases = {}
        for code, names in json.loads(countries).items():
            names = spec["country_aliases"].get(code, []) + names
            self.country_names[code] = names[0]
            for token in [code, *names]:
                self.aliases[normalized(token)] = code
        self.work_locations = {k: re.compile(p, re.I) for k, p in enterprise["work_locations"].items()}
        self.subjects = [(k, re.compile(v["pattern"], re.I), v["region"])
                         for k, v in enterprise["discussion_entities"].items()]
        self.catalog_economy = re.compile(spec["catalog_economy"])
        self.topics = {key: [(label, re.compile(pattern,re.I)) for label,pattern in spec[key].items()]
                       for key in ("orientation","policy_actions","event_types","case_stages")}
        self.orientation_summary_topics = set(spec.get("orientation_summary_topics", ()))
        self.orientation_aliases = spec.get("orientation_aliases", {})
        self.policy_focus = spec["policy_focus"]
        self.policy_topic_groups = policy["groups"]
        self.policy_catalog_topics = {label: set(subjects) for label, subjects in policy["catalog_topics"].items()}
        self.policy_industry_titles = [(label, re.compile(pattern, re.I))
                                       for label, pattern in policy["industry_title"].items()]
        self.policy_industry_catalog = {subject: label for label, subjects in policy["industry_catalog"].items()
                                        for subject in subjects}
        self.policy_sectors = policy["sector_groups"]
        self.policy_sector_titles = {name: re.compile(group["title"], re.I) for name, group in self.policy_sectors.items()}
        self.policy_sector_catalog = {subject: name for name, group in self.policy_sectors.items() for subject in group["catalog"]}
        self.policy_sector_industry = {industry: name for name, group in self.policy_sectors.items() for industry in group["industries"]}
        self.cross_sector_industries = set(policy["cross_sector_industries"])
        orientation_rules = {label for label, _ in self.topics["orientation"]}
        if set(self.orientation_aliases) - orientation_rules:
            raise ValueError("政策主题别名包含未知匹配规则")
        orientation_labels = {self.orientation_aliases.get(label, label) for label in orientation_rules}
        for focus in self.policy_focus.values():
            if set(focus["topics"]) - orientation_labels:
                raise ValueError(f"{focus['label']}专题包含未知政策主题")
        for key, groups in self.policy_topic_groups.items():
            labels = [label for members in groups.values() for label in members]
            allowed = orientation_labels if key == "orientation" else {label for label, _ in self.topics[key]}
            if len(labels) != len(set(labels)) or set(labels) - allowed:
                raise ValueError(f"{key} 包含未知或重复分组标签")
        if set(self.policy_catalog_topics) - orientation_rules:
            raise ValueError("目录主题映射包含未知政策主题")
        self.rules = {}
        for field in ("industry", "category"):
            ids = set()
            rules = []
            for item in spec[field] + (enterprise[field] if enterprise_raw else []):
                if item["id"] in ids:
                    raise ValueError(f"Duplicate {field} rule ID: {item['id']}")
                ids.add(item["id"])
                rules.append((item, {key: re.compile(pattern, re.I) for key, pattern in item["when"].items()}))
            self.rules[field] = rules

    def discussion_entity(self, title, allowed):
        return next(((name, region) for name, pattern, region in self.subjects
                     if name in allowed and pattern.search(title)), None)

    def geography(self, table, row):
        result, matches = [], []

        def add(code, rule, evidence):
            if code in self.country_names and code not in result:
                result.append(code)
                matches.append({"rule": rule, "evidence": evidence})

        if table == "job_postings":
            location = row.get("location", "")
            for code, pattern in self.work_locations.items():
                hit = pattern.search(location)
                if hit:
                    add(code, "location."+code, hit[0])
            for token in re.split(r"[、，,/;；|]", location):
                if len(token.strip()) > 2:
                    add(self.aliases.get(normalized(token)), "location.name", token.strip())
        if not result:
            for token in re.split(r"[、，,;/；|]", row.get("region", "")):
                add(self.aliases.get(normalized(token)), "region.name", token.strip())
        for token in row.get("geo", "").split("|"):
            add(token.split("-")[0], "geo.code", token)
        return result, matches

    def verify_policy_geography(self, table, row, countries):
        direct = [token for token in row.get("geo", "").split("|") if token]
        if direct or countries != ["CN"] or table not in ("economic_policies", "political_events"):
            return direct, "", []
        title = row.get("title", "")
        if table == "economic_policies":
            for rule in ("nationwide_action", "national_law", "national_scope"):
                hit = self.geo_patterns[rule].search(title)
                if hit and not re.search(r"(?:不|不再|不得|停止)$", title[:hit.start()]):
                    return ["CN"], "", [{"rule": "geo."+rule, "evidence": "公文标题 · "+hit[0]}]
            if row.get("scope") in self.local_places:
                scope = row["scope"]
                return [self.local_places[scope]], "", [{"rule": "geo.disclosed_scope", "evidence": "披露的适用范围 · "+scope}]
            for rule in ("regional_list", "regional_plan", "local_action"):
                local = list(self.geo_patterns[rule].finditer(title))
                if local:
                    places = [self.local_places[name] for hit in local for name in self.local_place_names.findall(hit[1])]
                    return list(dict.fromkeys(places)), "", [
                        {"rule": "geo."+rule, "evidence": "公文标题 · "+hit[0]} for hit in local]
            for field, caption in (("entity", "发文主体"), ("publisher", "发布来源")):
                hit = self.geo_patterns["central_issuer"].search(row.get(field, ""))
                if hit:
                    return [], "中央发文", [{"rule": "geo.central_issuer", "evidence": caption+" · "+hit[0].strip()}]
        else:
            hit = self.geo_patterns["central_event"].search(title)
            if hit:
                return [], "中央层级", [{"rule": "geo.central_event", "evidence": "事件标题 · "+hit[0]}]
        return [], "", []

    def verify_policy_industry(self, fields):
        for label, pattern in self.policy_industry_titles:
            hit = pattern.search(fields.get("title", ""))
            if hit:
                return label, {"rule": "industry.verified_title", "evidence": "标题 · "+hit[0]}
        subject = fields["catalog_subject"]
        label = self.policy_industry_catalog.get(subject)
        return (label, {"rule": "industry.verified_catalog", "evidence": "目录主题 · "+subject}) if label else (None, None)

    def classify_policy_sector(self, fields):
        hits = [(name, pattern.search(fields.get("title", ""))) for name, pattern in self.policy_sector_titles.items()]
        titles = {name: hit[0] for name, hit in hits if hit}
        if titles:
            sector = next(iter(titles)) if len(titles) == 1 else "跨产业"
            return sector, {"rule": "sector.title", "evidence": " · ".join(titles.values())}
        subject = fields["catalog_subject"]
        if subject in self.policy_sector_catalog:
            return self.policy_sector_catalog[subject], {"rule": "sector.catalog", "evidence": subject}
        industry = fields["industry"]
        if industry in self.policy_sector_industry:
            return self.policy_sector_industry[industry], {"rule": "sector.industry", "evidence": industry}
        if industry in self.cross_sector_industries:
            return "跨产业", {"rule": "sector.cross", "evidence": industry}
        return "归属待核验", None

    def classify(self, table, row):
        countries, matches = self.geography(table, row)
        partition = "unresolved"
        if countries:
            partition = "domestic" if self.domestic.issuperset(countries) else "international"
        places, jurisdiction, geographic_matches = self.verify_policy_geography(table, row, countries)
        matches.extend(geographic_matches)
        fields = dict(row, partition=partition, catalog_subject=row.get("source_topic","").split("\\")[-1])
        labels = {}
        for key, fallback in (("industry", "产业待核验"), ("category", "待核验")):
            labels[key] = fallback
            if key == "industry" and table not in ("economic_policies", "political_events") and fields.get("industry") in self.enterprise_industries:
                labels[key] = fields[key]
                matches.append({"rule": "industry.enterprise_directory", "evidence": labels[key]})
                continue
            for rule, patterns in self.rules[key]:
                if table not in rule["tables"]:
                    continue
                hits = [pattern.search(str(fields.get(field) or "")) for field, pattern in patterns.items()]
                if all(hits):
                    labels[key] = rule["label"]
                    matches.append({"rule": key+"."+rule["id"],
                                    "evidence": " · ".join(h[0] for h in hits) or table})
                    break
            if key == "industry" and labels[key] == fallback and table == "economic_policies":
                label, evidence = self.verify_policy_industry(fields)
                if label:
                    labels[key] = label
                    matches.append(evidence)
            fields[key] = labels[key]
        if table == "economic_policies":
            labels["sector"], evidence = self.classify_policy_sector(fields)
            if evidence:
                matches.append(evidence)
        for key in self.topics:
            labels[key] = []
            if table != ("economic_policies" if key in ("orientation","policy_actions") else "political_events"):
                continue
            subject = row.get("title","")
            if key == "event_types" and row.get("entity")=="美国总统" and row.get("document_no"):
                subject += " · 行政令"
            for label, pattern in self.topics[key]:
                hit = next((m for m in pattern.finditer(subject) if key!="policy_actions"
                            or not self.policy_action_negation.search(subject[:m.start()])), None)
                source_field = "标题"
                if not hit and key=="policy_actions" and row.get("publisher")=="美联储":
                    hit = pattern.search(row.get("decision_excerpt",""))
                    source_field = "声明决策原句"
                if not hit and key=="orientation":
                    hit = pattern.search(fields["catalog_subject"])
                    source_field = "目录主题"
                if not hit and key=="orientation" and label in self.orientation_summary_topics:
                    hit = pattern.search(row.get("summary",""))
                    source_field = "收录摘要"
                if hit:
                    labels[key].append(label)
                    matches.append({"rule":key+"."+label, "evidence":source_field+" · "+hit[0]})
                    if key=="case_stages":
                        break
                elif key == "orientation" and fields["catalog_subject"] in self.policy_catalog_topics.get(label, ()):
                    labels[key].append(label)
                    matches.append({"rule": "orientation.catalog."+label, "evidence": "目录主题 · "+fields["catalog_subject"]})
        labels["orientation"] = list(dict.fromkeys(self.orientation_aliases.get(label, label) for label in labels["orientation"]))
        return dict(rule_version=self.version, partition=partition, countries=countries, places=places,
                    jurisdiction=jurisdiction, matches=matches, **labels)


@lru_cache(maxsize=1)
def default_rules():
    return InstitutionRules()
