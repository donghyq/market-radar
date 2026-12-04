#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
商机筛选漏斗与规则算分引擎 (AI 抽客观标签与白话情报 + 固定规则硬算分 + 需求×技术交叉印证)

职责切分：
1. AI / 规则提取层（可选调用环境变量 DEEPSEEK_API_KEY，零 Key 时自动降级为确定性 README 抽取，永不写死 Key）：
   - 提取客观离散标签：target_audience / delivery_form / compliance_risk / pet_line_fit
   - 生成白话情报卡片：plain_title / what_it_does / why_hot / disposal_advice（禁止套壳废话）
2. Python 规则算分层（100% 可复现、可调参）：
   - 需求与热度分（30分）：按 Stars、Fork率及「跨渠道市场信号碰撞数」给分；
     硬封顶规则：只有单条 GitHub 信号且无市场端印证时，总分封顶 65 分，防止自动抓的英文仓霸榜！
   - 人群与变现分（30分）：C端大众/中小B 给高分，纯开发者降权并分流为向内提效；
   - 交付成本分（20分）：Web/SaaS/桌面GUI/脚本易封装给高分，底层内核/驱动给低分；
   - 主线战略加分（20分）：命中「AI 灵魂宠物」主线（端侧语音、桌宠、Agent、具身硬件）加分；
   - 合规标注与分流门控：compliance_risk == "高" 标红风险并拦截出主候选榜（仍留在原料池可查，绝不删数据）。
3. 漏斗分层输出：
   - main_board：进入主候选榜的高信噪比项目；
   - raw_pool：技术原料池（自动抓到的开源项目默认留在这里，按规则算分与双轨分流，需过线或人工晋级才入主榜）；
   - daily_brief：每次构建生成的「Top 3 重点增量简报」。
