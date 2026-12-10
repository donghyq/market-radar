#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
立项后方向深挖：定向采集引擎。

读取 config/project_deep_dives/*.json，对每个立项方向执行：
1. Steam 实时标杆抓取：国区价格、DLC 数量、发售日、评价总量、好评率与精选中文评价；
2. GitHub 定向检索：陪等 Agent 与轻量桌宠方向的真实开源参考；
3. 本库市场信号关联：从 data/signals/signals_master.jsonl 统计真实需求信号（排除静态目录噪声）；
4. 红线与买单规律提炼：按配置规则匹配真实评价原话，配置 DEEPSEEK_API_KEY 时只增强措辞、不改证据；
5. 输出精简快照到 data/project_deep_dives.json；任何一段网络失败都保留上一次成功数据，不清空。

独立运行：python3 scripts/project_deep_dive.py
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from collab_utils import atomic_text
from persona_and_freshness import is_static_catalog

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config" / "project_deep_dives"
OUTPUT_PATH = BASE_DIR / "data" / "project_deep_dives.json"
SIGNALS_PATH = BASE_DIR / "data" / "signals" / "signals_master.jsonl"
UA = "market-radar-deep-dive/1.0 (+https://github.com/donghyq/market-radar)"
CJK = re.compile(r"[\u4e00-\u9fff]")

STEAM_DETAILS_URL = "https://store.steampowered.com/api/appdetails"
STEAM_REVIEWS_URL = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"

# 付费评价（purchase_type=0）少于该数量时改用非 Steam 购买口径（purchase_type=2），
# 否则免费应用的评价总量会显示为 0。
MIN_PAID_REVIEWS = 10

CHANNEL_GROUPS = (
    ("bilibili", "B 站", ("B站", "Bilibili")),
    ("appstore_review", "App Store 差评", ("AppStore中国区差评", "App Store 差评")),
    ("v2ex", "V2EX", ("V2EX",)),
    ("xianyu", "闲鱼", ("闲鱼",)),
    ("xiaohongshu", "小红书", ("小红书",)),
)


class FetchError(RuntimeError):
    """网络或接口返回异常；调用方据此回退到上一次成功数据。"""


def http_get_json(url, params=None, headers=None, timeout=25):
    """先用 urllib，失败自动回退 curl -sS，保证 macOS 代理环境与 GitHub Actions Ubuntu 都能跑。"""
    query = urllib.parse.urlencode(params) if params else ""
    full = f"{url}?{query}" if query else url
    request_headers = {"User-Agent": UA, "Accept": "application/json", **(headers or {})}
    try:
        request = urllib.request.Request(full, headers=request_headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", errors="ignore"))
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
        pass
    try:
        cmd = ["curl", "-sS", "--fail", "--retry", "2", "--retry-delay", "2", "-m", str(timeout),
               "-A", UA, "-H", "Accept: application/json"]
        for key, value in (headers or {}).items():
            cmd += ["-H", f"{key}: {value}"]
        result = subprocess.run(cmd + [full], capture_output=True, text=True, timeout=timeout + 10)
        if result.returncode != 0 or not result.stdout.strip():
            raise FetchError(f"curl 失败({result.returncode}): {result.stderr.strip()[:200] or full}")
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise FetchError(f"请求失败: {full} ({exc})") from exc


def get_json(url, params=None, headers=None, *, attempts=2, rate_limit_wait=15):
    """接口偶发失败时重试一次；命中限流（403/429）时按退避等待。"""
    last = None
    for attempt in range(attempts):
        try:
            return http_get_json(url, params, headers)
        except FetchError as exc:
            last = exc
            if attempt == attempts - 1:
                break
            limited = re.search(r"\b(403|429)\b|rate limit", str(exc), re.I)
            time.sleep(rate_limit_wait * (attempt + 1) if limited else 3)
    raise last


def load_configs(config_dir=CONFIG_DIR):
    """按文件名顺序读取全部立项深挖配置。"""
    configs = []
    for path in sorted(pathlib.Path(config_dir).glob("*.json")):
        config = json.loads(path.read_text(encoding="utf-8"))
        config["_config_path"] = str(path)
        configs.append(config)
    return configs


def load_snapshot(path=OUTPUT_PATH):
    path = pathlib.Path(path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def previous_direction(snapshot, project_code):
    for item in snapshot.get("directions") or []:
        if item.get("project_code") == project_code:
            return item
    return {}


# --------------------------------------------------------------------------- Steam

def parse_app_details(payload, appid):
    """解析 Steam 商店详情：国区价格、DLC 数量、发售日与商店推荐数。"""
    entry = (payload or {}).get(str(appid)) or {}
    if not entry.get("success") or not entry.get("data"):
        raise FetchError(f"Steam 商店详情不可用: {appid}")
    data = entry["data"]
    price = data.get("price_overview") or {}
    is_free = bool(data.get("is_free")) or not price
    return {
        "name": data.get("name") or "",
        "is_free": is_free,
        "price_text": "免费" if is_free else (price.get("final_formatted") or "").strip(),
        "price_cny": 0.0 if is_free else round((price.get("final") or 0) / 100, 2),
        "dlc_count": len(data.get("dlc") or []),
        "release_date": (data.get("release_date") or {}).get("date") or "",
        "developers": data.get("developers") or [],
        "store_recommendations": (data.get("recommendations") or {}).get("total"),
        "url": f"https://store.steampowered.com/app/{appid}/",
    }


def fetch_app_details(appid):
    payload = get_json(STEAM_DETAILS_URL, {"appids": appid, "cc": "cn", "l": "schinese"})
    return parse_app_details(payload, appid)


def parse_review_response(payload):
    """解析评价接口：返回 (评价汇总, 评价列表)。"""
    response = (payload or {}).get("response") or {}
    summary = response.get("query_summary") or {}
    reviews = response.get("reviews") or []
    return {
        "total_reviews": int(summary.get("total_reviews") or 0),
        "total_positive": int(summary.get("total_positive") or 0),
        "total_negative": int(summary.get("total_negative") or 0),
        "score_desc": summary.get("review_score_desc") or "",
    }, reviews


def fetch_reviews(appid, purchase_type, *, filter_mode="all", num_per_page=100):
    payload = get_json(STEAM_REVIEWS_URL, {
        "appid": appid,
        "num_per_page": num_per_page,
        "language": "schinese",
        "purchase_type": purchase_type,
        "filter": filter_mode,
        "review_type": "all",
        "cursor": "*",
        "json": 1,
    })
    return parse_review_response(payload)


def is_chinese_text(text):
    """接口返回的 language 字段不可靠，按中文字符占比判断是否为中文原话。"""
    compact = re.sub(r"\s+", "", str(text or ""))
    if len(compact) < 8:
        return False
    hits = len(CJK.findall(compact))
    return hits >= 6 and hits / len(compact) >= 0.25


def clean_quote(text, max_chars=120):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text


def quote_rejected(text, patterns):
    return any(re.search(pattern, text) for pattern in patterns or ())


def quote_key(text):
    return re.sub(r"\s+", "", str(text or ""))[:40]


def pick_quotes(reviews, *, limit_negative=3, limit_positive=2, max_chars=400, reject_patterns=()):
    """从评价列表里挑出高赞中文原话：差评最多 3 条、好评最多 2 条。"""
    candidates = []
    seen = set()
    for review in reviews:
        text = str(review.get("review") or "")
        if not is_chinese_text(text) or quote_rejected(text, reject_patterns):
            continue
        key = quote_key(text)
        if key in seen:
            continue
        seen.add(key)
        author = review.get("author") or {}
        candidates.append({
            "text": clean_quote(text, max_chars),
            "votes": int(review.get("votes_up") or 0),
            "hours": round((author.get("playtime_at_review") or 0) / 60, 1),
            "voted_up": bool(review.get("voted_up")),
            "source": "steam_live",
        })
    candidates.sort(key=lambda item: (-item["votes"], -item["hours"]))
    negative = [item for item in candidates if not item["voted_up"]][:limit_negative]
    positive = [item for item in candidates if item["voted_up"]][:limit_positive]
    return negative, positive


def reference_quotes(entry, *, max_chars=400, reject_patterns=()):
    """离线调研快照里的中文原话，结构为 [游玩小时数, 赞同数, 原文]。"""
    result = {"negative": [], "positive": []}
    for bucket, key in (("negative", "neg"), ("positive", "pos")):
        for row in entry.get(key) or []:
            if len(row) < 3:
                continue
            hours, votes, text = row[0], row[1], row[2]
            if quote_rejected(text, reject_patterns):
                continue
            result[bucket].append({
                "text": clean_quote(text, max_chars),
                "votes": int(votes or 0),
                "hours": round(float(hours or 0), 1),
                "voted_up": bucket == "positive",
                "source": "offline_reference",
            })
        result[bucket].sort(key=lambda item: -item["votes"])
    return result


def cached_quotes(benchmark):
    quotes = (benchmark or {}).get("quotes") or {}
    return {
        "negative": [dict(item) for item in quotes.get("negative") or []],
        "positive": [dict(item) for item in quotes.get("positive") or []],
    }


def merge_quotes(primary, secondary, *, limit_negative=3, limit_positive=2):
    """合并实时原话与兜底来源，按赞同数取高赞，避免低赞实时评价挤掉高赞证据。"""
    merged = {}
    for bucket, limit in (("negative", limit_negative), ("positive", limit_positive)):
        rows, seen = [], set()
        for item in list(primary.get(bucket) or []) + list(secondary.get(bucket) or []):
            key = quote_key(item.get("text"))
            if not key or key in seen:
                continue
            seen.add(key)
            rows.append(item)
        rows.sort(key=lambda item: (-(item.get("votes") or 0), -(item.get("hours") or 0)))
        merged[bucket] = rows[:limit]
    return merged


def quote_source_of(quotes):
    sources = {item.get("source") or "" for bucket in ("negative", "positive") for item in quotes.get(bucket) or []}
    sources.discard("")
    if not sources:
        return "none"
    return sources.pop() if len(sources) == 1 else "mixed"


def load_offline_reference(config, base_dir=BASE_DIR):
    rel = config.get("offline_reference")
    if not rel:
        return {}
    path = pathlib.Path(rel)
    if not path.is_absolute():
        path = base_dir / rel
    if not path.is_file():
        return {}
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return {int(row["appid"]): row for row in rows if isinstance(row, dict) and row.get("appid")}


def collect_benchmark(entry, config, previous, reference, log):
    """抓取单个标杆：实时数据优先，失败回退上一次成功快照，原话按 实时 → 缓存 → 离线快照 取用。"""
    appid = int(entry["appid"])
    max_chars = int(config.get("quote_max_chars") or 400)
    reject_patterns = config.get("quote_reject_patterns") or []
    benchmark = {
        "appid": appid,
        "note": entry.get("note") or "",
        "business_model": entry.get("business_model") or "",
        "takeaway": entry.get("takeaway") or "",
        "url": f"https://store.steampowered.com/app/{appid}/",
        "stale": False,
    }

    details = None
    try:
        details = fetch_app_details(appid)
        log.append({"section": f"steam_details:{appid}", "ok": True, "detail": ""})
    except FetchError as exc:
        log.append({"section": f"steam_details:{appid}", "ok": False, "detail": str(exc)})

    summaries = {}
    reviews = []
    failed_types = set()
    for purchase_type in (0, 2):
        try:
            summary, rows = fetch_reviews(appid, purchase_type)
            summaries[purchase_type] = summary
            reviews.extend(rows)
            log.append({"section": f"steam_reviews:{appid}:pt{purchase_type}", "ok": True, "detail": ""})
        except FetchError as exc:
            failed_types.add(purchase_type)
            log.append({"section": f"steam_reviews:{appid}:pt{purchase_type}", "ok": False, "detail": str(exc)})

    if details:
        benchmark.update({key: details[key] for key in (
            "name", "is_free", "price_text", "price_cny", "dlc_count", "release_date",
            "developers", "store_recommendations", "url")})
    else:
        benchmark.update({key: previous.get(key) for key in (
            "name", "is_free", "price_text", "price_cny", "dlc_count", "release_date",
            "developers", "store_recommendations")})
        benchmark["stale"] = True

    paid = summaries.get(0)
    non_paid = summaries.get(2)
    chosen = paid if paid and paid["total_reviews"] >= MIN_PAID_REVIEWS else (non_paid or paid)
    # 付费口径抓取失败时不能悄悄换成另一口径，先沿用上一次成功的评价体量。
    keep_previous = bool(failed_types) and previous.get("total_reviews")
    if keep_previous:
        benchmark.update({
            "total_reviews": previous.get("total_reviews") or 0,
            "positive_rate": previous.get("positive_rate") or 0.0,
            "review_scope": previous.get("review_scope") or "",
            "score_desc": previous.get("score_desc") or "",
        })
        benchmark["stale"] = True
    elif chosen and chosen["total_reviews"]:
        benchmark.update({
            "total_reviews": chosen["total_reviews"],
            "positive_rate": round(chosen["total_positive"] / chosen["total_reviews"] * 100, 1),
            "review_scope": "steam_purchase" if chosen is paid else "non_steam_purchase",
            "score_desc": chosen["score_desc"],
        })
    else:
        benchmark.update({
            "total_reviews": previous.get("total_reviews") or 0,
            "positive_rate": previous.get("positive_rate") or 0.0,
            "review_scope": previous.get("review_scope") or "",
            "score_desc": previous.get("score_desc") or "",
        })
        benchmark["stale"] = True
    if not keep_previous:
        benchmark["review_counts"] = {
            "steam_purchase": (paid or {}).get("total_reviews", 0),
            "non_steam_purchase": (non_paid or {}).get("total_reviews", 0),
        }

    live_negative, live_positive = pick_quotes(reviews, max_chars=max_chars, reject_patterns=reject_patterns)
    cached = cached_quotes(previous)
    snapshot_quotes = reference_quotes(reference.get(appid) or {}, max_chars=max_chars,
                                        reject_patterns=reject_patterns)
    quotes = merge_quotes({"negative": live_negative, "positive": live_positive},
                          {"negative": cached["negative"] + snapshot_quotes["negative"],
                           "positive": cached["positive"] + snapshot_quotes["positive"]})
    benchmark["quotes"] = quotes
    benchmark["quote_source"] = quote_source_of(quotes)
    return benchmark


# --------------------------------------------------------------------------- GitHub

def github_token():
    """优先环境变量，其次本机 gh 登录态；都没有时走匿名额度（每分钟 10 次检索）。"""
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        return token
    try:
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def fetch_github_repos(query, per_page=10, *, retries=2):
    headers = {"Accept": "application/vnd.github+json"}
    token = github_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    params = {"q": query, "sort": "stars", "order": "desc", "per_page": per_page}
    payload = get_json(GITHUB_SEARCH_URL, params, headers=headers, attempts=retries + 1)
    if not isinstance(payload, dict):
        raise FetchError(f"GitHub 检索返回异常: {query}")
    if payload.get("message") and not payload.get("items"):
        raise FetchError(f"GitHub 检索失败: {payload.get('message')}")
    return payload.get("items") or []


def collect_github_refs(config, previous, log):
    """按配置里的定向短查询检索开源参考，去重后截断到 github_max。"""
    notes = config.get("repo_notes") or {}
    max_items = int(config.get("github_max") or 8)
    collected = []
    seen = set()
    for spec in config.get("github_queries") or []:
        query = spec.get("query") or ""
        if not query:
            continue
        try:
            items = fetch_github_repos(query, per_page=max(10, int(spec.get("take") or 3) + 5))
            log.append({"section": f"github:{query}", "ok": True, "detail": ""})
        except FetchError as exc:
            log.append({"section": f"github:{query}", "ok": False, "detail": str(exc)})
            continue
        excluded = {name.lower() for name in spec.get("exclude") or ()}
        taken = 0
        for item in items:
            full_name = item.get("full_name") or ""
            if not full_name or full_name.lower() in seen or full_name.lower() in excluded:
                continue
            seen.add(full_name.lower())
            stars = int(item.get("stargazers_count") or 0)
            forks = int(item.get("forks_count") or 0)
            note = notes.get(full_name) or {}
            collected.append({
                "full_name": full_name,
                "url": item.get("html_url") or f"https://github.com/{full_name}",
                "stars": stars,
                "forks": forks,
                "fork_rate": round(forks / stars * 100, 1) if stars else 0.0,
                "language": item.get("language") or "未标注",
                "description": clean_quote(item.get("description") or "", 140),
                "purpose": note.get("purpose") or clean_quote(item.get("description") or "", 140),
                "takeaway": note.get("takeaway") or "",
                "intent": spec.get("intent") or "",
                "query": query,
                "pushed_at": (item.get("pushed_at") or "")[:10],
            })
            taken += 1
            if taken >= int(spec.get("take") or 3):
                break
    if collected:
        return collected[:max_items]
    if previous.get("github_refs"):
        log.append({"section": "github", "ok": False, "detail": "全部查询失败，保留上一次成功结果"})
        return previous["github_refs"]
    return []


# --------------------------------------------------------------------------- 本地信号

def channel_group(channel):
    text = str(channel or "")
    for key, label, prefixes in CHANNEL_GROUPS:
        if any(text.startswith(prefix) or prefix in text for prefix in prefixes):
            return key, label
    return "other", "其他渠道"


def collect_local_signals(config, previous, log, signals_path=SIGNALS_PATH):
    """从本库信号流聚合真实需求信号：排除噪声标记与静态上架目录。"""
    path = pathlib.Path(signals_path)
    if not path.is_file():
        log.append({"section": "local_signals", "ok": False, "detail": f"缺少 {path}"})
        return previous.get("local_signals") or {"total": 0, "channels": [], "samples": []}
    keywords = [k for k in config.get("local_signal_keywords") or [] if k]
    excludes = [k for k in config.get("local_signal_exclude_keywords") or [] if k]
    fields = tuple(config.get("local_signal_fields") or ("title", "content"))
    matched = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("is_noise") or is_static_catalog(row):
            continue
        blob = " ".join(str(row.get(field) or "") for field in fields)
        if not any(keyword in blob for keyword in keywords):
            continue
        if any(word in blob for word in excludes):
            continue
        matched.append(row)

    buckets = {}
    for row in matched:
        key, label = channel_group(row.get("channel"))
        bucket = buckets.setdefault(key, {"key": key, "label": label, "count": 0, "rows": []})
        bucket["count"] += 1
        bucket["rows"].append(row)

    channels = []
    samples = []
    for key, label, _ in (*CHANNEL_GROUPS, ("other", "其他渠道", ())):
        bucket = buckets.get(key)
        if not bucket:
            continue
        rows = sorted(bucket["rows"], key=lambda r: (str(r.get("published_at") or ""), r.get("id") or 0), reverse=True)
        channels.append({"key": key, "label": label, "count": bucket["count"]})
        for row in rows[:2]:
            samples.append({
                "id": row.get("id"),
                "channel": label,
                "title": clean_quote(row.get("title") or "", 70),
                "metric": clean_quote(row.get("metric_primary") or "", 40),
                "price": clean_quote(row.get("rating_or_price") or "", 30),
                "published_at": row.get("published_at") or "",
                "url": row.get("source_url") or "",
            })
    log.append({"section": "local_signals", "ok": True, "detail": f"{len(matched)} 条真实信号"})
    return {"total": len(matched), "channels": channels, "samples": samples[:10]}


# --------------------------------------------------------------------------- 红线与买单规律

def all_quotes(benchmarks):
    negative, positive = [], []
    for benchmark in benchmarks:
        quotes = benchmark.get("quotes") or {}
        for item in quotes.get("negative") or []:
            negative.append({**item, "app": benchmark.get("name") or str(benchmark.get("appid"))})
        for item in quotes.get("positive") or []:
            positive.append({**item, "app": benchmark.get("name") or str(benchmark.get("appid"))})
    return negative, positive


def match_quote(quotes, keywords):
    """按关键词命中数与赞同数挑一条最能支撑结论的真实原话。"""
    best, best_score = None, (0, -1)
    for item in quotes:
        hits = sum(1 for keyword in keywords if keyword.lower() in item["text"].lower())
        if not hits:
            continue
        score = (hits, item.get("votes") or 0)
        if score > best_score:
            best, best_score = item, score
    return best


def paid_price_range(benchmarks):
    prices = sorted(b["price_cny"] for b in benchmarks if not b.get("is_free") and b.get("price_cny"))
    if not prices:
        return {"text": "暂无付费标杆价格", "min": 0.0, "max": 0.0, "paid_count": 0, "free_count": len(benchmarks)}
    text = f"¥{prices[0]:.0f} ~ ¥{prices[-1]:.0f}"
    return {
        "text": text,
        "min": prices[0],
        "max": prices[-1],
        "paid_count": len(prices),
        "free_count": len(benchmarks) - len(prices),
    }


def build_redlines(config, benchmarks):
    negative, _ = all_quotes(benchmarks)
    rules = []
    for rule in config.get("redline_rules") or []:
        evidence = match_quote(negative, rule.get("match") or [])
        rules.append({
            "id": rule.get("id") or "",
            "title": rule.get("title") or "",
            "detail": rule.get("detail") or "",
            "evidence": evidence and {
                "text": evidence["text"],
                "app": evidence["app"],
                "hours": evidence.get("hours") or 0,
                "votes": evidence.get("votes") or 0,
                "source": evidence.get("source") or "",
            },
        })
    return rules


def build_pay_rules(config, benchmarks):
    _, positive = all_quotes(benchmarks)
    price_range = paid_price_range(benchmarks)
    rules = []
    for rule in config.get("pay_rules") or []:
        evidence = match_quote(positive, rule.get("match") or [])
        anchor = rule.get("price_anchor") or ""
        if rule.get("price_anchor_from") == "steam_paid_range":
            anchor = (f"国区买断价区间 {price_range['text']}"
                      f"（{len(benchmarks)} 款标杆中 {price_range['paid_count']} 款付费、"
                      f"{price_range['free_count']} 款免费）")
        rules.append({
            "id": rule.get("id") or "",
            "title": rule.get("title") or "",
            "detail": rule.get("detail") or "",
            "price_anchor": anchor,
            "evidence": evidence and {
                "text": evidence["text"],
                "app": evidence["app"],
                "hours": evidence.get("hours") or 0,
                "votes": evidence.get("votes") or 0,
                "source": evidence.get("source") or "",
            },
        })
    return rules


def enhance_with_llm(redlines, pay_rules, benchmarks):
    """配置了 DEEPSEEK_API_KEY 时只重写标题与说明，证据原话保持不变；失败直接返回规则结果。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return redlines, pay_rules, False
    api_base = (os.getenv("DEEPSEEK_API_BASE") or "https://api.deepseek.com/v1").strip().rstrip("/")
    model = (os.getenv("DEEPSEEK_MODEL") or "deepseek-chat").strip()
    negative, positive = all_quotes(benchmarks)
    prompt = (
        "你是产品立项分析员。下面是真实玩家评价原话与已有结论，请只重写标题与说明，让表述更贴近证据。"
        "禁止编造证据里没有的事实，禁止夸张词，全部使用平实中文。\n"
        "返回严格 JSON：{\"death_redlines\":[{\"id\":\"\",\"title\":\"\",\"detail\":\"\"}],"
        "\"willingness_to_pay\":[{\"id\":\"\",\"title\":\"\",\"detail\":\"\"}]}，id 必须与输入一致，条数不变。\n"
        f"差评原话：{json.dumps([q['text'] for q in negative], ensure_ascii=False)}\n"
        f"好评原话：{json.dumps([q['text'] for q in positive], ensure_ascii=False)}\n"
        f"现有红线：{json.dumps(redlines, ensure_ascii=False)}\n"
        f"现有买单规律：{json.dumps(pay_rules, ensure_ascii=False)}"
    )
    payload = json.dumps({
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "只返回合法 JSON，全部使用简明平实的中文。"},
            {"role": "user", "content": prompt},
        ],
    }, ensure_ascii=False).encode("utf-8")
    try:
        request = urllib.request.Request(
            f"{api_base}/chat/completions",
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "User-Agent": UA},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode("utf-8", errors="ignore"))
        content = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
        parsed = json.loads(content)
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError, KeyError):
        return redlines, pay_rules, False

    def apply(rules, incoming):
        by_id = {item.get("id"): item for item in incoming or [] if isinstance(item, dict)}
        for rule in rules:
            patch = by_id.get(rule["id"])
            if not patch:
                continue
            if isinstance(patch.get("title"), str) and patch["title"].strip():
                rule["title"] = patch["title"].strip()
            if isinstance(patch.get("detail"), str) and patch["detail"].strip():
                rule["detail"] = patch["detail"].strip()
        return rules

    redlines = apply(redlines, parsed.get("death_redlines"))
    pay_rules = apply(pay_rules, parsed.get("willingness_to_pay"))
    return redlines, pay_rules, True


# --------------------------------------------------------------------------- 组装

def build_direction(config, snapshot, *, offline=False, signals_path=SIGNALS_PATH):
    project_code = config.get("project_code") or ""
    previous = previous_direction(snapshot, project_code)
    log = []
    reference = load_offline_reference(config)
    previous_benchmarks = {int(b["appid"]): b for b in previous.get("benchmarks") or [] if b.get("appid")}

    benchmarks = []
    for entry in config.get("steam_benchmarks") or []:
        appid = int(entry["appid"])
        if offline:
            cached = previous_benchmarks.get(appid) or {}
            fallback = reference_quotes(reference.get(appid) or {},
                                        max_chars=int(config.get("quote_max_chars") or 120),
                                        reject_patterns=config.get("quote_reject_patterns") or [])
            benchmark = {
                "appid": appid,
                "note": entry.get("note") or "",
                "business_model": entry.get("business_model") or "",
                "takeaway": entry.get("takeaway") or "",
                "url": f"https://store.steampowered.com/app/{appid}/",
                "stale": True,
            }
            for key in ("name", "is_free", "price_text", "price_cny", "dlc_count", "release_date",
                        "developers", "store_recommendations", "total_reviews", "positive_rate",
                        "review_scope", "score_desc", "review_counts"):
                if key in cached:
                    benchmark[key] = cached[key]
            quotes = merge_quotes({"negative": [], "positive": []},
                                  cached_quotes(cached) if cached.get("quotes") else fallback)
            benchmark["quotes"] = quotes
            benchmark["quote_source"] = quote_source_of(quotes)
            benchmarks.append(benchmark)
            log.append({"section": f"steam:{appid}", "ok": False, "detail": "离线模式，沿用缓存与调研快照"})
            continue
        benchmarks.append(collect_benchmark(entry, config, previous_benchmarks.get(appid) or {}, reference, log))

    github_refs = (previous.get("github_refs") or []) if offline else collect_github_refs(config, previous, log)
    local_signals = collect_local_signals(config, previous, log, signals_path=signals_path)
    redlines = build_redlines(config, benchmarks)
    pay_rules = build_pay_rules(config, benchmarks)
    llm_enhanced = False
    if not offline:
        redlines, pay_rules, llm_enhanced = enhance_with_llm(redlines, pay_rules, benchmarks)

    price_range = paid_price_range(benchmarks)
    decisions = config.get("product_decisions") or {}
    return {
        "project_code": project_code,
        "slug": config.get("slug") or "",
        "title": config.get("title") or "",
        "conclusion": config.get("conclusion") or "",
        "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "kpis": {
            "benchmark_count": len(benchmarks),
            "paid_price_range": price_range["text"],
            "paid_count": price_range["paid_count"],
            "free_count": price_range["free_count"],
            "sampled_reviews": sum(int(b.get("total_reviews") or 0) for b in benchmarks),
            "local_signal_count": int(local_signals.get("total") or 0),
            "github_ref_count": len(github_refs),
        },
        "benchmarks": benchmarks,
        "github_refs": github_refs,
        "local_signals": local_signals,
        "death_redlines": redlines,
        "willingness_to_pay": pay_rules,
        "product_decisions": decisions,
        "llm_enhanced": llm_enhanced,
        "sources": {
            "steam": "Steam 商店详情接口与 IUserReviewsService 评价接口（国区）",
            "github": "GitHub Search API",
            "signals": "data/signals/signals_master.jsonl（已排除噪声与静态上架目录）",
            "offline_reference": config.get("offline_reference") or "",
        },
        "fetch_log": log,
    }


def run(config_dir=CONFIG_DIR, output=OUTPUT_PATH, *, offline=False, signals_path=SIGNALS_PATH):
    snapshot = load_snapshot(output)
    directions = []
    for config in load_configs(config_dir):
        directions.append(build_direction(config, snapshot, offline=offline, signals_path=signals_path))
    result = {
        "version": 1,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "directions": directions,
    }
    output = pathlib.Path(output)
    with atomic_text(output) as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="立项后方向深挖：定向采集 Steam 标杆、GitHub 参考与本库信号")
    parser.add_argument("--config-dir", default=str(CONFIG_DIR), help="立项深挖配置目录")
    parser.add_argument("--output", default=str(OUTPUT_PATH), help="输出快照路径")
    parser.add_argument("--signals", default=str(SIGNALS_PATH), help="本库信号流路径")
    parser.add_argument("--offline", action="store_true", help="不联网，沿用上一次快照与离线调研快照")
    args = parser.parse_args(argv)

    result = run(args.config_dir, args.output, offline=args.offline, signals_path=args.signals)
    for direction in result["directions"]:
        failed = [item for item in direction["fetch_log"] if not item["ok"]]
        print(f"[{direction['project_code']}] {direction['title']}")
        print(f"  标杆 {direction['kpis']['benchmark_count']} 款 · 买断价区间 {direction['kpis']['paid_price_range']}"
              f" · 采样评价 {direction['kpis']['sampled_reviews']} 条 · 站内信号 {direction['kpis']['local_signal_count']} 条"
              f" · GitHub 参考 {direction['kpis']['github_ref_count']} 个")
        if failed:
            for item in failed:
                print(f"  [回退] {item['section']}: {item['detail']}")
    print("已写入:", args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
