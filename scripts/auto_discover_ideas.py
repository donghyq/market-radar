#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
动态增量发现与自动候选立项生成器 (Auto Opportunity Synthesizer)
解决『每天只更新底层信号、看板立项列表却不自动长出新方向』的断层：
1. 动态时间窗扫描：抓取 GitHub 过去 14 天内刚诞生且 Star/Fork 飙升的全新开源项目（不预设死关键词），以及独立游戏/桌面挂机/AI硬件等增量信号；
2. 自动立项合成：扫描信号库中尚未被现有项目引用的高热度信号（如高收藏率 >6%、高 Fork 率 >10%、高播放或强痛点），自动生成新的候选立项 JSON 写入 data/ideas/AUTO-NEW-*.json（限制每次最多新增 2 个最显著方向，防止看板泛滥）。
"""

import datetime
import hashlib
import http.cookiejar
import json
import os
import pathlib
import re
import sqlite3
import ssl
import urllib.parse
import urllib.request
from typing import Any, Dict, List

import radar_cli
from collab_utils import dump_db_to_jsonl, sync_db_from_jsonl
from opportunity_scoring import compute_rule_score, heuristic_extract_tags, fetch_github_readme_excerpt, match_market_signals
from signal_time import epoch_time, market_now
from collection_audit import write_collection_coverage, error_code, pause_source, source_paused
from collection_schedule import window_targets
from evidence.user_comments import sample_daily_reviews
from evidence_rules import default_rules

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
SSL_CTX = ssl._create_unverified_context()
UA = radar_cli.USER_AGENT


def collect_dynamic_breakouts(conn: sqlite3.Connection) -> int:
    """抓取过去 14 天内新诞生且快速蹿红的 GitHub 新开源项目（不锁死固定词）+ Steam 桌宠/独立游戏真实信号"""
    added = 0
    now = market_now()
    since_14d = (now.date() - datetime.timedelta(days=14)).isoformat()
    def choose_replies(rows):
        return sample_daily_reviews(conn, rows, as_of=now)[0]

    audit = {"GitHub": [], "B站": []}
    headers = {"User-Agent": UA, "Accept": "application/vnd.github.v3+json"}

    # 1. GitHub 过去 14 天全新飙升项目（发现未知新方向的核心源头）
    gh_queries = [
        ("近期高星开源项目", f"created:>{since_14d} stars:>180"),
        ("独立游戏与桌面宠物", "godot OR desktop-pet OR idle-game stars:>300 pushed:>" + since_14d),
    ]
    for cat, q in gh_queries:
        check = {}
        audit["GitHub"].append(check)
        before = added
        try:
            url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
                {"q": q, "sort": "stars", "order": "desc", "per_page": 30}
            )
            req = urllib.request.Request(url, headers=headers)
            if os.getenv("GITHUB_TOKEN"):
                req.add_unredirected_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            check.update(status="read", parsed=len(data["items"]))
            for it in data["items"]:
                created = datetime.datetime.fromisoformat(it["created_at"].replace("Z", "+00:00"))
                if not datetime.timedelta() <= now - created <= datetime.timedelta(hours=72):
                    continue
                fn = it.get("full_name", "")
                st = int(it.get("stargazers_count") or 0)
                fk = int(it.get("forks_count") or 0)
                fk_ratio = round(fk / st * 100, 1) if st > 0 else 0.0
                desc = radar_cli.strip_html(it.get("description") or "近期快速飙升开源项目")
                ok = radar_cli.insert_signal(
                    conn=conn,
                    channel="GitHub近期高星(实时API)",
                    source_tier="实时API抓取",
                    category=cat,
                    query_term=q[:40],
                    title=f"[近期飙升] {fn} — {desc[:90]}",
                    content=f"近两周高热仓库 {fn} 获 {st} Stars / {fk} Forks（Fork率 {fk_ratio}%）。功能描述：{desc}",
                    author_or_app=fn,
                    metric_primary=f"{st} Stars / {fk} Forks",
                    metric_secondary=f"Fork率 {fk_ratio}%",
                    rating_or_price="开源新趋势",
                    source_url=it.get("html_url", f"https://github.com/{fn}"),
                    source_published_at=it.get("created_at", "") or "",
                    published_time_source="github_repository_created",
                )
                if ok:
                    added += 1
            check["new_signals"] = added - before
        except Exception as exc:
            check.update(status=error_code(exc))
            print(f"[WARN] GitHub 新开源项目扫描跳过 ({cat}): {exc}")
            if getattr(exc, "code", None) in (401, 403, 429):
                pause_source(BASE_DIR, "GitHub", check["status"])
                break

    # 2. 抓取独立游戏 / Steam 桌面挂机桌宠 / 微信小游戏变现与版号痛点
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=SSL_CTX),
        urllib.request.HTTPCookieProcessor(cj),
    )
    opener.addheaders = [("User-Agent", UA), ("Referer", "https://www.bilibili.com/")]
    try:
        reply_requests = 0
        opener.open("https://www.bilibili.com/", timeout=8).read()
        terms = ["桌面宠物 挂机游戏 Steam", "独立游戏 个人开发者 收入 复盘", "独立开发 效率工具", "工作流 自动化 工具",
                 "笔记软件 同步 平替", "开源软件 工具测评", "剪辑工具 批量处理", "办公自动化 插件开发"]
        for kw in window_targets(terms, "bilibili", now):
            if source_paused(BASE_DIR, "B站"):
                break
            before = added
            b_url = "https://api.bilibili.com/x/web-interface/search/type?" + urllib.parse.urlencode(
                {"search_type": "video", "keyword": kw, "order": "pubdate"}
            )
            res = json.loads(opener.open(b_url, timeout=10).read().decode("utf-8", errors="ignore"))
            if res.get("code"):
                audit["B站"].append(dict(status="restricted", code=res["code"]))
                break
            rows = res.get("data", {}).get("result") or []
            check = dict(status="read" if rows else "empty", parsed=len(rows), comments=0)
            audit["B站"].append(check)
            for item in rows:
                title = radar_cli.strip_html(item.get("title", ""))
                desc = radar_cli.strip_html(item.get("description", ""))
                if not default_rules().discovery["video"].search(title + " " + desc):
                    continue
                if not 0 <= now.timestamp() - int(item.get("pubdate") or 0) <= 72*3600:
                    continue
                play = int(item.get("play") or 0)
                fav = int(item.get("favorites") or 0)
                fav_ratio = round((fav / play * 100), 1) if play > 0 else 0.0
                bvid = item.get("bvid", "")
                if not bvid:
                    continue
                ok = radar_cli.insert_signal(
                    conn=conn,
                    channel="B站视频与评论(实时API)",
                    source_tier="实时API抓取",
                    category="独立开发与效率工具" if kw in terms[2:] else "独立游戏与桌面宠物",
                    query_term=kw,
                    title=title,
                    content=f"视频简介: {desc[:180] if desc else title}",
                    author_or_app=f"UP主: {item.get('author', '')}",
                    metric_primary=f"{play} 播放 / {fav} 收藏",
                    metric_secondary=f"收藏率 {fav_ratio}%",
                    rating_or_price="高热度桌宠/独游" if play >= 30000 else "独游实操",
                    source_url=f"https://www.bilibili.com/video/{bvid}",
                    source_published_at=epoch_time(item.get("pubdate")),
                    published_time_source="bilibili_video_pubdate",
                )
                if ok:
                    added += 1
                if item.get("aid") and item.get("review") and reply_requests < 8:
                    reply_requests += 1
                    count = radar_cli.collect_bilibili_replies(
                        conn, opener, item["aid"], f"https://www.bilibili.com/video/{bvid}",
                        page_size=20, review_sample=choose_replies)
                    if count is None:
                        reply_requests = 8
                    else:
                        check["comments"] += count
            check["new_signals"] = added - before
    except Exception as exc:
        audit["B站"].append(dict(status=error_code(exc)))
        print(f"[WARN] B站游戏赛道扫描跳过: {exc}")

    audit["微信公众号检索"] = []
    added += radar_cli.collect_wechat_sogou(
        conn,
        audit=audit["微信公众号检索"],
        custom_queries=[
            ("独立游戏与桌面宠物", "Steam 桌面挂机 桌宠 销量 独立开发"),
            ("独立游戏与桌面宠物", "微信小游戏 个人开发者 流量主 收入 版号"),
        ],
    )
    conn.commit()
    write_collection_coverage(BASE_DIR, "discovery", dict(sources=audit, new_signals=added))
    return added


def synthesize_emergent_ideas(conn: sqlite3.Connection, base_dir: pathlib.Path) -> int:
    """
    自动从『尚未被现有立项卡引用的高热度新信号』中提炼候选立项卡 (AUTO-GEN-*.json)，
    解决定时任务只抓信号不产出新方向的问题。
    """
    ideas_dir = base_dir / "data" / "ideas"
    ideas_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = base_dir / "scripts" / "dashboard" / "dashboard_config.json"

    used_ids = set()
    existing_titles = set()
    if cfg_path.exists():
        for p in json.loads(cfg_path.read_text(encoding="utf-8")).get("projects", []):
            used_ids.update(p.get("evidence_ids", []))
            existing_titles.add(p.get("title", ""))
    for jf in ideas_dir.glob("*.json"):
        obj = json.loads(jf.read_text(encoding="utf-8"))
        used_ids.update(obj.get("evidence_ids", []))
        existing_titles.add(obj.get("title", ""))

    # 查找近 14 天新开源项目飙升仓中尚未立项且 Stars >= 800 的高潜信号
    rows = conn.execute(
        "SELECT * FROM raw_signals WHERE is_noise=0 AND category='近期高星开源项目' AND author_or_app NOT LIKE '%awesome%'  ORDER BY id DESC"
    ).fetchall()

    created = 0
    all_sigs = [dict(row) for row in conn.execute(
        "SELECT id, channel, title, content, category, source_tier, source_url, metric_primary, is_noise "
        "FROM raw_signals WHERE is_noise=0 ORDER BY id DESC")]
    for r in rows:
        if r["id"] in used_ids:
            continue
        m = re.search(r"(\d+)\s*Stars", r["metric_primary"])
        stars = int(m.group(1)) if m else 0
        if stars < 800:
            continue
        repo_name = r["author_or_app"]
        short_repo = repo_name.split("/")[-1]
        cand_code = "RADAR-" + hashlib.md5(repo_name.encode("utf-8")).hexdigest()[:4].upper()
        cand_path = ideas_dir / f"{cand_code}.json"
        if cand_path.exists():
            continue

        m_fk = re.search(r"(\d+)\s*Forks", r["metric_primary"])
        forks = int(m_fk.group(1)) if m_fk else 0
        raw_desc = re.sub(r"^近两周高热仓库\s+\S+\s+获\s+\d+\s+Stars\s*/\s*\d+\s+Forks（Fork率\s*[\d.]+%）。功能描述：", "", r["content"] or "").strip()
        if len(raw_desc) < 15 or raw_desc.lower() == short_repo.lower():
            continue
        readme = fetch_github_readme_excerpt(repo_name)
        intel = heuristic_extract_tags(repo_name, raw_desc, readme=readme, stars=stars, forks=forks)
        # 过滤底层内核/驱动/模拟器等纯底层玩具，防止垃圾仓继续污染 data/ideas/
        if intel.get("positioning") == "底层玩具（丢弃）":
            continue
        cross_hits = match_market_signals(repo_name, raw_desc, intel["what_it_does"], all_sigs)
        rs = compute_rule_score(intel, stars=stars, forks=forks, cross_signal_count=len(cross_hits))
        if rs.get("track") == "discard_toy":
            continue
        cand_obj = {
            "code": cand_code,
            "pool_stage": "raw_pool",
            "source_repo": repo_name,
            "source_url": r["source_url"],
            "stars": stars,
            "forks": forks,
            "category_tag": rs["track_label"],
            "title": intel["plain_title"],
            "score": rs["total"],
            "score_detail": rs["score_detail"],
            "plain_what_to_do": intel["what_it_does"],
            "why_hot": intel["why_hot"],
            "ai_sharp_review": intel["disposal_advice"],
            "intel": intel,
            "rule_score": rs,
            "cross_signals": cross_hits,
            "evidence_ids": [r["id"], *[h["id"] for h in cross_hits[:4]]],
            "plan_48h": intel["disposal_advice"],
        }
        cand_path.write_text(json.dumps(cand_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        created += 1
        if created >= 1:  # 每次最多自动推选 1 个最高星未审新开源项目进入候选池，保证工作台精炼不泛滥
            break
    return created


def main():
    conn = radar_cli.get_conn()
    radar_cli.init_db(conn)
    sync_db_from_jsonl(conn, BASE_DIR, radar_cli.insert_signal)

    added = collect_dynamic_breakouts(conn)
    stats = radar_cli.clean_and_tag_signals(conn)
    dump_db_to_jsonl(conn, BASE_DIR)
    new_ideas = 0 if os.getenv("MR_SCOPE") == "market" else synthesize_emergent_ideas(conn, BASE_DIR)
    print(f"[AUTO-DISCOVER] 新增动态信号={added}, 总有效信号={stats['valid']}, 自动合成新候选立项={new_ideas}")


if __name__ == "__main__":
    main()