"""

import base64
import json
import os
import pathlib
import re
import ssl
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

SSL_CTX = ssl._create_unverified_context()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

PET_LINE_KEYWORDS = (
    "microduck", "duck", "pet", "桌宠", "桌面宠物", "伴侣", "陪伴", "具身", "mujoco",
    "lerobot", "esp32", "servo", "舵机", "tts", "voice", "语音", "audio", "godot",
    "idle", "挂机", "agent", "memory", "记忆", "harness", "codex", "deepseek",
)
HIGH_RISK_KEYWORDS = (
    "grand theft auto", "gta vi", "gta 6", "switch games", "xbox series", "recompilation",
    "reimplement", "mobilegestalt", "jailbreak", "crack", "pirat", "凭据提取", "宽带密码",
)
MID_RISK_KEYWORDS = ("scrape", "crawler", "bypass", "anti-detect", "逆向", "爬虫")
CONSUMER_OR_SMB_KEYWORDS = (
    "video", "image", "photo", "pdf", "doc", "excel", "invoice", "resume", "study",
    "game", "pet", "design", "audio", "music", "note", "calendar", "shop", "ecommerce",
    "视频", "图片", "文档", "学习", "报价", "标书", "电商", "带货", "宠物", "游戏", "律师",
)
DEV_ONLY_KEYWORDS = (
    "compiler", "kernel", "driver", "shader", "dxil", "arm64", "rust", "profiler",
    "portwatch", "kubernetes", "docker", "terminal", "cli", "sdk", "framework", "linter",
    "debugger", "emulator", "compatibility layer", "git worktree", "ansible", "it automation", "devops", "fleet of bots", "coding agent", "claude code",
)


def fetch_github_readme_excerpt(repo_full_name: str, max_chars: int = 2400) -> str:
    """抓取 GitHub 仓库 README 前 max_chars 字，用于生成白话情报卡片"""
    if not repo_full_name or "/" not in repo_full_name:
        return ""
    headers = {"User-Agent": UA, "Accept": "application/vnd.github.v3+json"}
    gh_tok = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or ""
    if gh_tok:
        headers["Authorization"] = f"Bearer {gh_tok}"
    try:
        url = f"https://api.github.com/repos/{repo_full_name}/readme"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        raw = base64.b64decode(data.get("content", "")).decode("utf-8", errors="ignore")
        cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", raw)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:max_chars]
    except Exception:
        return ""


def heuristic_extract_tags(name: str, desc: str, readme: str = "", topics: Optional[List[str]] = None) -> Dict[str, str]:
    """无 API Key 时的确定性回退抽取器（同样产出严格枚举标签与人话摘要，绝不写套壳废话）"""
    short = name.split("/")[-1]
    blob = f"{name} {desc} {readme[:800]} {' '.join(topics or [])}".lower()

    if any(k in blob for k in HIGH_RISK_KEYWORDS):
        risk = "高（版权/模拟器/系统破解）"
    elif any(k in blob for k in MID_RISK_KEYWORDS):
        risk = "中（爬虫/平台风控）"
    else:
        risk = "无"

    if any(k in blob for k in ("web", "saas", "dashboard", "app", "browser", "tracker")):
        form = "Web/SaaS"
    elif any(k in blob for k in ("desktop", "tray", "gui", "mac", "windows", "godot", "desktop pet")):
        form = "桌面GUI"
    elif any(k in blob for k in ("kernel", "driver", "recompil", "shader", "emulator", "arm64", "compatibility layer", "firmware")):
        form = "底层内核或开发库"
    else:
        form = "CLI脚本"

    dev_hits = sum(1 for k in DEV_ONLY_KEYWORDS if k in blob)
    biz_hits = sum(1 for k in CONSUMER_OR_SMB_KEYWORDS if k in blob)
    if biz_hits >= 2 and dev_hits <= 1:
        audience = "C端大众" if any(k in blob for k in ("game", "pet", "study", "music", "photo", "桌宠", "游戏")) else "中小B行业"
    elif dev_hits >= 1 or form in ("底层内核或开发库", "CLI脚本"):
        audience = "纯开发者"
    else:
        audience = "中小B行业"

    if any(k in blob for k in ("microduck", "桌宠", "desktop pet", "lerobot", "mujoco", "esp32", "voice", "tts", "godot")):
        pet_fit = "直接可复用"
    elif any(k in blob for k in ("agent", "harness", "memory", "mcp", "codex", "deepseek", "workflow")):
        pet_fit = "间接相关"
    else:
        pet_fit = "无关"

    clean_desc = re.sub(r"\s+", " ", (desc or "").strip())
    if not clean_desc or clean_desc == "暂无描述":
        clean_desc = f"开源仓库 {name}，具体用途见项目主页说明。"

    if risk.startswith("高"):
        disposal = "存在明显版权或平台风控风险，仅作技术原理观察或周边流量参考，不进入主商业候选榜。"
    elif pet_fit == "直接可复用":
        disposal = "与团队「AI 灵魂宠物」主线高度相关，建议研发优先拉取实测，评估直接复用核心模块。"
    elif audience == "纯开发者":
        disposal = "偏极客或底层开发工具，对外直接卖钱受众窄，归入「研发提效参考池」按需自用。"
    else:
        disposal = f"面向{audience}有潜在痛点切口，建议先在闲鱼/小红书检索同类求助帖与报价，有需求印证再晋级主榜。"

    scene_label = {
        "C端大众": "大众工具",
        "中小B行业": "效率工具",
        "纯开发者": "开发工具",
    }[audience]
    if risk.startswith("高"):
        scene_label = "高风险观察"
    elif pet_fit == "直接可复用":
        scene_label = "主线技术参考"

    title_snip = re.sub(r"\s+\S*$", "", clean_desc[:34]) if (len(clean_desc) > 34 and clean_desc[:34].isascii()) else clean_desc[:28]
    title_snip = title_snip.rstrip(".,;，。-")
    return {
        "target_audience": audience,
        "delivery_form": form,
        "compliance_risk": risk,
        "pet_line_fit": pet_fit,
        "plain_title": f"{scene_label} · {title_snip}（{short}）",
        "what_it_does": clean_desc[:120],
        "why_hot": "近期在 GitHub 社区获得高星关注，反映一线开发者与极客的真实兴趣点。",
        "disposal_advice": disposal,
        "extract_mode": "rule_fallback",
    }


def extract_intel_with_llm(
    name: str,
    desc: str,
    readme: str = "",
    topics: Optional[List[str]] = None,
    stars: int = 0,
    forks: int = 0,
) -> Dict[str, str]:
    """
    通过环境变量 DEEPSEEK_API_KEY 调用 OpenAI 兼容接口（temperature=0 + 严格 JSON），
    仅抽取客观标签与白话情报，不让模型主观打总分。未配置 Key 时自动回退为规则抽取。
    """
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return heuristic_extract_tags(name, desc, readme, topics)

    api_base = os.getenv("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1").strip()
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()

    prompt = (
        "你是产品与技术情报分析员。请阅读以下开源项目信息，严格输出一个 JSON 对象，禁止输出任何额外文字或套话。\n"
        "禁止出现“本土化工具/服务封装”“存在信息差红利”等万金油模板句。\n"
        "JSON 必须且仅包含以下 8 个字符串键：\n"
        '1. "target_audience": 只能从 ["C端大众", "中小B行业", "纯开发者"] 中选一个\n'
        '2. "delivery_form": 只能从 ["Web/SaaS", "桌面GUI", "CLI脚本", "底层内核或开发库"] 中选一个\n'
        '3. "compliance_risk": 只能从 ["无", "中（灰产/爬虫）", "高（盗版/模拟器/侵权）"] 中选一个\n'
        '4. "pet_line_fit": 与「AI灵魂桌宠 / Microduck具身机器人 / 端侧语音记忆」主线的契合度，只能从 ["直接可复用", "间接相关", "无关"] 中选一个\n'
        '5. "plain_title": 人话短标题，格式 "[场景/人群] · [核心动作]（原仓库名）"，不超过 28 字\n'
        '6. "what_it_does": 30~60 字大白话说明输入是什么、输出是什么、解决了什么旧痛点\n'
        '7. "why_hot": 20~40 字结合内容提炼近期走红原因\n'
        '8. "disposal_advice": 30~60 字针对性处置建议（二选一：具体去哪测需求，或直言纯底层工具不适合对外卖钱仅作研发参考）\n\n'
        f"项目名: {name}\nStars: {stars} / Forks: {forks}\nTopics: {', '.join(topics or [])}\n"
        f"Description: {desc}\nREADME 节选: {readme[:2000]}"
    )

    try:
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=api_base, timeout=20.0)
        resp = client.chat.completions.create(
            model=model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "只返回合法 JSON，字段值严格遵守给定枚举。"},
                {"role": "user", "content": prompt},
            ],
        )
        parsed = json.loads(resp.choices[0].message.content)
        valid_aud = {"C端大众", "中小B行业", "纯开发者"}
        valid_form = {"Web/SaaS", "桌面GUI", "CLI脚本", "底层内核或开发库"}
        valid_risk = {"无", "中（灰产/爬虫）", "高（盗版/模拟器/侵权）"}
        valid_fit = {"直接可复用", "间接相关", "无关"}
        fallback = heuristic_extract_tags(name, desc, readme, topics)
        return {
            "target_audience": parsed.get("target_audience") if parsed.get("target_audience") in valid_aud else fallback["target_audience"],
            "delivery_form": parsed.get("delivery_form") if parsed.get("delivery_form") in valid_form else fallback["delivery_form"],
            "compliance_risk": parsed.get("compliance_risk") if parsed.get("compliance_risk") in valid_risk else fallback["compliance_risk"],
            "pet_line_fit": parsed.get("pet_line_fit") if parsed.get("pet_line_fit") in valid_fit else fallback["pet_line_fit"],
            "plain_title": str(parsed.get("plain_title") or fallback["plain_title"])[:50],
            "what_it_does": str(parsed.get("what_it_does") or fallback["what_it_does"])[:160],
            "why_hot": str(parsed.get("why_hot") or fallback["why_hot"])[:120],
            "disposal_advice": str(parsed.get("disposal_advice") or fallback["disposal_advice"])[:160],
            "extract_mode": f"llm:{model}",
        }
    except Exception:
        return heuristic_extract_tags(name, desc, readme, topics)


def match_market_signals(
    repo_name: str,
    desc: str,
    what_it_does: str,
    signals: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    打通「需求端（市场信号库） × 技术端（开源项目）」交叉印证：
    只匹配非 GitHub 来源的有效市场需求信号（闲鱼/小红书/AppStore/B站/微信/V2EX）。
    """
    short = repo_name.split("/")[-1].lower()
    raw_text = f"{repo_name} {desc} {what_it_does}".lower()

    # 提取高区分度中英文关键词（过滤泛词）
    stop = {"the", "and", "for", "with", "your", "that", "this", "from", "open", "source", "tool", "app", "code", "run", "runs", "free", "based", "local", "using", "agent", "model", "data"}
    tokens = [t for t in re.findall(r"[a-z0-9]{4,}|[\u4e00-\u9fff]{2,4}", raw_text) if t not in stop]
    # 优先保留仓库短名与高业务指向词
    key_terms = []
    if len(short) >= 4 and short not in stop:
        key_terms.append(short)
    for t in tokens:
        if t not in key_terms:
            key_terms.append(t)
        if len(key_terms) >= 8:
            break

    matched = []
    seen_channels = set()
    for s in signals:
        if s.get("is_noise") or s.get("record_type") == "comment":
            continue
        ch = str(s.get("channel") or "")
        if "GitHub" in ch:
            continue
        hay = f"{s.get('title', '')} {s.get('content', '')} {s.get('category', '')}".lower()
        hit_terms = [t for t in key_terms if t in hay]
        if (len(short) >= 5 and short in hay) or len(hit_terms) >= 2:
            matched.append({
                "id": s.get("id"),
                "display_id": s.get("display_id") or f"S{s.get('id')}",
                "channel": ch,
                "title": str(s.get("title") or "")[:60],
                "hit_terms": hit_terms[:3],
            })
            seen_channels.add(ch)
            if len(matched) >= 6:
                break
    return matched


