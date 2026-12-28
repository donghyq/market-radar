#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import csv
import datetime
import hashlib
import json
import pathlib
import re
import shutil

from collab_utils import atomic_text, sync_db_from_jsonl
from domain_libraries import domain_snapshot, technology_snapshot
from enterprise_profiles import enterprise_directory
from evidence.evidence_cache import signal_record
from evidence.record_identity import comment_number
from evidence.user_comments import (
    COMMENT_ARCHIVE, assess_comments, load_comments, load_published_comments,
    restore_comments, restore_published_comments,
)
from evidence_rules import PROFILE_FIELDS, default_rules
from market_heat import build_market_heat
from opportunity_scoring import build_daily_top3_brief, compute_rule_score, evaluate_raw_pool_item, match_market_signals
from persona_and_freshness import enrich_signal_rows
from signal_time import market_today
from hosted_payloads import payload_version, write_payload
from collection_metrics import dashboard_status

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
DASHBOARD_DIR = pathlib.Path(__file__).resolve().with_name("dashboard")
CFG_PATH = DASHBOARD_DIR / "dashboard_config.json"
WP_PATH = DASHBOARD_DIR / "whitepaper_config.json"
TPL_PATH = DASHBOARD_DIR / "template.html"
ASSESSMENT_FIELDS = ("rule_version", "evidence_status", "counts_as_demand", "matches", "is_noise", "noise_reason", "market")
PUBLISHED_COMMENT_ASSET = "market-comments.js"
# Cloudflare Pages 单文件上限 25 MiB：docs/ 下评论载荷超过 COMMENT_CHUNK_MAX_BYTES 就拆成多个分片脚本。
COMMENT_CHUNK_DIR = "data"
COMMENT_CHUNK_PREFIX = "market-comments-part-"
COMMENT_CHUNK_MAX_BYTES = 14 * 1024 * 1024
COMMENT_CHUNK_RESERVE_BYTES = 4096  # 留给分片脚本外层语句与评论统计行的余量



HOSTED_MARKET_ASSET = "data/hosted-market.json"
HOSTED_INSTITUTIONS_ASSET = "data/hosted-institutions.json"
PROJECT_DEEP_DIVES_ASSET = "data/project_deep_dives.json"
FRONTIER_EVENTS_ASSET = "data/frontier_events.json"
PUBLIC_REDUNDANT_FIELDS = ("persona_note", "first_seen", "last_seen", "query_term", "origin_key")


def load_frontier_events(base_dir=BASE_DIR):
    """读取前沿事件快照，旧模型缓存也按本地规则重算。"""
    from frontier_events import fallback_analysis
    path = pathlib.Path(base_dir) / FRONTIER_EVENTS_ASSET
    if not path.is_file():
        return {"items": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"items": []}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    for item in items:
        if str((item.get("analysis") or {}).get("mode", "")).startswith("llm:"):
            item["analysis"] = fallback_analysis(item)
    return {
        "version": data.get("version"),
        "generated_at": data.get("generated_at"),
        "sources": data.get("sources") or [],
        "items": items,
    }


def load_project_deep_dives(base_dir=BASE_DIR):
    """读取立项深挖快照；抓取诊断日志只留在数据文件里，不进首屏包。"""
    path = pathlib.Path(base_dir) / PROJECT_DEEP_DIVES_ASSET
    if not path.is_file():
        return {"directions": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"directions": []}
    directions = []
    for item in data.get("directions") or []:
        directions.append({key: value for key, value in item.items() if key != "fetch_log"})
    return {"version": data.get("version"), "generated_at": data.get("generated_at"), "directions": directions}


def compact_signal_row(row):
    item = {}
    for k, v in row.items():
        if k in PUBLIC_REDUNDANT_FIELDS:
            continue
        if v is None or v == "" or v == [] or v == {}:
            continue
        if k == "is_noise" and not v:
            continue
        item[k] = v
    return item


