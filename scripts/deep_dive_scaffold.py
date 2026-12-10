#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
立项深挖配置生成与增量更新脚本。

供网页端一键新建立项深挖（.github/workflows/deep_dive.yml）或本地命令行调用：
- action=refresh：不改动配置，直接返回，交给 project_deep_dive.py 刷新所有方向数据；
- action=create ：按表单入参生成或原地更新 config/project_deep_dives/<slug>.json，
  配置 DEEPSEEK_API_KEY 时自动补全英文 GitHub 检索词、红线规则、买单规律与首版取舍初稿；
  未配置或接口异常时回退到结构化中文默认模板，不阻塞流程。
"""

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from collab_utils import atomic_text

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config" / "project_deep_dives"

DEFAULT_EXCLUDE_KEYWORDS = [
    "招聘",
    "股票",
    "融资",
    "股权",
    "训练营",
    "课程",
]

DEFAULT_QUOTE_REJECT = [
    "奖励这条评论",
    "牛子",
    "增长2cm",
    "点赞.*增长",
]


def parse_keywords(raw, max_items=20):
    if isinstance(raw, list):
        items = [str(x or "") for x in raw]
    elif isinstance(raw, str):
        items = re.split(r"[,，、;\n\r]+", raw)
    else:
        items = []
    seen = set()
    result = []
    for piece in items:
        cleaned = piece.strip()[:60]
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= max_items:
            break
    return result


def parse_steam_apps(raw, max_items=10):
    if isinstance(raw, list):
        text = "\n".join(str(x or "") for x in raw)
    else:
        text = str(raw or "")
    seen = set()
    ids = []
    for token in re.split(r"[\s,，、;]+", text):
        item = token.strip()
        if not item:
            continue
        match = re.search(r"store\.steampowered\.com/app/(\d+)", item, re.I)
        if not match and re.fullmatch(r"\d{3,10}", item):
            match = re.fullmatch(r"(\d{3,10})", item)
        if not match:
            continue
        appid = int(match.group(1))
        if appid <= 0 or appid in seen:
            continue
        seen.add(appid)
        ids.append(appid)
        if len(ids) >= max_items:
            break
    return ids


def make_project_code(raw_code, title):
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", str(raw_code or "").strip())[:32]
    if cleaned:
        return cleaned
    day = datetime.datetime.now().strftime("%Y%m%d")
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:4].upper()
    return f"DEEP-{day}-{digest}"


def make_slug(project_code, title):
    base = re.sub(r"[^a-z0-9]+", "-", project_code.lower()).strip("-")
    if base:
        return base[:48]
    ascii_title = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if ascii_title:
        return ascii_title[:48]
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
    return f"dir-{digest}"


def find_existing_config(config_dir, project_code):
    for path in sorted(pathlib.Path(config_dir).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("project_code") == project_code:
            return path, data
    return None, None


def default_github_queries(keywords, title):
    queries = []
    for kw in keywords[:3]:
        q = kw.strip()
        if not q:
            continue
        queries.append({"query": f"{q} stars:>20", "intent": f"围绕「{q}」的开源参考", "take": 3})
    if not queries:
        queries.append({"query": f"{title[:24]} stars:>20", "intent": "相关开源项目参考", "take": 4})
    return queries


def default_redline_rules():
    return [
        {
            "id": "perf_and_stability",
            "title": "稳定性、崩溃与资源占用不能拖后腿",
            "detail": "高频工具或常驻软件的差评往往集中在卡顿、崩溃、耗电和退出残留，首版须守住基础体验底线。",
            "match": ["卡", "崩溃", "闪退", "占用", "CPU", "内存", "bug", "BUG"],
        },
        {
            "id": "pricing_trust",
            "title": "收费方式要透明，避免套路式订阅或突然锁功能",
            "detail": "先免费引流后强制付费、自动续费难取消或核心能力被拆卖，会直接触发差评反噬。",
            "match": ["收费", "订阅", "续费", "付费", "free", "paid", "DLC", "锁"],
        },
        {
            "id": "workflow_friction",
            "title": "交互不能反向打断用户主任务",
            "detail": "配置复杂、弹窗轰炸或强迫完成无关步骤，会让用户迅速卸载。",
            "match": ["复杂", "繁琐", "弹窗", "打扰", "引导", "强制", "难用"],
        },
    ]


def default_pay_rules():
    return [
        {
            "id": "clear_value",
            "title": "用户只为省时间、减焦虑或明确结果买单",
            "detail": "首版把核心场景打穿，用最小功能组合换取第一批真实付款验证。",
            "match": ["好用", "省事", "效率", "专注", "方便", "值得", "推荐"],
            "price_anchor_from": "steam_paid_range",
        },
        {
            "id": "low_friction_entry",
            "title": "低门槛体验加清晰定价更容易促成首单",
            "detail": "明码标价、无隐藏扣费，再配合高辨识度增值包或扩展内容拉高客单。",
            "match": ["买断", "便宜", "实惠", "性价比", "皮肤", "扩展", "模板"],
        },
    ]


def default_product_decisions(title, target_user, conclusion):
    return {
        "target_user": target_user or f"对「{title}」有明确痛点且愿意为省时或体验付费的核心用户。",
        "pricing_anchor": "首版以低门槛买断或明确单次付费为主，先验证前 10 笔真实成交，再考虑增值扩展。",
        "core_wedge": [
            conclusion or f"聚焦「{title}」最核心的单一刚需场景，一周内做出可演示原型。",
            "尽量复用现成开源组件或低成本工作流，避免首版重研发。",
        ],
        "do_list": [
            "首版只保留 1~3 个核心能力，把主流程做到可录屏演示",
            "在目标用户聚集社区发实机演示，先拿真实咨询与预约",
        ],
        "dont_list": [
            "不做大而全的平台化后台，不在验证付费前铺重运营",
            "不做诱导订阅或先免费后突然锁死老用户的定价切换",
        ],
        "perf_redlines": [
            "核心流程冷启动与响应无明显卡顿",
            "无隐私越权收集，安装与退出干净",
        ],
        "validation_ledger": [
            {
                "stage": "素材",
                "target": "2 条 20 秒实机演示短片，发 B 站、V2EX、小红书",
                "metric": "渠道全部发布并留存可访问链接",
                "status": "待回填",
                "current": "",
            },
            {
                "stage": "意向",
                "target": "预约与咨询数",
                "metric": "不少于 20 条留下联系方式的真实咨询",
                "status": "待回填",
                "current": "",
            },
            {
                "stage": "付费",
                "target": "首批真实付费笔数",
                "metric": "不少于 10 笔真实付款",
                "status": "待回填",
                "current": "",
            },
        ],
    }


def extract_json_object(text):
    text = str(text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def enrich_with_deepseek(title, conclusion, target_user, keywords, steam_apps):
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return None
    api_base = os.environ.get("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1").rstrip("/")
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"

    prompt = (
        "你是独立产品与商业研究分析师。请根据以下立项简报，生成一个严格的 JSON 对象（不要输出多余文字），"
        "用于驱动自动化市场深挖配置：\n"
        f"- 方向名称：{title}\n"
        f"- 方向定位：{conclusion or '（未填，请帮我提炼一句克制、具体、可执行的产品定位）'}\n"
        f"- 目标用户：{target_user or '（未填，请具体描述）'}\n"
        f"- 关注关键词：{', '.join(keywords)}\n"
        f"- Steam 对标 AppID：{steam_apps or '无'}\n\n"
        "JSON 字段要求：\n"
        "{\n"
        '  "conclusion": "一句话产品定位，不写空话",\n'
        '  "github_queries": [{"query": "英文 GitHub 检索词，带 stars:>20", "intent": "中文检索目的", "take": 3}],\n'
        '  "redline_rules": [{"id": "ascii_id", "title": "红线标题", "detail": "具体解释", "match": ["关键词1","关键词2"]}],\n'
        '  "pay_rules": [{"id": "ascii_id", "title": "买单规律标题", "detail": "具体解释", "match": ["关键词1","关键词2"]}],\n'
        '  "product_decisions": {\n'
        '    "target_user": "具体目标用户",\n'
        '    "pricing_anchor": "克制的定价策略建议",\n'
        '    "core_wedge": ["首版核心组合1", "首版核心组合2"],\n'
        '    "do_list": ["首版聚焦做1", "首版聚焦做2"],\n'
        '    "dont_list": ["坚决不做1", "坚决不做2"],\n'
        '    "perf_redlines": ["性能或体验硬红线1", "性能或体验硬红线2"]\n'
        "  }\n"
        "}\n"
        "要求：github_queries 给 2~3 条精准英文检索词（避免中文搜不到仓库）；redline_rules 给 3~4 条；pay_rules 给 2~3 条；中文平实克制，不用营销词和 emoji。"
    )
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "只返回合法 JSON 对象，使用平实克制的中文。"},
                {"role": "user", "content": prompt},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")

    request = urllib.request.Request(
        f"{api_base}/chat/completions",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "market-radar-deep-dive-scaffold/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            raw = json.loads(response.read().decode("utf-8", errors="ignore"))
        content = raw["choices"][0]["message"]["content"]
        return extract_json_object(content)
    except (urllib.error.URLError, OSError, KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
        return None


def valid_rule_list(items, min_count=1):
    cleaned = []
    if not isinstance(items, list):
        return []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        detail = str(item.get("detail") or "").strip()
        match = [str(m).strip() for m in (item.get("match") or []) if str(m).strip()]
        if not title or not detail or not match:
            continue
        rid = re.sub(r"[^a-z0-9_-]", "", str(item.get("id") or f"rule_{idx+1}").lower()) or f"rule_{idx+1}"
        entry = {"id": rid, "title": title, "detail": detail, "match": match[:10]}
        if item.get("price_anchor_from"):
            entry["price_anchor_from"] = str(item["price_anchor_from"])
        cleaned.append(entry)
    return cleaned if len(cleaned) >= min_count else []


def valid_github_queries(items):
    cleaned = []
    if not isinstance(items, list):
        return []
    for item in items[:4]:
        if not isinstance(item, dict):
            continue
        query = str(item.get("query") or "").strip()
        if not query:
            continue
        intent = str(item.get("intent") or "相关开源项目参考").strip()
        take = int(item.get("take") or 3)
        cleaned.append({"query": query, "intent": intent, "take": max(1, min(take, 5))})
    return cleaned


def scaffold_direction(payload, config_dir=CONFIG_DIR, *, use_llm=True):
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ValueError("缺少必填字段 title")
    keywords = parse_keywords(payload.get("keywords"), 20)
    if not keywords:
        raise ValueError("缺少必填字段 keywords")

    project_code = make_project_code(payload.get("project_code"), title)
    conclusion = str(payload.get("conclusion") or "").strip()
    target_user = str(payload.get("target_user") or "").strip()
    steam_apps = parse_steam_apps(payload.get("steam_apps"), 10)

    config_dir = pathlib.Path(config_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    existing_path, existing = find_existing_config(config_dir, project_code)

    slug = (existing or {}).get("slug") or make_slug(project_code, title)
    target_path = existing_path or (config_dir / f"{slug}.json")

    llm_data = enrich_with_deepseek(title, conclusion, target_user, keywords, steam_apps) if use_llm else None

    existing_benchmarks = {
        int(item["appid"]): item
        for item in ((existing or {}).get("steam_benchmarks") or [])
        if isinstance(item, dict) and item.get("appid")
    }
    steam_benchmarks = []
    for appid in steam_apps:
        if appid in existing_benchmarks:
            steam_benchmarks.append(existing_benchmarks[appid])
        else:
            steam_benchmarks.append(
                {
                    "appid": appid,
                    "note": "",
                    "business_model": "待补充",
                    "takeaway": "由网页端提交的 Steam 对标产品，价格与评价数据已自动抓取。",
                }
            )
    if not steam_benchmarks and existing and existing.get("steam_benchmarks"):
        steam_benchmarks = existing["steam_benchmarks"]

    github_queries = (
        valid_github_queries((llm_data or {}).get("github_queries"))
        or (existing or {}).get("github_queries")
        or default_github_queries(keywords, title)
    )
    redline_rules = (
        valid_rule_list((llm_data or {}).get("redline_rules"))
        or (existing or {}).get("redline_rules")
        or default_redline_rules()
    )
    pay_rules = (
        valid_rule_list((llm_data or {}).get("pay_rules"))
        or (existing or {}).get("pay_rules")
        or default_pay_rules()
    )
    if pay_rules and steam_benchmarks and not any(r.get("price_anchor_from") for r in pay_rules):
        pay_rules[0]["price_anchor_from"] = "steam_paid_range"

    base_decisions = default_product_decisions(title, target_user, conclusion)
    llm_decisions = (llm_data or {}).get("product_decisions")
    if isinstance(llm_decisions, dict):
        for key in ("target_user", "pricing_anchor"):
            val = str(llm_decisions.get(key) or "").strip()
            if val and not (key == "target_user" and target_user):
                base_decisions[key] = val
        for key in ("core_wedge", "do_list", "dont_list", "perf_redlines"):
            arr = [str(x).strip() for x in (llm_decisions.get(key) or []) if str(x).strip()]
            if arr:
                base_decisions[key] = arr[:5]
    if existing and isinstance(existing.get("product_decisions"), dict):
        old_ledger = existing["product_decisions"].get("validation_ledger")
        if isinstance(old_ledger, list) and old_ledger:
            base_decisions["validation_ledger"] = old_ledger

    final_conclusion = (
        conclusion
        or str((llm_data or {}).get("conclusion") or "").strip()
        or (existing or {}).get("conclusion")
        or f"围绕「{title}」开展首版需求与付费验证。"
    )

    config = {
        "slug": slug,
        "project_code": project_code,
        "title": title,
        "conclusion": final_conclusion,
        "steam_benchmarks": steam_benchmarks,
        "github_queries": github_queries,
        "github_max": int((existing or {}).get("github_max") or 8),
        "repo_notes": (existing or {}).get("repo_notes") or {},
        "local_signal_keywords": keywords,
        "local_signal_exclude_keywords": (existing or {}).get("local_signal_exclude_keywords") or DEFAULT_EXCLUDE_KEYWORDS,
        "quote_reject_patterns": (existing or {}).get("quote_reject_patterns") or DEFAULT_QUOTE_REJECT,
        "product_decisions": base_decisions,
        "redline_rules": redline_rules,
        "pay_rules": pay_rules,
        "offline_reference": (existing or {}).get("offline_reference") or "",
        "quote_max_chars": int((existing or {}).get("quote_max_chars") or 400),
        "local_signal_fields": (existing or {}).get("local_signal_fields") or ["title", "content"],
    }

    with atomic_text(target_path) as stream:
        stream.write(json.dumps(config, ensure_ascii=False, indent=2) + "\n")
    return target_path, config


def main(argv=None):
    parser = argparse.ArgumentParser(description="立项深挖配置生成与增量更新")
    parser.add_argument("--action", choices=("create", "refresh"), default="create")
    parser.add_argument("--payload-json", default="", help="JSON 字符串形式的表单入参")
    parser.add_argument("--payload-file", default="", help="JSON 文件路径形式的表单入参")
    parser.add_argument("--config-dir", default=str(CONFIG_DIR), help="配置输出目录")
    parser.add_argument("--no-llm", action="store_true", help="跳过 DeepSeek 补全，直接使用默认结构")
    args = parser.parse_args(argv)

    if args.action == "refresh":
        print("action=refresh：保留现有配置，直接进入数据刷新。")
        return 0

    raw_text = args.payload_json
    if args.payload_file:
        raw_text = pathlib.Path(args.payload_file).read_text(encoding="utf-8")
    if not raw_text.strip():
        raise SystemExit("create 操作必须提供 --payload-json 或 --payload-file")
    payload = json.loads(raw_text)
    if not isinstance(payload, dict):
        raise SystemExit("payload 必须是 JSON 对象")

    path, cfg = scaffold_direction(payload, config_dir=args.config_dir, use_llm=not args.no_llm)
    print(f"已写入立项深挖配置: {path} ({cfg['project_code']} · {cfg['title']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