def compute_rule_score(
    tags: Dict[str, str],
    stars: int = 0,
    forks: int = 0,
    cross_signal_count: int = 0,
) -> Dict[str, Any]:
    """
    100% 可复现的固定规则算分引擎（满分 100）：
    - 需求与热度分（30分）：Stars + Fork率 + 跨渠道市场信号碰撞数
    - 人群与变现分（30分）：C端大众=28 / 中小B行业=26 / 纯开发者=10
    - 交付成本分（20分）：Web/SaaS=18 / 桌面GUI=16 / CLI脚本=14 / 底层内核或开发库=6
    - 主线战略加分（20分）：直接可复用=20 / 间接相关=10 / 无关=0
    - 硬门控规则：
      1) 合规风险 == 高 -> 拦截出主榜 (blocked_reason)，保留在原料池标红风险；
      2) cross_signal_count == 0（仅有单条 GitHub 信号，无市场需求端印证）-> 总分硬封顶 65 分！
    """
    fork_rate = (forks / stars) if stars > 0 else 0.0
    star_pts = 14 if stars >= 5000 else (11 if stars >= 2000 else (8 if stars >= 500 else 5))
    fork_pts = 6 if fork_rate >= 0.12 else (4 if fork_rate >= 0.06 else 2)
    cross_pts = min(10, cross_signal_count * 4)
    demand_score = min(30, star_pts + fork_pts + cross_pts)

    aud_table = {"C端大众": 28, "中小B行业": 26, "纯开发者": 10}
    aud_score = aud_table.get(tags.get("target_audience", "纯开发者"), 10)

    form_table = {"Web/SaaS": 18, "桌面GUI": 16, "CLI脚本": 14, "底层内核或开发库": 6}
    delivery_score = form_table.get(tags.get("delivery_form", "CLI脚本"), 10)

    fit_table = {"直接可复用": 20, "间接相关": 10, "无关": 0}
    strategy_score = fit_table.get(tags.get("pet_line_fit", "无关"), 0)

    raw_total = demand_score + aud_score + delivery_score + strategy_score
    capped = False
    cap_reason = ""
    total = raw_total

    if cross_signal_count == 0 and total > 65:
        total = 65
        capped = True
        cap_reason = "无社媒/交易端需求印证，规则硬封顶 65 分"

    risk = tags.get("compliance_risk", "无")
    blocked = risk.startswith("高")
    block_reason = f"触发合规门控（{risk}），不进入主商业候选榜" if blocked else ""

    # 双轨分流归属
    if blocked:
        track = "risk_watch"
        track_label = "高风险观察（不入主榜）"
        pool_stage = "raw_pool"
    elif tags.get("pet_line_fit") == "直接可复用":
        track = "pet_mainline"
        track_label = "灵魂宠物主线技术轨"
        pool_stage = "raw_pool" if cross_signal_count == 0 else "eligible_main"
    elif tags.get("target_audience") == "纯开发者":
        track = "internal_dev"
        track_label = "研发向内提效参考"
        pool_stage = "raw_pool"
    elif total >= 72 and cross_signal_count >= 1:
        track = "cashflow_fast"
        track_label = "现金流快变现轨"
        pool_stage = "eligible_main"
    else:
        track = "raw_watch"
        track_label = "技术原料池观察"
        pool_stage = "raw_pool"

    return {
        "total": total,
        "raw_total": raw_total,
        "capped": capped,
        "cap_reason": cap_reason,
        "blocked": blocked,
        "block_reason": block_reason,
        "track": track,
        "track_label": track_label,
        "pool_stage": pool_stage,
        "breakdown": {
            "需求与热度": f"{demand_score}/30",
            "人群与变现": f"{aud_score}/30",
            "交付成本": f"{delivery_score}/20",
            "主线契合度": f"{strategy_score}/20",
        },
        "score_detail": f"需求与热度 {demand_score}/30 · 人群与变现 {aud_score}/30 · 交付成本 {delivery_score}/20 · 主线契合度 {strategy_score}/20",
    }


