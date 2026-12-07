#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
前沿技术雷达定向采集器 (Targeted Tech Radar)

改造原则：
1. 放弃盲扫全站总星榜（彻底告别 ansible / rustdesk / remote-jobs 等老牌存量仓库霸榜）；
2. 严控新锐度：GitHub 仅盯近 90 天内新建仓库（created:>90d），排除 awesome 列表与纯底层内核玩具；
3. 按团队实际需求分 3 个定向频道抓取：
   - capability_parts（能力零件池）：低延迟实时语音/TTS/VAD/WebRTC、端侧视觉/小模型、桌面挂件/桌宠、具身舵机控制
   - wrapper_biz（封装变现池）：面向非技术用户的音视频剪辑/字幕/动画、PDF/OCR/文档比对、跨境电商与工作流自动化
   - internal_eff（内部提效池）：Coding Agent / MCP / Harness / 自动化测试与部署工作流 + 近 30 天 Show HN 高赞工具
4. 记录 created_at / age_days / open_issues / fork_rate / topics，供 opportunity_scoring.py 做「4 问硬分析」。
"""

import datetime
import json
import os
import pathlib
import ssl
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List

from domain_libraries import technology_snapshot
from opportunity_scoring import (
    RADAR_CHANNEL_LABELS,
    TOY_OR_LEGACY_KEYWORDS,
    VALID_POSITIONINGS,
    extract_intel_with_llm,
    fetch_github_readme_excerpt,
)

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
OUT_JSON = BASE_DIR / "data" / "tech_radar.json"
SSL_CTX = ssl._create_unverified_context()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

MAX_REPO_AGE_DAYS = 180


def _github_headers() -> Dict[str, str]:
    headers = {"User-Agent": UA, "Accept": "application/vnd.github.v3+json"}
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _parse_age_days(iso_str: str, today: datetime.date) -> int:
    if not iso_str or len(iso_str) < 10:
        return -1
    try:
        d = datetime.date.fromisoformat(iso_str[:10])
        return max(0, (today - d).days)
    except Exception:
        return -1


def _is_low_value_repo(full_name: str, desc: str) -> bool:
    blob = f"{full_name} {desc}".lower()
    if "awesome-" in blob or full_name.lower().endswith("/awesome"):
        return True
    if not desc or len(desc.strip()) < 14:
        return True
    if any(k in blob for k in TOY_OR_LEGACY_KEYWORDS):
        return True
    return False


def fetch_github_targeted_repos(today: datetime.date | None = None) -> List[Dict[str, Any]]:
    """按 3 个定向能力频道抓取近 90 天内新建的高增速开源项目，彻底排除老旧存量仓库。"""
    today = today or datetime.date.today()
    since_90d = (today - datetime.timedelta(days=90)).strftime("%Y-%m-%d")
    since_45d = (today - datetime.timedelta(days=45)).strftime("%Y-%m-%d")

    # GitHub Search API 限制单条查询最多 5 个布尔操作符，每个频道拆成 2 条精炼短查询更稳更准
    channel_queries = [
        (
            "capability_parts",
            f"created:>{since_90d} (tts OR webrtc OR vad OR voice-agent) stars:>50",
            5,
        ),
        (
            "capability_parts",
            f"created:>{since_90d} (desktop-pet OR microduck OR lerobot OR local-ai) stars:>40",
            5,
        ),
        (
            "wrapper_biz",
            f"created:>{since_90d} (video-editor OR subtitle OR remotion OR dubbing) stars:>50",
            5,
        ),
        (
            "wrapper_biz",
            f"created:>{since_90d} (pdf-parser OR ocr OR invoice OR workflow) stars:>80",
            5,
        ),
        (
            "internal_eff",
            f"created:>{since_45d} (mcp-server OR coding-agent OR agent-skills) stars:>100",
            5,
        ),
        (
            "internal_eff",
            f"created:>{since_45d} (playwright OR harness OR claude-code) stars:>120",
            5,
        ),
    ]

    repos: Dict[str, Dict[str, Any]] = {}
    headers = _github_headers()

    for channel_key, query, per_page in channel_queries:
        data = None
        for attempt in range(2):
            try:
                url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
                    {"q": query, "sort": "stars", "order": "desc", "per_page": per_page}
                )
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=12, context=SSL_CTX) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                break
            except Exception as exc:
                if attempt == 0:
                    time.sleep(1.0)
                else:
                    print(f"[WARN] GitHub 定向抓取异常 ({channel_key}): {exc}")
        if not data:
            continue
        for item in data.get("items", []):
            full_name = item.get("full_name", "")
            if not full_name or full_name in repos:
                continue
            desc = (item.get("description") or "").strip()
            if _is_low_value_repo(full_name, desc):
                continue
            created_at = (item.get("created_at") or "")[:10]
            age_days = _parse_age_days(created_at, today)
            if age_days > MAX_REPO_AGE_DAYS:
                continue
            stars = int(item.get("stargazers_count") or 0)
            forks = int(item.get("forks_count") or 0)
            open_issues = int(item.get("open_issues_count") or 0)
            fork_rate = round(forks / stars * 100, 1) if stars > 0 else 0.0
            repos[full_name] = {
                "source": f"GitHub 定向新锐 · {RADAR_CHANNEL_LABELS[channel_key]}",
                "radar_channel": channel_key,
                "radar_channel_label": RADAR_CHANNEL_LABELS[channel_key],
                "name": full_name,
                "description": desc[:220],
                "stars": stars,
                "forks": forks,
                "fork_rate": fork_rate,
                "open_issues": open_issues,
                "created_at": created_at,
                "age_days": age_days,
                "topics": (item.get("topics") or [])[:8],
                "language": item.get("language") or "Multi",
                "url": item.get("html_url", f"https://github.com/{full_name}"),
                "updated_at": (item.get("pushed_at") or "")[:10],
                "category": RADAR_CHANNEL_LABELS[channel_key],
            }

    # 排序优先看“高新锐度 + Fork 实操率 + Star 体量”
    return sorted(
        repos.values(),
        key=lambda x: (x["stars"] * (1.0 + min(x["fork_rate"], 30.0) / 25.0)),
        reverse=True,
    )[:18]


def fetch_hn_show_tools(days: int = 30) -> List[Dict[str, Any]]:
    """通过 Hacker News Algolia API 抓取近 30 天高赞 Show HN 工具动态。"""
    items: List[Dict[str, Any]] = []
    cutoff_ts = int(time.time()) - days * 86400
    try:
        url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
            {
                "query": "Show HN AI tool voice video desktop agent",
                "tags": "show_hn",
                "numericFilters": f"points>40,created_at_i>{cutoff_ts}",
                "hitsPerPage": 6,
            }
        )
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        for hit in data.get("hits", []):
            title = (hit.get("title") or "").replace("Show HN:", "").strip()
            if not title:
                continue
            points = int(hit.get("points") or 0)
            comments = int(hit.get("num_comments") or 0)
            link = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
            created_at = (hit.get("created_at") or "")[:10]
            age_days = _parse_age_days(created_at, datetime.date.today())
            items.append(
                {
                    "source": "Hacker News (近30天 Show HN)",
                    "radar_channel": "internal_eff",
                    "radar_channel_label": RADAR_CHANNEL_LABELS["internal_eff"],
                    "name": title,
                    "description": f"{title}（HN {points} 赞 / {comments} 条讨论）",
                    "stars": points,
                    "forks": comments,
                    "fork_rate": round(comments / points * 100, 1) if points > 0 else 0.0,
                    "open_issues": comments,
                    "created_at": created_at,
                    "age_days": age_days,
                    "topics": ["show_hn"],
                    "language": "Web/CLI",
                    "url": link,
                    "updated_at": created_at,
                    "category": "海外独立工具风向",
                }
            )
    except Exception as exc:
        print(f"[WARN] Hacker News 抓取异常: {exc}")
    return items


def enrich_items_with_llm_cache(items: List[Dict[str, Any]], prev_items: List[Dict[str, Any]]) -> int:
    """复用已有 llm_intel 缓存；仅对未分析的新项目在配置了 DEEPSEEK_API_KEY 时拉取 README 并调用模型分析。"""
    prev_cache: Dict[str, Dict[str, Any]] = {}
    for p in prev_items:
        cached = p.get("llm_intel")
        if isinstance(cached, dict) and cached.get("positioning") in VALID_POSITIONINGS and cached.get("cost_reduction"):
            prev_cache[str(p.get("name") or "").lower()] = cached

    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    llm_calls = 0
    for it in items:
        key = str(it.get("name") or "").lower()
        if key in prev_cache:
            it["llm_intel"] = prev_cache[key]
            continue
        if not api_key:
            continue
        name = it.get("name") or ""
        readme = fetch_github_readme_excerpt(name) if ("/" in name and "github.com" in str(it.get("url", ""))) else ""
        intel = extract_intel_with_llm(
            name,
            it.get("description") or "",
            readme=readme,
            topics=it.get("topics") or [],
            stars=int(it.get("stars") or 0),
            forks=int(it.get("forks") or 0),
            open_issues=int(it.get("open_issues") or 0),
            age_days=int(it.get("age_days") if it.get("age_days") is not None else -1),
            explicit_channel=str(it.get("radar_channel") or ""),
        )
        if str(intel.get("extract_mode", "")).startswith("llm:"):
            it["llm_intel"] = intel
            llm_calls += 1
    return llm_calls


def main():
    prev_items = json.loads(OUT_JSON.read_text(encoding="utf-8")).get("items", []) if OUT_JSON.exists() else []
    gh_list = fetch_github_targeted_repos()
    hn_list = fetch_hn_show_tools()
    all_items = gh_list + hn_list
    if all_items:
        llm_calls = enrich_items_with_llm_cache(all_items, prev_items)
        technology_snapshot(BASE_DIR, all_items, replace=True)
        print(f"[TECH-RADAR] 定向刷新完成：GitHub近90天新锐={len(gh_list)}, Show HN近30天={len(hn_list)}, DeepSeek新分析={llm_calls} -> 已写入 {OUT_JSON}")
    else:
        print("[TECH-RADAR] 本轮未拉取到新数据（可能网络受限），保留现有 data/tech_radar.json 不覆盖。")


if __name__ == "__main__":
    main()
