#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 前沿大事件预警采集器 (Frontier AI Events)

补齐技术雷达的“闭源官方发布 + 行业大事件”盲区：
1. 免费公开源（零依赖，仅用 Python 标准库）：
   - 官方实验室博客 RSS / Atom（OpenAI / Google DeepMind / Hugging Face / Anthropic）；
   - Hacker News Algolia 高赞主贴（tags=story，不限于 show_hn，专门捕获闭源模型发布、
     Computer-Use Agent、多 Agent 编排等全行业刷屏大事件）。
2. 例行任务按本地规则生成事件简评，忽略历史模型缓存。
3. 原子写入 data/frontier_events.json；若本轮全部抓取失败，保留上一次成功数据不覆盖。

独立运行：python3 scripts/frontier_events.py
"""

import argparse
import datetime
import email.utils
import hashlib
import json
import os
import pathlib
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional
from collections import defaultdict

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from collab_utils import atomic_text
from collection_audit import decode_response, error_code, write_collection_coverage
from signal_time import market_today, market_now
from evidence_rules import default_rules

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
OUT_JSON = BASE_DIR / "data" / "frontier_events.json"
DEEP_DIVE_CONFIG_DIR = BASE_DIR / "config" / "project_deep_dives"
SSL_CTX = ssl.create_default_context()
UA = "Mozilla/5.0 (compatible; market-radar-frontier/1.0; +https://github.com/donghyq/market-radar)"

VALID_IMPACT_TAGS = ("卖水机会", "利好主线", "正面冲击", "行业风向")

RSS_FEEDS = (
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
)

# HN 主贴高赞检索词：覆盖闭源模型发布、桌面 Agent、多 Agent 与端侧 AI
HN_FRONTIER_QUERIES = ("OpenAI", "Anthropic", "DeepMind", "DeepSeek", "computer use", "coding agent")

# Title relevance belongs to the same portable library as market matching.
WATER_SELLER_RE = re.compile(r"computer[\s-]use|skydive|screen|desktop|video|audio|privacy|security|guardrail", re.I)
TAILWIND_RE = re.compile(r"agent|codex|claude|mcp|pet|companion|embodied|robot|local|voice", re.I)
SHOCK_RE = re.compile(r"gpt[-\s]?\w+|frontier|launch|announce|introduc|release|replace|free", re.I)


def _event_id(url: str, title: str) -> str:
    key = (url or title).strip().lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _normalize_date(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    try:
        dt = email.utils.parsedate_to_datetime(text)
        return dt.date().isoformat()
    except (TypeError, ValueError):
        return ""


def _parse_age_days(date_str: str, today: datetime.date) -> int:
    if not date_str or len(date_str) < 10:
        return -1
    try:
        return max(0, (today - datetime.date.fromisoformat(date_str[:10])).days)
    except ValueError:
        return -1


def _strip_html(text: str, max_chars: int = 320) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


def _http_get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/xml, application/json, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return decode_response(resp.read(16 * 1024 * 1024 + 1))


def parse_feed_xml(xml_text: str, source: str, today: Optional[datetime.date] = None, max_age_days: int = 30) -> List[Dict[str, Any]]:
    """解析 RSS 2.0 或 Atom XML，提取近 N 天内的公开文章。"""
    today = today or datetime.date.today()
    items: List[Dict[str, Any]] = []
    if not xml_text or not xml_text.strip():
        return items
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return items

    def local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1].lower()

    # RSS 2.0 <item> 或 Atom <entry>
    for node in root.iter():
        kind = local_tag(node.tag)
        if kind not in ("item", "entry"):
            continue
        title = ""
        link = ""
        pub = ""
        summary = ""
        for child in list(node):
            ctag = local_tag(child.tag)
            if ctag == "title" and not title:
                title = _strip_html(child.text or "", 200)
            elif ctag == "link" and not link:
                href = (child.attrib.get("href") or "").strip()
                text_link = (child.text or "").strip()
                link = href or text_link
            elif ctag in ("pubdate", "published", "updated") and not pub:
                pub = _normalize_date(child.text or "")
            elif ctag in ("description", "summary", "content") and not summary:
                summary = _strip_html(child.text or "", 320)
        if not title or not re.match(r"^https?://[^/]+", link, re.I):
            continue
        age_days = _parse_age_days(pub, today)
        if age_days < 0 or age_days > max_age_days or pub > today.isoformat():
            continue
        items.append(
            {
                "id": _event_id(link, title),
                "source": f"{source} 官方博客",
                "source_type": "official_rss",
                "title": title,
                "summary_raw": summary,
                "url": link,
                "published_at": pub or today.isoformat(),
                "age_days": age_days if age_days >= 0 else 0,
                "points": 0,
                "comments": 0,
            }
        )
    return sorted(items, key=lambda item: item["published_at"], reverse=True)


def fetch_official_rss(today: Optional[datetime.date] = None, max_age_days: int = 30, *, audit=None) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for source, feed_url in RSS_FEEDS:
        try:
            xml_text = _http_get_text(feed_url, timeout=12)
            ET.fromstring(xml_text)
            parsed = parse_feed_xml(xml_text, source, today=today, max_age_days=max_age_days)
            if audit is not None:
                audit[source] = dict(status="read" if parsed else "empty", rows=len(parsed))
            results.extend(parsed)
        except Exception as exc:
            if audit is not None:
                audit[source] = dict(status=error_code(exc))
            print(f"[WARN] 官方 RSS 抓取跳过 ({source}): {exc}")
    return results


def parse_hn_hits(data: Dict[str, Any], today: Optional[datetime.date] = None, min_points: int = 180) -> List[Dict[str, Any]]:
    """从 HN Algolia JSON 中筛选高赞 AI 大事件（不限于 show_hn）。"""
    today = today or datetime.date.today()
    items: List[Dict[str, Any]] = []
    for hit in (data or {}).get("hits") or []:
        title = str(hit.get("title") or "").strip()
        if not title:
            continue
        points = int(hit.get("points") or 0)
        if points < min_points:
            continue
        if not default_rules().discovery["frontier"].search(title):
            continue
        comments = int(hit.get("num_comments") or 0)
        object_id = str(hit.get("objectID") or "").strip()
        url = str(hit.get("url") or "").strip() or (f"https://news.ycombinator.com/item?id={object_id}" if object_id else "")
        if not re.match(r"^https?://[^/]+", url, re.I):
            continue
        pub = _normalize_date(hit.get("created_at") or "")
        age_days = _parse_age_days(pub, today)
        if age_days < 0 or pub > today.isoformat():
            continue
        items.append(
            {
                "id": _event_id(url, title),
                "source": "Hacker News 高赞主贴",
                "source_type": "hn_story",
                "title": title,
                "summary_raw": f"HN {points} 赞 / {comments} 条讨论",
                "url": url,
                "hn_url": f"https://news.ycombinator.com/item?id={object_id}" if object_id else "",
                "published_at": pub or today.isoformat(),
                "age_days": age_days if age_days >= 0 else 0,
                "points": points,
                "comments": comments,
            }
        )
    return items


def fetch_hn_frontier_stories(days: int = 30, min_points: int = 180, *, audit=None) -> List[Dict[str, Any]]:
    today = market_today()
    cutoff_ts = int(market_now().timestamp()) - days * 86400
    items: List[Dict[str, Any]] = []
    for query in HN_FRONTIER_QUERIES:
        try:
            url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                {
                    "query": query,
                    "tags": "story",
                    "numericFilters": f"points>={min_points},created_at_i>={cutoff_ts}",
                    "hitsPerPage": 12,
                }
            )
            raw = _http_get_text(url, timeout=12)
            payload = json.loads(raw)
            if not isinstance(payload.get("hits"), list):
                raise ValueError("HN 返回格式异常")
            selected = [item for item in parse_hn_hits(payload, today=today, min_points=min_points)
                        if 0 <= item["age_days"] <= days and item["published_at"] <= today.isoformat()]
            items.extend(selected)
            if audit is not None:
                audit["HN " + query] = dict(status="read" if selected else "empty",
                                             parsed=len(payload["hits"]), rows=len(selected))
        except Exception as exc:
            if audit is not None:
                audit["HN " + query] = dict(status=error_code(exc))
            print(f"[WARN] HN 高赞大事件抓取跳过 ({query}): {exc}")
            if getattr(exc, "code", None) in (401, 403, 429):
                break
    return items


def deduplicate_and_rank(
    events: List[Dict[str, Any]],
    max_items: int = 16,
    max_rss: int = 12,
    max_hn: int = 4,
) -> List[Dict[str, Any]]:
    by_key: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        url_key = str(ev.get("url") or "").strip().lower().rstrip("/")
        title_key = re.sub(r"\W+", "", str(ev.get("title") or "").lower())[:64]
        key = url_key or title_key
        if not key:
            continue
        existing = by_key.get(key)
        if not existing or int(ev.get("points") or 0) > int(existing.get("points") or 0):
            by_key[key] = ev
    sort_key = lambda e: (
        e.get("published_at") or "",
        1 if e.get("source_type") == "official_rss" else 0,
        int(e.get("points") or 0),
    )
    # Order by rank within a source, breaking ties by recency. Retain the
    # existing RSS/HN reservations, then fill gaps with available stories.
    ranks = defaultdict(int)
    ordered = []
    for ev in sorted(by_key.values(), key=sort_key, reverse=True):
        source = ev.get("source") or ev.get("source_type")
        ordered.append((ranks[source], ev))
        ranks[source] += 1
    selected, spare = [], []
    available = {"official_rss": max_rss, "hn_story": max_hn}
    for _, ev in sorted(ordered, key=lambda pair: pair[0]):
        kind = ev.get("source_type") or "hn_story"
        if available.get(kind, 0):
            selected.append(ev)
            available[kind] -= 1
        else:
            spare.append(ev)
    return (selected + spare)[:max_items]


def load_team_directions(config_dir: pathlib.Path = DEEP_DIVE_CONFIG_DIR) -> List[str]:
    directions: List[str] = []
    if config_dir.is_dir():
        for path in sorted(config_dir.glob("*.json")):
            try:
                cfg = json.loads(path.read_text(encoding="utf-8"))
                code = str(cfg.get("project_code") or "").strip()
                title = str(cfg.get("title") or "").strip()
                if title:
                    directions.append(f"{code} {title}".strip())
            except (OSError, json.JSONDecodeError):
                continue
    if not directions:
        directions.append("STRAT-02 低打扰桌面陪伴（陪等 Agent + 自动工作手帐 + 0 录屏隐私优先）")
    return directions


def fallback_analysis(event: Dict[str, Any]) -> Dict[str, str]:
    blob = f"{event.get('title', '')} {event.get('summary_raw', '')}"
    if WATER_SELLER_RE.search(blob):
        tag = "卖水机会"
        note = "涉及桌面录屏、多模态交互或权限接管，重点观察本地隐私遮罩、高危动作拦截及国产平替缝隙。"
    elif TAILWIND_RE.search(blob):
        tag = "利好主线"
        note = "验证了 Agent 协作、状态感知或端侧陪伴趋势，可直接反哺团队桌面陪伴与工作流方向。"
    elif SHOCK_RE.search(blob):
        tag = "正面冲击"
        note = "头部厂商重磅模型或产品发布，先判断是否存在地区/价格/隐私门槛，避免与其核心能力正面撞车。"
    else:
        tag = "行业风向"
        note = "关注后续开源复刻与社区痛点，看是否会拉低某类应用的研发或算力成本。"
    return {
        "zh_title": str(event.get("title") or ""),
        "summary": str(event.get("summary_raw") or event.get("title") or "")[:140],
        "impact_tag": tag,
        "team_note": note,
        "mode": "rule",
    }


def analyze_event_with_deepseek(event: Dict[str, Any], directions: List[str]) -> Optional[Dict[str, str]]:
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return None
    api_base = (os.getenv("DEEPSEEK_API_BASE", "").strip() or "https://api.deepseek.com/v1").rstrip("/")
    if not api_base.startswith("https://"):
        return None
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"
    prompt = (
        "你是独立小团队的 AI 商业分析师。团队规模 2.5 人，主线方向：\n"
        + "\n".join(f"- {d}" for d in directions)
        + "\n\n请用平实克制的中文分析以下行业大事件，只输出严格 JSON：\n"
        f"标题：{event.get('title', '')}\n"
        f"来源：{event.get('source', '')}（{event.get('published_at', '')}）\n"
        f"摘要：{event.get('summary_raw', '')}\n\n"
        "JSON 格式：\n"
        '{"zh_title": "中文简明标题", "summary": "一句话发生了什么（<=60字）", '
        '"impact_tag": "卖水机会 或 利好主线 或 正面冲击 或 行业风向", '
        '"team_note": "对团队现有方向的冲击、真空缝隙或卖水机会（<=80字）"}'
    )
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "只返回合法 JSON 对象，中文平实直接，不使用营销词和 emoji。"},
                {"role": "user", "content": prompt},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    try:
        req = urllib.request.Request(f"{api_base}/chat/completions", data=body,
                                     headers={"Content-Type": "application/json", "User-Agent": UA})
        req.add_unredirected_header("Authorization", f"Bearer {api_key}")
        with urllib.request.urlopen(req, timeout=25, context=SSL_CTX) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = json.loads(raw["choices"][0]["message"]["content"])
        tag = str(content.get("impact_tag") or "").strip()
        if tag not in VALID_IMPACT_TAGS:
            tag = "行业风向"
        summary = str(content.get("summary") or "").strip()
        note = str(content.get("team_note") or "").strip()
        if not summary or not note:
            return None
        return {
            "zh_title": str(content.get("zh_title") or event.get("title") or "").strip(),
            "summary": summary[:120],
            "impact_tag": tag,
            "team_note": note[:140],
            "mode": f"llm:{model}",
        }
    except (urllib.error.URLError, OSError, KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None


def enrich_events(
    events: List[Dict[str, Any]],
    prev_events: List[Dict[str, Any]],
    directions: List[str],
    *,
    use_llm: bool = False,
) -> int:
    cache: Dict[str, Dict[str, str]] = {}
    for item in (prev_events if use_llm else []):
        eid = str(item.get("id") or "")
        analysis = item.get("analysis")
        if eid and isinstance(analysis, dict) and str(analysis.get("mode", "")).startswith("llm:"):
            cache[eid] = analysis

    llm_calls = 0
    for ev in events:
        eid = str(ev.get("id") or "")
        if use_llm and eid in cache:
            ev["analysis"] = cache[eid]
            continue
        analyzed = analyze_event_with_deepseek(ev, directions) if use_llm else None
        if analyzed:
            ev["analysis"] = analyzed
            llm_calls += 1
        else:
            ev["analysis"] = fallback_analysis(ev)
    return llm_calls


def load_previous_events(path: pathlib.Path = OUT_JSON) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("items")
        return items if isinstance(items, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def run(output_path: pathlib.Path = OUT_JSON, *, offline: bool = False, use_llm: bool = False) -> Dict[str, Any]:
    prev_events = load_previous_events(output_path)
    if offline:
        return {"items": prev_events, "llm_calls": 0, "updated": False}
    else:
        audit = {}
        raw_events = fetch_official_rss(today=market_today(), audit=audit) + fetch_hn_frontier_stories(audit=audit)
        successful = sum(entry["status"] in ("read", "empty") for entry in audit.values())
        if output_path == OUT_JSON:
            write_collection_coverage(BASE_DIR, "frontier", dict(sources=audit, successful_requests=successful))
        if not raw_events:
            print("[FRONTIER] 本轮未拉取到新大事件（可能网络受限），保留现有 data/frontier_events.json 不覆盖。")
            return {"items": prev_events, "llm_calls": 0, "updated": False, "failed": not successful}
        # Keep unexpired events only for unavailable publishers, and expose their provenance.
        unavailable = {name + " 官方博客" for name, _ in RSS_FEEDS
                       if audit.get(name, {}).get("status") not in (None, "read", "empty")}
        if any(key.startswith("HN ") and entry["status"] not in ("read", "empty") for key, entry in audit.items()):
            unavailable.add("Hacker News 高赞主贴")
        retained = []
        today = market_today()
        seen = {item["id"] for item in raw_events}
        for event in prev_events:
            if event.get("id") in seen or event.get("source") not in unavailable:
                continue
            published = event.get("published_at", "")
            age = _parse_age_days(published, today)
            if 0 <= age <= 30 and published <= today.isoformat():
                retained.append(dict(event, age_days=age, retained=True))
        events = deduplicate_and_rank(raw_events + retained)
        if not events:
            return {"items": prev_events, "llm_calls": 0, "updated": False, "failed": True}
        directions = load_team_directions() if use_llm else []
        llm_calls = enrich_events(events, prev_events, directions, use_llm=use_llm)
        if output_path == OUT_JSON:
            rules = sum(e["analysis"]["mode"] == "rule" for e in events)
            enabled = use_llm and bool(os.getenv("DEEPSEEK_API_KEY", "").strip())
            write_collection_coverage(BASE_DIR, "frontier", dict(
                sources=audit, successful_requests=successful, selected=len(events),
                candidates=len(raw_events), retained=sum(bool(e.get("retained")) for e in events),
                latest_published=max(e["published_at"] for e in events),
                analysis=dict(configured=enabled, new=llm_calls, cached=len(events)-rules-llm_calls,
                              rules=rules, fallback=rules if enabled else 0)))

    payload = {
        "version": 1,
        "generated_at": market_now().isoformat(timespec="seconds"),
        "sources": [s for s, _ in RSS_FEEDS] + ["Hacker News 高赞主贴 (points>=180)"],
        "items": events,
    }
    output_path = pathlib.Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_text(output_path) as stream:
        stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return {"items": events, "llm_calls": llm_calls, "updated": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI 前沿大事件预警采集器（官方博客 RSS + HN 高赞主贴）")
    parser.add_argument("--output", default=str(OUT_JSON), help="输出 JSON 路径")
    parser.add_argument("--offline", action="store_true", help="不联网，保留并校验现有快照")
    parser.add_argument("--no-llm", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    res = run(pathlib.Path(args.output), offline=args.offline, use_llm=False)
    state = "已更新" if res["updated"] else "沿用历史快照"
    print(f"[FRONTIER] {state}：事件={len(res['items'])} 条，本地规则匹配 -> {args.output}")
    return int(bool(res.get("failed")))


if __name__ == "__main__":
    raise SystemExit(main())