def build_hosted_split(bundle):
    """将线上公开包拆分为轻量首屏壳 + 按需异步载荷（市场信号与热力 / 企业与政策），不阻塞首屏。"""
    all_signals = [compact_signal_row(row) for row in (bundle.get("signals") or [])]
    linked_ids = set()
    for proj in bundle.get("projects") or []:
        linked_ids.update(proj.get("evidence_ids") or [])
    initial_signals = [row for row in all_signals if row.get("id") in linked_ids]

    non_comment = [row for row in all_signals if row.get("record_type") != "comment"]
    valid_cnt = sum(1 for row in non_comment if not row.get("is_noise") and row.get("verified_wechat") is not False)
    channels = sorted({row.get("channel") for row in non_comment if row.get("channel")})

    inst = bundle.get("institutions") or {}
    ed = bundle.get("enterprise_directory") or {}
    survey_year = (ed.get("employment") or {}).get("year")
    jobs = inst.get("job_postings") or []
    rd = inst.get("research_directions") or []
    dev_cnt = (
        sum(1 for r in jobs if not survey_year or str(r.get("occurred_on") or r.get("reference_date") or r.get("published_at") or r.get("updated_on") or "").startswith(str(survey_year)))
        + sum(1 for r in rd if (r.get("classification") or {}).get("category") != "产品发布")
    )
    nav_counts = {
        "market_signals": len(non_comment),
        "market_comments": int(bundle.get("published_comments") or 0),
        "directions": dev_cnt,
        "products": len(ed.get("products") or []),
        "finance": len(inst.get("financial_reports") or []),
        "enterprise_total": len(rd) + len(jobs) + len(inst.get("financial_reports") or []),
        "economic": len(inst.get("economic_policies") or []),
        "events": len(inst.get("political_events") or []),
        "policy_total": len(inst.get("economic_policies") or []) + len(inst.get("political_events") or []),
        "enterprise_total": len(jobs) + len(rd) + len(inst.get("financial_reports") or []),
    }

    market_payload = {
        "signals": all_signals,
        "market_heat": bundle.get("market_heat"),
    }
    inst_payload = {
        "institutions": inst,
        "enterprise_directory": ed,
    }
    market_json = json.dumps(market_payload, ensure_ascii=False, separators=(",", ":"))
    inst_json = json.dumps(inst_payload, ensure_ascii=False, separators=(",", ":"))
    m_ver = payload_version(market_json)
    i_ver = payload_version(inst_json)

    chunk_assets = list(bundle.get("published_comment_chunks") or [])
    shell_bundle = {
        **bundle,
        "signals": initial_signals,
        "market_heat": None,
        "institutions": {},
        "enterprise_directory": {"profiles": {}, "products": [], "employment": ed.get("employment") or {}},
        "hosted_assets": {
            "market": f"{HOSTED_MARKET_ASSET}?v={m_ver}",
            "institutions": f"{HOSTED_INSTITUTIONS_ASSET}?v={i_ver}",
            # 分片时 comments 置空，前端按 comment_chunks 顺序加载；单文件时保持原有字符串行为。
            "comments": (f"{PUBLISHED_COMMENT_ASSET}?v={bundle['published_comment_version']}"
                         if bundle.get("published_comment_version") and not chunk_assets else ""),
            "comment_chunks": chunk_assets,
        },
        "signal_summary": {
            "total": len(non_comment),
            "valid": valid_cnt,
            "filtered": len(non_comment) - valid_cnt,
            "channels": channels,
        },
        "nav_counts": nav_counts,
    }
    return shell_bundle, market_json, inst_json