def evaluate_raw_pool_item(
    item: Dict[str, Any],
    signals: List[Dict[str, Any]],
    fetch_readme: bool = False,
) -> Dict[str, Any]:
    name = item.get("name") or item.get("author_or_app") or ""
    desc = item.get("description") or item.get("content") or ""
    stars = int(item.get("stars") or 0)
    forks = int(item.get("forks") or 0)
    topics = item.get("topics") or []

    readme = fetch_github_readme_excerpt(name) if (fetch_readme and "/" in name and "github.com" in str(item.get("url", ""))) else ""
    intel = extract_intel_with_llm(name, desc, readme=readme, topics=topics, stars=stars, forks=forks)
    cross_hits = match_market_signals(name, desc, intel["what_it_does"], signals)
    scoring = compute_rule_score(intel, stars=stars, forks=forks, cross_signal_count=len(cross_hits))

    return {
        **item,
        "intel": intel,
        "cross_signals": cross_hits,
        "rule_score": scoring,
    }


def build_daily_top3_brief(
    main_projects: List[Dict[str, Any]],
    raw_pool: List[Dict[str, Any]],
    signals: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """生成首页置顶的「Top 3 重点增量简报」，3 分钟拍板今天测哪个"""
    # 1. 优先推荐的主榜项目（前 2 个最高分）
    top_main = sorted(main_projects, key=lambda x: x.get("score", 0), reverse=True)[:2]

    # 2. 原料池中「跨渠道碰撞命中」或「灵魂宠物主线直接可复用」的最高分技术项目
    cross_promoted = [
        r for r in raw_pool
        if not (r.get("rule_score") or {}).get("blocked")
        and (len(r.get("cross_signals") or []) > 0 or (r.get("intel") or {}).get("pet_line_fit") == "直接可复用")
    ]
    cross_promoted.sort(key=lambda x: (len(x.get("cross_signals") or []), (x.get("rule_score") or {}).get("total", 0)), reverse=True)

    # 3. 统计被规则拦截/分流的数量
    blocked_items = [r for r in raw_pool if (r.get("rule_score") or {}).get("blocked")]
    dev_only_items = [r for r in raw_pool if (r.get("rule_score") or {}).get("track") == "internal_dev"]

    highlights = []
    for p in top_main:
        highlights.append({
            "kind": "主榜优先验证",
            "code": p.get("code"),
            "title": p.get("title"),
            "score": p.get("score"),
            "reason": (p.get("ai_sharp_review") or p.get("plain_what_to_do") or "")[:90],
        })
    if cross_promoted:
        top_tech = cross_promoted[0]
        rs = top_tech.get("rule_score") or {}
        intel = top_tech.get("intel") or {}
        highlights.append({
            "kind": "需求×技术碰撞" if top_tech.get("cross_signals") else "灵魂宠物主线技术",
            "code": top_tech.get("code") or top_tech.get("name"),
            "title": intel.get("plain_title") or top_tech.get("name"),
            "score": rs.get("total", 0),
            "reason": intel.get("disposal_advice") or intel.get("what_it_does") or "",
            "url": top_tech.get("url", ""),
        })

    return {
        "highlights": highlights[:3],
        "stats": {
            "main_board_count": len(main_projects),
            "raw_pool_count": len(raw_pool),
            "cross_matched_count": sum(1 for r in raw_pool if r.get("cross_signals")),
            "pet_line_count": sum(1 for r in raw_pool if (r.get("intel") or {}).get("pet_line_fit") == "直接可复用"),
            "blocked_high_risk_count": len(blocked_items),
            "internal_dev_count": len(dev_only_items),
            "total_signals": len([s for s in signals if s.get("record_type") != "comment"]),
        },
        "blocked_names": [r.get("name") for r in blocked_items[:5]],
    }
