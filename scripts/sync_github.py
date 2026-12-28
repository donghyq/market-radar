#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多人协作安全同步器 (Pull-Merge-Compile-Publish)
支持任意团队成员（Collaborator）运行：
1. 自动从远端 main 分支拉取最新 signals_master.jsonl 与 ideas/*.json，与本地新增信号按 uid 做并集无损合并（绝不冲掉队友刚抓的数据）；
2. 自动重算人群画像与时效统计，重新导出 CSV 与单文件看板；
3. 原子提交同步至 GitHub 仓库与线上 Pages。
"""
import argparse
import base64
import csv
import hashlib
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import radar_cli
from collab_utils import dump_db_to_jsonl, restore_signal, sync_db_from_jsonl
from evidence.user_comments import PUBLISHED_COMMENT_ARCHIVE
from export_dashboard import (
    COMMENT_CHUNK_DIR, COMMENT_CHUNK_PREFIX, HOSTED_INSTITUTIONS_ASSET, HOSTED_MARKET_ASSET,
    PUBLISHED_COMMENT_ASSET, build_hosted_split, export_all, render_page,
)
from enterprise_profiles import enterprise_directory
from domain_libraries import TABLES, archive_rows, domain_snapshot, technology_snapshot
from persona_and_freshness import ensure_columns, enrich_all_signals
from hosted_payloads import read_payload

BASE = pathlib.Path(__file__).resolve().parent.parent
REPO_SLUG = os.environ.get("MR_GITHUB_REPO", "donghyq/market-radar")
REPO = f"repos/{REPO_SLUG}"

PAGE_FILES = ("index.html", "docs/index.html", f"docs/{HOSTED_MARKET_ASSET}", f"docs/{HOSTED_INSTITUTIONS_ASSET}")


def docs_comment_assets(root):
    """docs/ 下的评论载荷：单文件，或超阈值时拆出的多个分片脚本（二者只存在其一）。"""
    if (root / "docs" / PUBLISHED_COMMENT_ASSET).is_file():
        return [f"docs/{PUBLISHED_COMMENT_ASSET}"]
    chunk_dir = root / "docs" / COMMENT_CHUNK_DIR
    if not chunk_dir.is_dir():
        return []
    return [p.relative_to(root).as_posix() for p in sorted(chunk_dir.glob(f"{COMMENT_CHUNK_PREFIX}*.js"))]
RENDERER_FILES = (
    "scripts/export_dashboard.py",
    "scripts/hosted_payloads.py", "scripts/collection_schedule.py", "scripts/collection_metrics.py", "scripts/collection_audit.py",
    "scripts/opportunity_scoring.py",
    "scripts/domain_libraries.py",
    "scripts/enterprise_profiles.py",
    "scripts/employment_refresh.py",
    "scripts/database_paths.py",
    "scripts/dashboard/institution_pages.js",
    "scripts/dashboard/institution_overview.js",
    "scripts/dashboard/enterprise_directory.js",
    "scripts/dashboard/enterprise_finance.js", "scripts/dashboard/enterprise_products.js",
    "scripts/collectors/product_feedback.py", "rules/enterprise/products.json",
    "scripts/dashboard/institution_atlas.json",
    "scripts/dashboard/china_vector_map.json",
    "data/enterprise_locations.json",
    "data/enterprise_profiles.json", "data/research_institutions.json", "rules/enterprise/industries.json",
    "rules/enterprise/development_topics.json", "rules/enterprise/institution_records.json",
    "data/employment_2026.json",
    "rules/institutions/rules.json", "rules/institutions/countries.json", "rules/institutions/classifier.py",
    "rules/institutions/policy_verification.json",
    "scripts/institution_rules.py", "scripts/dashboard/world_atlas.json",
    "scripts/market_heat.py",
    "scripts/signal_time.py",
    "scripts/evidence/record_identity.py",
    "scripts/evidence/user_comments.py",
    "scripts/dashboard/template.html",
    "scripts/dashboard/dashboard_app.js",
    "scripts/dashboard/research_workstation.js",
    "scripts/dashboard/market_heat.js",
    "scripts/dashboard/product_aggregation.js",
    "scripts/dashboard/workstation.css",
    "scripts/dashboard/dashboard_config.json",
    "scripts/dashboard/whitepaper_config.json",
    "rules/classification/__init__.py",
    "rules/classification/classifier.py",
    "rules/classification/classification_rules.json",
)
DATA_FILES = (
    "config/watch_keywords.json",
    "data/policy.json", "data/enterprise.json",
    "config/consumer_queries.json", "config/login_limits.json",
    "inbox/chanmama_xianyu_xhs_signals.csv", "exports/signals_full.csv",
    "data/signals/signals_master.jsonl", "data/signals/retired_ids.json", "data/tech_radar.json", "data/frontier_events.json", "data/persona_stats.json",
    "data/project_deep_dives.json",
)


def deep_dive_config_files(root):
    """立项深挖配置与离线调研快照：新增方向只要往目录里加 JSON 即可同步。"""
    folder = root / "config" / "project_deep_dives"
    if not folder.is_dir():
        return []
    return [p.relative_to(root).as_posix() for p in sorted(folder.rglob("*"))
            if p.is_file() and p.suffix in (".json", ".md")]


def ensure_gh_account():
    """若本机同时登录了多个 GitHub 账号且包含仓库主账号，则自动切过去；单账号团队成员直接使用自身 Collaborator 权限"""
    st = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    owner = REPO_SLUG.split("/")[0]
    if owner in st.stdout and f"account {owner}" in st.stdout:
        subprocess.run(["gh", "auth", "switch", "-u", owner], capture_output=True)


def api(path, method="GET", payload=None):
    args = ["gh", "api", "-X", method, f"{REPO}/{path}"]
    env = os.environ.copy()
    if "GH_TOKEN" not in env:
        owner = REPO_SLUG.split("/")[0]
        tok = subprocess.run(["gh", "auth", "token", "-u", owner], capture_output=True, text=True)
        if tok.returncode == 0 and tok.stdout.strip():
            env["GH_TOKEN"] = tok.stdout.strip()
    if payload is not None:
        args += ["--input", "-"]
    return json.loads(subprocess.run(
        args, input=json.dumps(payload) if payload is not None else None,
        text=True, stdout=subprocess.PIPE, check=True, env=env,
    ).stdout)


def git_blob_sha(content):
    return hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()


def git_text_matches(content, sha):
    return git_blob_sha(content) == sha or git_blob_sha(content.replace(b"\r\n", b"\n")) == sha


def pull_and_merge_remote_data(remote_map: dict):
    """拉取远端最新信号流与立项文件，与本地数据做无损并集合并，防止多人覆盖"""
    changed_domains = False
    comment_archive = BASE / PUBLISHED_COMMENT_ARCHIVE
    comment_sha = remote_map.get(PUBLISHED_COMMENT_ARCHIVE.as_posix())
    if comment_sha and (not comment_archive.exists() or git_blob_sha(comment_archive.read_bytes()) != comment_sha):
        raw = base64.b64decode(api(f"git/blobs/{comment_sha}")["content"])
        if git_blob_sha(raw) != comment_sha:
            raise ValueError("远端评论归档校验失败")
        comment_archive.parent.mkdir(parents=True, exist_ok=True)
        comment_archive.write_bytes(raw)
        changed_domains = True
    for domain in TABLES:
        name = f"data/{domain}.json"
        sha = remote_map.get(name)
        path = BASE / name
        if sha and (not path.exists() or not git_text_matches(path.read_bytes(), sha)):
            remote = json.loads(base64.b64decode(api(f"git/blobs/{sha}")["content"]))
            domain_snapshot(BASE, domain, imported=remote)
            changed_domains = True
    tech_path = BASE / "data/tech_radar.json"
    tech_sha = remote_map.get("data/tech_radar.json")
    if tech_sha and (not tech_path.exists() or not git_text_matches(tech_path.read_bytes(), tech_sha)):
        remote = json.loads(base64.b64decode(api(f"git/blobs/{tech_sha}")["content"]))
        local = json.loads(tech_path.read_text(encoding="utf-8")) if tech_path.exists() else {}
        current = {row["url"]: row for row in local.get("items", [])}
        incoming = [row for row in remote.get("items", []) if row["url"] not in current
                    or remote.get("updated_at", "") > local.get("updated_at", "")]
        if incoming:
            technology_snapshot(BASE, incoming)
            changed_domains = True
    remote_jsonl_sha = remote_map.get("data/signals/signals_master.jsonl")
    local_jsonl = BASE / "data/signals/signals_master.jsonl"
    if remote_jsonl_sha and (not local_jsonl.exists() or not git_text_matches(local_jsonl.read_bytes(), remote_jsonl_sha)):
        blob = api(f"git/blobs/{remote_jsonl_sha}")
        remote_bytes = base64.b64decode(blob.get("content", ""))
        remote_lines = remote_bytes.decode("utf-8", errors="ignore").splitlines()

        conn = radar_cli.get_conn()
        radar_cli.init_db(conn)
        ensure_columns(conn)
        sync_db_from_jsonl(conn, BASE, radar_cli.insert_signal)

        merged_new = 0
        for ln in remote_lines:
            if not ln.strip():
                continue
            r = json.loads(ln)
            r.setdefault("source_tier", "远端合并")
            if restore_signal(conn, r, radar_cli.insert_signal):
                merged_new += 1
        conn.commit()

        # 同步远端新增的队友立项 JSON
        for r_path, r_sha in remote_map.items():
            if r_path.startswith("data/ideas/") and r_path.endswith(".json"):
                lp = BASE / r_path
                if not lp.exists():
                    lp.parent.mkdir(parents=True, exist_ok=True)
                    b_data = base64.b64decode(api(f"git/blobs/{r_sha}").get("content", ""))
                    lp.write_bytes(b_data)

        radar_cli.clean_and_tag_signals(conn)
        dump_db_to_jsonl(conn, BASE)
        rows = conn.execute("SELECT id, published_at, freshness_tier, audience_tag, channel, source_tier, category, query_term, author_or_app, title, content, metric_primary, metric_secondary, rating_or_price, pain_tags, is_noise, collected_at, source_url FROM raw_signals").fetchall()
        with (BASE / "exports" / "signals_full.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id","published_at","freshness_tier","audience_tag","channel","source_tier","category","query_term","author_or_app","title","content","metric_primary","metric_secondary","rating_or_price","pain_tags","is_noise","collected_at","source_url"])
            w.writerows([tuple(row) for row in rows])
        export_all(conn, BASE)
        conn.close()
        if merged_new:
            print(f"[MERGE] 已无损合入队友在远端新增的 {merged_new} 条信号并重编译看板。")
    elif changed_domains:
        export_all(None, BASE)


def prepare_files(root, remote, include_code=False, *, check_only=False):
    if not include_code:
        drift = [path for path in RENDERER_FILES
                 if not (root / path).is_file() or not git_text_matches((root / path).read_bytes(), remote.get(path))]
        if drift:
            raise ValueError("本地渲染代码与 main 不一致，如需连同代码改动一起发布请加 --include-code：" + "、".join(drift))

    html = (root / PAGE_FILES[0]).read_text(encoding="utf-8")
    bundle = json.loads(html.split("const DATA = ", 1)[1].split(";\n</script>", 1)[0])
    has_local_comments = "comment_coverage" in bundle or any(row.get("record_type") == "comment" for row in bundle["signals"])
    comment_archive_exists = (root / PUBLISHED_COMMENT_ARCHIVE).is_file()
    missing_comments = comment_archive_exists and (
        not (root / PUBLISHED_COMMENT_ASSET).is_file() or not docs_comment_assets(root))
    current_domains = bundle.get("institutions", {})
    private_jobs = any(r.get("cohort") for r in current_domains.get("job_postings", []))
    stale = False
    for domain,tables in TABLES.items():
        archive = root / "data" / f"{domain}.json"
        if archive.exists():
            snapshot = json.loads(archive.read_text(encoding="utf-8"))
            for table in tables:
                key = lambda row: (row["source_url"],row.get("source_id",""),row["title"])
                stale |= sorted(current_domains.get(table,[]),key=key) != sorted(archive_rows(snapshot,table),key=key)
    if (has_local_comments or missing_comments or private_jobs or "employment_surveys" in current_domains or stale
            or comment_archive_exists != bool(bundle.get("published_comments"))
            or bundle.get("enterprise_directory", {"profiles": {}}) != enterprise_directory(root)
            or html != render_page(bundle)
            or not all((root / p).is_file() for p in PAGE_FILES[1:])
            or (lambda sb, mj, ij: (root / PAGE_FILES[1]).read_text(encoding="utf-8") != render_page(sb)
                or read_payload(root / PAGE_FILES[2]) != mj
                or read_payload(root / PAGE_FILES[3]) != ij)(*build_hosted_split(bundle))):
        export_all(None, root)

    files = list(DATA_FILES) + list(PAGE_FILES)
    files.extend(p.relative_to(root).as_posix() for p in sorted((root / "docs/data").glob("hosted-*-part-*.json")))
    files.extend(deep_dive_config_files(root))
    if comment_archive_exists:
        files.extend([PUBLISHED_COMMENT_ASSET, *docs_comment_assets(root)])
    if include_code:
        files.extend(RENDERER_FILES)
        files.extend([
            "README.md", "run_radar.py", "Mac一键采集向导.command", "Windows一键采集向导.bat",
            ".github/workflows/daily_radar.yml", ".github/workflows/collection_watch.yml",
            "scripts/prepare_routine_branch.sh", ".github/workflows/ci.yml", "config/institution_http_limits.json",
            *[p.relative_to(root).as_posix() for folder in ("scripts", "rules", "tests")
              for p in sorted((root / folder).rglob("*"))
              if p.is_file() and p.suffix in (".py", ".cjs", ".json", ".md")],
            *[p.relative_to(root).as_posix() for p in sorted((root / "docs").glob("*.md"))],
            *[p.relative_to(root).as_posix() for p in sorted((root / "team-toolkit").glob("*")) if p.is_file()],
        ])
    for folder in ("data/ideas", "data/archives"):
        files.extend(p.relative_to(root).as_posix() for p in sorted((root / folder).glob("*.json")))

    changed = []
    for rel in dict.fromkeys(files):
        path = root / rel
        if path.is_file():
            content = path.read_bytes()
            if not git_text_matches(content, remote.get(rel)):
                content = content.replace(b"\r\n", b"\n")
                mode = "100755" if rel.endswith((".command", ".sh")) else "100644"
                if len(content) > 400_000:
                    b_sha = git_blob_sha(content) if check_only else api(
                        "git/blobs", "POST", {"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"},
                    )["sha"]
                    changed.append({"path": rel, "mode": mode, "type": "blob", "sha": b_sha})
                else:
                    changed.append({"path": rel, "mode": mode, "type": "blob", "content": content.decode("utf-8")})
    return changed


def sync(check_only=False, include_code=False):
    if not check_only:
        ensure_gh_account()
    head = api("git/ref/heads/main")["object"]["sha"]
    tree = api(f"git/commits/{head}")["tree"]["sha"]
    result = api(f"git/trees/{tree}?recursive=1")
    if result["truncated"]:
        raise ValueError("未能获取完整的远端文件列表，已停止同步。")
    remote = {entry["path"]: entry["sha"] for entry in result["tree"] if entry["type"] == "blob"}

    if not check_only:
        pull_and_merge_remote_data(remote)

    changed = prepare_files(BASE, remote, include_code=include_code, check_only=check_only)
    if not changed:
        print("数据和页面均无变更。")
        return
    if check_only:
        print("将同步：" + "、".join(entry["path"] for entry in changed))
        return
    new_tree = api("git/trees", "POST", {"base_tree": tree, "tree": changed})["sha"]
    commit = api("git/commits", "POST", {
        "message": "chore: sync team market radar signals and pages", "tree": new_tree, "parents": [head],
    })["sha"]
    api("git/refs/heads/main", "PATCH", {"sha": commit, "force": False})
    print(f"已安全合并并同步 {len(changed)} 个文件至 GitHub：{commit[:7]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="检查待同步文件，不写远端")
    parser.add_argument("--include-code", action="store_true", help="连同脚本、配置和文档变更一并同步")
    args = parser.parse_args()
    try:
        sync(check_only=args.check, include_code=args.include_code)
    except (ValueError, IndexError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"同步未完成：{exc}") from exc