def render_page(bundle):
    page = TPL_PATH.read_text(encoding="utf-8")
    for name in ("dashboard_app.js", "research_workstation.js", "market_heat.js", "product_aggregation.js",
                 "institution_overview.js", "enterprise_directory.js", "enterprise_finance.js",
                 "enterprise_products.js", "institution_pages.js"):
        code = TPL_PATH.with_name(name).read_text(encoding="utf-8")
        page = page.replace(f'<script src="{name}"></script>', f"<script>\n{code}\n</script>")
    css = TPL_PATH.with_name("workstation.css").read_text(encoding="utf-8")
    page = page.replace('<link rel="stylesheet" href="workstation.css">', f"<style>\n{css}\n</style>")
    atlas = json.loads(TPL_PATH.with_name("institution_atlas.json").read_text(encoding="utf-8"))
    atlas["chinaMap"] = json.loads(TPL_PATH.with_name("china_vector_map.json").read_text(encoding="utf-8"))
    atlas["offices"] = json.loads((BASE_DIR / "data/enterprise_locations.json").read_text(encoding="utf-8"))
    from institution_rules import default_rules as institution_rules
    policy_rules = institution_rules()
    atlas["countries"] = policy_rules.country_names
    atlas["domestic"] = sorted(policy_rules.domestic)
    atlas["policyFocus"] = policy_rules.policy_focus
    atlas["policySectors"] = list(policy_rules.policy_sectors)
    atlas["policyTopicGroups"] = policy_rules.policy_topic_groups
    atlas["world"] = json.loads(TPL_PATH.with_name("world_atlas.json").read_text(encoding="utf-8"))
    page = page.replace("__RADAR_INSTITUTION_ATLAS__", json.dumps(atlas, ensure_ascii=False).replace("<", r"\u003c"))
    data = json.dumps(bundle, ensure_ascii=False).replace("<", r"\u003c")
    version = bundle.get("published_comment_version")
    defer_hosted = bool(bundle.get("hosted_assets"))
    comment_script = f'<script src="{PUBLISHED_COMMENT_ASSET}?v={version}"></script>' if (version and not defer_hosted) else ""
    page = page.replace("<!-- PUBLISHED_COMMENT_SCRIPT -->", comment_script)
    return page.replace("__RADAR_DATA_JSON__", data)


def comment_signals(conn, comments=None):
    """Project comments onto the existing signal view without changing any stored signal ID."""
    rows = []
    if comments is None:
        comments = load_comments(conn)
    results = assess_comments(conn, comments)
    for comment, result in zip(comments, results):
        labels = {field: result[field] for field in ("profile_tags", "stance", "intents", "topic_tags", *ASSESSMENT_FIELDS)}
        rows.append({
            "id": comment["comment_id"],
            "record_type": "comment",
            "title": "用户评论",
            "category": "用户评论",
            "channel": comment["channel"],
            "comment_id": comment["comment_id"],
            "parent_url": comment["parent_url"],
            "source_url": comment["source_url"],
            "content": comment["content"],
            "author_or_app": comment["author_or_app"],
            "author_profile_url": comment["author_profile_url"],
            "metric_primary": comment["source_metric"],
            "source_published_at": comment["commented_at"],
            "published_time_precision": comment["comment_time_precision"],
            "published_time_source": comment["comment_time_source"],
            "observed_at": comment["observed_at"],
            "thread_id": comment["thread_id"],
            "reply_to_id": comment["reply_to_id"],
            "author_id": comment["author_id"],
            "app_version": comment["app_version"],
            "source_updated_at": comment["source_updated_at"],
            "pain_tags": ",".join(result["pain_tags"]),
            **labels,
        })
    return rows


def assign_display_ids(records):
    """Give each record type its own consecutive display numbers."""
    signals = sorted((row for row in records if row.get("record_type") != "comment"), key=lambda row: row["id"])
    comments = sorted((row for row in records if row.get("record_type") == "comment"),
                      key=lambda row: (row["channel"], comment_number(row)))
    for prefix, group in (("S", signals), ("C", comments)):
        for number, row in enumerate(group, 1):
            row["display_id"] = f"{prefix}{number}"


def attach_market_heat(bundle):
    records = bundle["signals"]
    assign_display_ids(records)
    heat = build_market_heat(records, bundle["archives"])
    groups = heat.pop("record_groups")
    for row in records:
        row["classification"] = {**groups[row["display_id"]], "rule_version": heat["classification_version"]}
    bundle["market_heat"] = heat


def comment_coverage(comments):
    return {"total": len(comments),
            "counts": {name: sum(bool(row.get("profile_tags", {}).get(name, {}).get("source")) for row in comments)
                       for name in PROFILE_FIELDS}}


def write_published_comment_asset(base_dir, comments):
    # Loading this script before the dashboard makes the records available to its existing views.
    records = [{key: value for key, value in row.items() if value not in ("", None, [], {})} for row in comments]
    items = [json.dumps(row, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c") for row in records]
    payload = "[" + ",".join(items) + "]"
    version = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    coverage = json.dumps(comment_coverage(comments))
    asset = base_dir / PUBLISHED_COMMENT_ASSET
    with atomic_text(asset) as stream:
        stream.write(f"DATA.signals = DATA.signals.concat({payload});\n")
        stream.write(f"DATA.comment_coverage = {coverage};\n")
    asset.chmod(0o644)
    docs = base_dir / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    chunk_assets = write_docs_comment_assets(docs, asset, items, coverage, len(payload.encode("utf-8")))
    return version, chunk_assets


def split_comment_items(items, max_bytes):
    """按字节预算切分已序列化的评论记录，保证每个分片脚本不超过单文件上限。"""
    chunks, current, size = [], [], 0
    for item in items:
        item_bytes = len(item.encode("utf-8")) + 1  # 记录之间还有逗号
        if current and size + item_bytes > max_bytes:
            chunks.append(current)
            current, size = [], 0
        current.append(item)
        size += item_bytes
    if current:
        chunks.append(current)
    return chunks


def write_docs_comment_assets(docs, asset, items, coverage, payload_bytes):
    """docs/ 是发布目录：载荷超阈值时改写多个分片脚本，并清理旧分片与超大单文件。"""
    single = docs / PUBLISHED_COMMENT_ASSET
    chunk_dir = docs / COMMENT_CHUNK_DIR
    parts = (split_comment_items(items, COMMENT_CHUNK_MAX_BYTES - COMMENT_CHUNK_RESERVE_BYTES)
             if payload_bytes > COMMENT_CHUNK_MAX_BYTES else [])
    if chunk_dir.is_dir():
        for stale in sorted(chunk_dir.glob(f"{COMMENT_CHUNK_PREFIX}*.js")):
            stale.unlink()
    if not parts:
        shutil.copy2(asset, single)
        return []
    if single.exists():
        single.unlink()
    chunk_dir.mkdir(parents=True, exist_ok=True)
    assets = []
    for index, part in enumerate(parts, 1):
        text = "DATA.signals = DATA.signals.concat([" + ",".join(part) + "]);\n"
        if index == len(parts):
            text += f"DATA.comment_coverage = {coverage};\n"
        rel = f"{COMMENT_CHUNK_DIR}/{COMMENT_CHUNK_PREFIX}{index}.js"
        with atomic_text(docs / rel) as stream:
            stream.write(text)
        (docs / rel).chmod(0o644)
        ver = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        assets.append(f"{rel}?v={ver}")
    return assets


def write_local_csv(path, signals):
    base_fields = (
        "display_id", "id", "published_at", "freshness_tier", "audience_tag", "channel", "source_tier",
        "category", "query_term", "author_or_app", "title", "content", "metric_primary",
        "metric_secondary", "rating_or_price", "pain_tags", "is_noise", "verified_wechat", "collected_at", "source_url",
        "record_type", "comment_id", "parent_url", "source_published_at", "published_time_precision",
        "published_time_source", "observed_at", "stance", "intents", "topic_tags",
        "thread_id", "reply_to_id", "author_id", "app_version", "source_updated_at",
        "rule_version", "evidence_status", "counts_as_demand",
        "noise_reason", "matches", "market_segment", "market_role", "paid_evidence", "market_evidence",
        "classification_rule_version", "classification_category_id", "classification_category",
        "classification_topic_id", "classification_topic",
        "classification_product_id", "classification_product_name", "classification_basis", "classification_inherited_from",
    )
    tag_columns = {field: "age_band" if field == "age" else field for field in PROFILE_FIELDS}
    fields = [*base_fields, *(column for name in tag_columns.values() for column in (name, name + "_source"))]
    with atomic_text(path, encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for signal in sorted(signals, key=lambda row: (row.get("record_type") == "comment", int(row["display_id"][1:]))):
            row = {field: signal.get(field, "") for field in base_fields}
            row["record_type"] = row["record_type"] or "signal"
            row["intents"] = "、".join(signal.get("intents", ()))
            row["topic_tags"] = "、".join(signal.get("topic_tags", ()))
            row["matches"] = json.dumps(signal.get("matches", []), ensure_ascii=False)
            market = signal.get("market", {})
            row["market_segment"] = market.get("segment", "")
            row["market_role"] = market.get("role", "")
            row["paid_evidence"] = market.get("paid_evidence", "")
            row["market_evidence"] = json.dumps(market.get("facts", {}), ensure_ascii=False)
            classification = signal.get("classification", {})
            for field in ("rule_version", "category_id", "category", "topic_id", "topic", "product_id",
                          "product_name", "basis", "inherited_from"):
                row["classification_" + field] = classification.get(field, "")
            for field, field_name in tag_columns.items():
                tag = signal.get("profile_tags", {}).get(field, {})
                row[field_name] = tag.get("value", "")
                row[field_name + "_source"] = tag.get("source", "")
            writer.writerow({
                key: "'" + val if isinstance(val, str) and val.lstrip().startswith(("=", "+", "-", "@")) else val
                for key, val in row.items()
            })


def export_all(conn=None, base_dir=BASE_DIR, *, with_comments=False):
    if conn is None:
        import radar_cli

        conn = radar_cli.get_conn(base_dir / "db" / "market.db")
        try:
            radar_cli.init_db(conn)
            sync_db_from_jsonl(conn, base_dir, radar_cli.insert_signal)
            if with_comments:
                restore_comments(conn, base_dir)
                restore_published_comments(conn, base_dir)
            return export_all(conn, base_dir, with_comments=with_comments)
        finally:
            conn.close()

    signals = [dict(r) for r in conn.execute("SELECT * FROM raw_signals ORDER BY is_noise ASC, id ASC").fetchall()]
    for signal in signals:
        signal.pop("origin_key", None)
    from collectors.wechat_references import attach
    attach(base_dir, signals)
    published_comments = [] if with_comments else load_published_comments(base_dir)
    rules = default_rules()
    for row in signals:
        result = rules.evaluate(signal_record(row))
        fields = (*ASSESSMENT_FIELDS, "intents") if with_comments or published_comments else ("market", "counts_as_demand", "evidence_status")
        row.update({field: result[field] for field in fields})
        if with_comments:
            row["pain_tags"] = ",".join(result["pain_tags"])
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    wp = json.loads(WP_PATH.read_text(encoding="utf-8")) if WP_PATH.exists() else {}

    # 漏斗分层：人工精选与主线项目进主候选榜(projects)；自动抓取的 RADAR-* 开源项默认留在技术原料池(raw_pool)
    projects = list(cfg.get("projects", []))
    raw_pool_ideas = []
    ideas_dir = base_dir / "data" / "ideas"
    if ideas_dir.exists():
        for jf in sorted(ideas_dir.glob("*.json")):
            try:
                obj = json.loads(jf.read_text(encoding="utf-8"))
                code = obj.get("code", "")
                if not code or not obj.get("title"):
                    continue
                is_auto_raw = code.startswith("RADAR-") and obj.get("pool_stage") != "promoted_main"
                if is_auto_raw:
                    raw_pool_ideas.append(obj)
                else:
                    projects.append(obj)
            except Exception:
                pass
    projects.sort(key=lambda x: x.get("score", 0), reverse=True)

    # 读取历史归档列表 (data/archives/*.json)
    archives = []
    arch_dir = base_dir / "data" / "archives"
    if arch_dir.exists():
        for af in sorted(arch_dir.glob("*.json"), reverse=True):
            try:
                archives.append(json.loads(af.read_text(encoding="utf-8")))
            except Exception:
                pass

    persona_stats = enrich_signal_rows(signals, market_today())
    raw_tech_items = technology_snapshot(base_dir)
    # 合并 tech_radar 与自动发现的 RADAR-* 进入统一技术原料池，执行「AI/规则抽标签 + 固定规则硬算分 + 需求×技术交叉印证」
    evaluated_tech = [evaluate_raw_pool_item(item, signals, fetch_readme=False) for item in raw_tech_items]
    seen_repo_names = {str(x.get("name", "")).lower() for x in evaluated_tech}
    sig_by_id = {row.get("id"): row for row in signals}
    for r_obj in raw_pool_ideas:
        src_sig = next((sig_by_id[eid] for eid in (r_obj.get("evidence_ids") or []) if eid in sig_by_id), None)
        repo_name = r_obj.get("source_repo") or (src_sig.get("author_or_app") if src_sig else r_obj.get("code"))
        if str(repo_name).lower() in seen_repo_names:
            continue
        seen_repo_names.add(str(repo_name).lower())
        m_st = re.search(r"(\d+)\s*Stars", str((src_sig or {}).get("metric_primary", "")))
        m_fk = re.search(r"(\d+)\s*Forks", str((src_sig or {}).get("metric_primary", "")))
        stars = int(r_obj.get("stars") or (m_st.group(1) if m_st else 0))
        forks = int(r_obj.get("forks") or (m_fk.group(1) if m_fk else 0))
        desc = (src_sig or {}).get("content") or r_obj.get("plain_what_to_do") or ""
        desc = re.sub(r"^近两周高热仓库\s+\S+\s+获\s+\d+\s+Stars\s*/\s*\d+\s+Forks（Fork率\s*[\d.]+%）。功能描述：", "", desc).strip()
        evaluated_tech.append(evaluate_raw_pool_item({
            "code": r_obj.get("code"),
            "source": "每日自动捕获开源仓",
            "name": repo_name,
            "description": desc[:220],
            "stars": stars,
            "forks": forks,
            "language": "GitHub",
            "url": r_obj.get("source_url") or (src_sig or {}).get("source_url", ""),
            "updated_at": (src_sig or {}).get("published_at", ""),
        }, signals, fetch_readme=False))

    evaluated_tech.sort(
        key=lambda x: (
            (x.get("rule_score") or {}).get("blocked", False),
            (x.get("rule_score") or {}).get("track") == "discard_toy",
            -(x.get("rule_score") or {}).get("total", 0),
            -(x.get("stars") or 0),
        )
    )
    daily_brief = build_daily_top3_brief(projects, evaluated_tech, signals)

    bundle = {
        "persona_stats": persona_stats,
        "tech_radar": evaluated_tech,
        "frontier_events": load_frontier_events(base_dir),
        "collection": dashboard_status(base_dir),
        "daily_brief": daily_brief,
        "project_deep_dives": load_project_deep_dives(base_dir),
        "institutions": {**domain_snapshot(base_dir, "policy"),
                         **domain_snapshot(base_dir, "enterprise")},
        "enterprise_directory": enterprise_directory(base_dir),
        "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "projects": projects,
        "existing_ideas": cfg.get("existing_ideas", []),
        "signals": signals,
        "whitepaper": wp,
        "archives": archives,
        "consumer_market": True,
    }

    if with_comments:
        comments = comment_signals(conn)
        conn.commit()
        bundle["comment_coverage"] = comment_coverage(comments)
        signals.extend(comments)
        attach_market_heat(bundle)
        local_dir = base_dir / COMMENT_ARCHIVE.parent
        write_local_csv(local_dir / "exports/signals_full.csv", signals)
        out = local_dir / "index.html"
        with atomic_text(out) as stream:
            stream.write(render_page(bundle))
        return out

    if published_comments:
        comments = comment_signals(conn, published_comments)
        conn.commit()
        for comment in comments:
            for field in ("author_profile_url", "author_id", "profile_tags", "thread_id", "reply_to_id", "source_updated_at"):
                comment.pop(field, None)
        bundle["signals"] = signals + comments
        attach_market_heat(bundle)
        bundle["signals"] = signals
        bundle["published_comments"] = len(comments)
        version, chunk_assets = write_published_comment_asset(base_dir, comments)
        bundle["published_comment_version"] = version
        bundle["published_comment_chunks"] = chunk_assets
    else:
        attach_market_heat(bundle)
    out = base_dir / "index.html"
    docs = base_dir / "docs/index.html"
    out.write_text(render_page(bundle), encoding="utf-8")
    shell_bundle, market_json, inst_json = build_hosted_split(bundle)
    docs.parent.mkdir(parents=True, exist_ok=True)
    docs.write_text(render_page(shell_bundle), encoding="utf-8")
    for rel_asset, text in ((HOSTED_MARKET_ASSET, market_json), (HOSTED_INSTITUTIONS_ASSET, inst_json)):
        asset_path = base_dir / "docs" / rel_asset
        asset_path.parent.mkdir(parents=True, exist_ok=True)
        write_payload(asset_path, text)
    return out


if __name__ == "__main__":
    p = export_all()
    print("Dashboard v2 exported:", p, p.stat().st_size)
