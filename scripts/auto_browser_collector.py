#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
蝉妈妈 / 闲鱼 / 小红书 全自动真机 XHR 精确采集器
使用本地浏览器登录态读取获准访问的内容。仅在本机手动运行。
1. 闲鱼 (mtop.taobao.idlemtopsearch.pc.search/1.0)：提取真实商品描述、价格、想要人数、好评标签、地区与单品直达链接；
2. 小红书 (so.xiaohongshu.com/api/sns/web/v2/search/notes)：提取真实痛点笔记标题、点赞数、作者、发布日期与 xsec_token 链接；
3. 蝉妈妈 (/douyin/ 搜索与热榜 API)：提取抖音带货选品、低粉爆款视频与实时商业热词。
"""

import argparse
import datetime
import json
import pathlib
import random
import re
import sys
import urllib.parse
from typing import Any, Dict, List

from signal_time import MARKET_TIMEZONE, market_now, market_today, source_time
from collection_schedule import LOGIN_CHANNELS, login_limits, login_remaining

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
PROFILE_DIR = BASE_DIR / ".browser_profile"
import os
import platform

def find_system_browser() -> str:
    """跨平台自动探测本机已安装的 Chrome 或 Edge 浏览器路径（兼容 macOS / Windows / Linux）"""
    env_p = os.environ.get("MR_BROWSER_PATH", "").strip()
    if env_p and pathlib.Path(env_p).exists():
        return env_p
    sys_name = platform.system()
    candidates = []
    if sys_name == "Darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            str(pathlib.Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    elif sys_name == "Windows":
        for root in [os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("LOCALAPPDATA", "")]:
            if root:
                candidates.append(str(pathlib.Path(root) / "Google/Chrome/Application/chrome.exe"))
                candidates.append(str(pathlib.Path(root) / "Microsoft/Edge/Application/msedge.exe"))
    else:
        candidates = ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/microsoft-edge"]
    for c in candidates:
        if pathlib.Path(c).exists():
            return c
    return ""

def load_default_keywords(key="browser_xhr_keywords") -> str:
    cfg = BASE_DIR / "config" / "watch_keywords.json"
    if cfg.exists():
        try:
            kws = json.loads(cfg.read_text(encoding="utf-8")).get(key, [])
            if kws:
                return ",".join(kws)
        except Exception:
            pass
    return "microduck,桌面机器人,知识动画代做,标书检查,考研学习规划表" if key == "browser_xhr_keywords" else ""

CHROME_PATH = find_system_browser()


def parse_xhs_date(tag_text: str) -> str:
    t = tag_text.strip()
    now = datetime.datetime.now(MARKET_TIMEZONE)
    if t in ("今天", "刚刚"):
        return now.date().isoformat()
    if t == "昨天":
        return (now.date() - datetime.timedelta(days=1)).isoformat()
    ago = re.fullmatch(r"(\d+)\s*(天|小时|分钟)前", t)
    if ago:
        units = {"天": 1440, "小时": 60, "分钟": 1}
        minutes = int(ago[1]) * units[ago[2]]
        try:
            return (now - datetime.timedelta(minutes=minutes)).date().isoformat()
        except OverflowError:
            return ""
    return source_time(t)[0]


def parse_xianyu_response(data: Dict[str, Any], kw: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    rlist = (data.get("data") or {}).get("resultList") or []
    for entry in rlist:
        try:
            main = ((entry.get("data") or {}).get("item") or {}).get("main") or {}
            ex = main.get("exContent") or {}
            args = ((main.get("clickParam") or {}).get("args") or {})
            title = str(ex.get("title") or "").strip()
            if len(title) < 8:
                continue
            item_id = ex.get("itemId") or args.get("id") or ""
            nick = ex.get("userNickName") or "闲鱼卖家"
            area = ex.get("area") or ""
            price_val = args.get("price") or ""
            if not price_val and isinstance(ex.get("price"), list):
                price_val = "".join(str(p.get("text", "")) for p in ex["price"] if isinstance(p, dict))
            want_num = int(args.get("wantNum") or 0)

            tags_txt = []
            ftags = ex.get("fishTags") or {}
            for r_key in ("r2", "r3", "r4"):
                for tg in ((ftags.get(r_key) or {}).get("tagList") or []):
                    c = ((tg.get("data") or {}).get("content") or "")
                    if c and "Icon" not in c:
                        tags_txt.append(str(c))
            tag_summary = " · ".join(tags_txt) if tags_txt else f"{want_num}人想要"

            out.append({
                "channel": "闲鱼真实交易(自动抓包)",
                "source_tier": "真机XHR实时抓包",
                "category": f"闲鱼交易验证:{kw}",
                "query_term": kw,
                "title": f"[闲鱼在售 ¥{price_val}] {title[:85]}",
                "content": f"闲鱼真实商品详情：{title}（卖家：{nick}，地区：{area}，交易热度标签：{tag_summary}）",
                "author": f"闲鱼 @{nick}" + (f" ({area})" if area else ""),
                "m1": f"{want_num} 人想要" if want_num > 0 else (tags_txt[0] if tags_txt else "在售服务"),
                "m2": tag_summary[:60],
                "price": f"¥{price_val}" if price_val else "定制报价",
                "url": f"https://www.goofish.com/item?id={item_id}" if item_id else f"https://www.goofish.com/search?q={urllib.parse.quote(kw)}",
                "pub": market_today().isoformat(),
            })
        except Exception:
            continue
    return out


def parse_xhs_response(data: Dict[str, Any], kw: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    items = (data.get("data") or {}).get("items") or []
    for it in items:
        try:
            if it.get("model_type") != "note":
                continue
            nc = it.get("note_card") or {}
            nid = it.get("id") or ""
            xsec = it.get("xsec_token") or ""
            title = str(nc.get("display_title") or "").strip()
            if len(title) < 4:
                continue
            user = (nc.get("user") or {}).get("nickname") or "小红书博主"
            liked = str((nc.get("interact_info") or {}).get("liked_count") or "0")
            pub_raw = ""
            for tg in (nc.get("corner_tag_info") or []):
                if tg.get("type") == "publish_time":
                    pub_raw = tg.get("text") or ""
            pub_dt = parse_xhs_date(pub_raw)
            # 拦截超 180 天的陈旧小红书笔记
            if pub_dt and (market_today() - datetime.date.fromisoformat(pub_dt[:10])).days > 180:
                continue

            url = f"https://www.xiaohongshu.com/explore/{nid}" + (f"?xsec_token={xsec}&xsec_source=pc_search" if xsec else "")
            out.append({
                "channel": "小红书真实笔记(自动抓包)",
                "source_tier": "真机XHR实时抓包",
                "category": f"小红书需求验证:{kw}",
                "query_term": kw,
                "title": f"[小红书笔记] {title[:95]}",
                "content": f"小红书一线需求/实测笔记：《{title}》 — 作者：{user}，当前获赞：{liked}，发布时间标签：{pub_raw or '未知'}",
                "author": f"小红书 @{user}",
                "m1": f"{liked} 点赞",
                "m2": f"发布: {pub_raw or pub_dt or '未知'}",
                "price": "高互动种草/求助",
                "url": url,
                "pub": pub_dt,
                "source_pub": pub_dt,
            })
        except Exception:
            continue
    return out


def parse_chanmama_response(url: str, data: Dict[str, Any], kw: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    d_node = data.get("data")
    rows = []
    if isinstance(d_node, dict):
        rows = d_node.get("list") or d_node.get("rows") or []
    elif isinstance(d_node, list):
        rows = d_node
    if not isinstance(rows, list):
        return out

    for r in rows:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or r.get("product_title") or r.get("aweme_title") or "").strip()
        if len(title) < 5:
            continue
        # 过滤掉纯聊天推荐问题
        if "object_type" in r and "message" in r:
            continue
        sales = r.get("volume_text") or r.get("day30_volume_text") or r.get("sales") or r.get("digg_count") or r.get("hot_score") or ""
        price = r.get("price_text") or r.get("price") or ""
        author = r.get("author_name") or r.get("nickname") or r.get("brand_name") or "抖音/蝉妈妈数据"
        out.append({
            "channel": "蝉妈妈抖音数据(自动抓包)",
            "source_tier": "真机XHR实时抓包",
            "category": f"蝉妈妈商业监测:{kw}",
            "query_term": kw,
            "title": f"[蝉妈妈榜单/选品] {title[:95]}",
            "content": f"蝉妈妈实时监测条目：{title}（关联达人/品牌：{author}，销量/热度指标：{sales}，价格：{price}）",
            "author": str(author)[:60],
            "m1": f"热度/销量 {sales}" if sales else "蝉妈妈收录",
            "m2": f"检索词: {kw}",
            "price": f"¥{price}" if price else "抖音商业数据",
            "url": "https://www.chanmama.com/douyin/",
            "pub": market_today().isoformat(),
        })
    return out


def xianyu_http_failure(stage, status):
    if 200 <= status < 300:
        return ""
    detail = {401: "需要登录", 403: "站点拒绝访问", 429: "请求受限"}.get(status, "响应异常")
    return f"{stage}返回 HTTP {status}（{detail}）"


def xianyu_page_failure(response, page_url):
    if response is None:
        return "搜索页未返回 HTTP 响应"
    if failure := xianyu_http_failure("搜索页", response.status):
        return failure
    target = urllib.parse.urlsplit(page_url)
    if target.hostname == "passport.goofish.com":
        return "搜索页转到了登录或验证页面"
    if target.hostname not in ("www.goofish.com", "goofish.com") or target.path.rstrip("/") != "/search":
        return "搜索页跳转到其他页面"
    return ""


def xianyu_payload_failure(payload):
    if not isinstance(payload, dict):
        return "搜索接口返回了未知数据格式"
    statuses = payload.get("ret") or []
    if isinstance(statuses, str):
        statuses = [statuses]
    if not isinstance(statuses, list):
        return "搜索接口返回了未知状态格式"
    if statuses and not any(isinstance(value, str) and value.split("::", 1)[0] == "SUCCESS" for value in statuses):
        codes = [value.split("::", 1)[0] for value in statuses if isinstance(value, str)]
        code = next((value for value in codes if re.fullmatch(r"(?:FAIL|ERROR)_[A-Z0-9_]{1,60}", value)), "")
        reason = "平台返回业务失败"
        if any(marker in code for marker in ("VALIDATE", "VERIFY", "CAPTCHA")):
            reason = "平台要求验证"
        elif any(marker in code for marker in ("SESSION_EXPIRED", "NEED_LOGIN", "NOT_LOGIN", "TOKEN_EXPIRED", "TOKEN_EMPTY", "TOKEN_ILLEGAL")):
            reason = "登录状态或会话凭证异常"
        return reason + (f"（{code}）" if code else "")
    if not isinstance(payload.get("data"), dict) or not isinstance(payload["data"].get("resultList"), list):
        return "搜索接口未返回商品列表"
    return ""


class XianyuSearchStopped(Exception):
    """Stop this sampling pass after a navigation or service failure."""


def collect_xianyu_once(page, keywords, *, consumer_only=True, paused=None):
    from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout
    from collectors.consumer_sources import UNRELATED_LISTING

    def is_search_reply(response):
        endpoint = urllib.parse.urlsplit(response.url)
        host = endpoint.hostname or ""
        return (response.request.method != "OPTIONS" and
                (host in ("goofish.com", "taobao.com") or host.endswith((".goofish.com", ".taobao.com"))) and
                "mtop.taobao.idlemtopsearch.pc.search/1.0" in endpoint.path.casefold())

    collected = {}
    for index, keyword in enumerate(dict.fromkeys(keywords[:4])):
        if index:
            page.wait_for_timeout(8000)
        search_url = "https://www.goofish.com/search?q=" + urllib.parse.quote(keyword)
        print(f"[闲鱼] 正在检索 {keyword}", flush=True)
        try:
            with page.expect_response(is_search_reply, timeout=12000) as pending:
                try:
                    navigation = page.goto(search_url, wait_until="domcontentloaded", timeout=10000)
                except BrowserTimeout:
                    raise XianyuSearchStopped("加载搜索页超时") from None
                if failure := xianyu_page_failure(navigation, page.url):
                    raise XianyuSearchStopped(failure)
            reply = pending.value
            if failure := xianyu_http_failure("搜索接口", reply.status):
                raise XianyuSearchStopped(failure)
            try:
                payload = reply.json()
            except (ValueError, BrowserError):
                raise XianyuSearchStopped("搜索接口响应无法解析为 JSON") from None
            if failure := xianyu_payload_failure(payload):
                raise XianyuSearchStopped(failure)
        except BrowserTimeout:
            if paused is not None:
                paused.add("xianyu")
            print("[闲鱼] 等待搜索接口返回超时，本轮停止。")
            break
        except (XianyuSearchStopped, BrowserError) as exc:
            if paused is not None:
                paused.add("xianyu")
            reason = str(exc) if isinstance(exc, XianyuSearchStopped) else "浏览器导航或连接异常"
            print(f"[闲鱼] {reason}，本轮停止。")
            break

        matches = {}
        for row in parse_xianyu_response(payload, keyword):
            url = row["url"]
            if (not re.fullmatch(r"https://www\.goofish\.com/item\?id=\d+", url)
                    or url in collected or (consumer_only and UNRELATED_LISTING.search(row["title"]))
                    or (consumer_only and re.search(r"包邮|寄送|实物发货|实体相框|印刷成册", row["title"]))):
                continue
            matches.setdefault(url, row)
        collected.update(matches)
        print(f"[闲鱼] {keyword} 保留 {len(matches)} 个符合范围的商品。")
    return list(collected.values())


def confirm_xianyu_login(page):
    try:
        confirmation = input("[闲鱼] 请在当前窗口完成登录并保留窗口。输入 y 开始一轮采样，回车结束。\n> ")
    except EOFError:
        return False
    if confirmation.strip().lower() != "y":
        return False
    if page.is_closed() or urllib.parse.urlsplit(page.url).hostname not in ("www.goofish.com", "goofish.com"):
        print("[闲鱼] 确认后需保留已返回闲鱼网站的窗口，本轮结束。")
        return False
    return True


def save_login_records(conn, captured, limits, targets, *, consumer_once=False):
    """Recheck the allowance under a write lock. Only new rows use the daily allocation."""
    import radar_cli
    added = 0
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        now = market_now()
        remaining = login_remaining(conn, limits, now)
        rows = list(captured)
        random.shuffle(rows)
        for rec in rows:
            name = next((key for key, prefix in LOGIN_CHANNELS.items() if rec["channel"].startswith(prefix)), None)
            if name not in targets or not remaining.get(name):
                continue
            if radar_cli.insert_signal(
                conn=conn, channel=rec["channel"],
                source_tier="登录态目录" if consumer_once else "真机XHR实时抓包",
                category="消费级虚拟服务" if consumer_once else rec["category"],
                query_term=rec["query_term"], title=rec["title"], content=rec["content"],
                author_or_app=rec["author"], metric_primary=rec["m1"],
                metric_secondary="评论未获取" if consumer_once else rec["m2"],
                rating_or_price=rec["price"], source_url=rec["url"], published_at=rec["pub"],
                collected_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                source_published_at=rec.get("source_pub", ""), published_time_source="xiaohongshu_publish_label",
            ):
                remaining[name] -= 1
                added += 1
    return added


def run_browser_collector(mode: str, targets: List[str], keywords: List[str], *, consumer_once=False,
                          scheduled_at=None, paused=None) -> int:
    import radar_cli
    from collab_utils import dump_db_to_jsonl, sync_db_from_jsonl
    from persona_and_freshness import ensure_columns, enrich_all_signals

    if mode != "login":
        limits = login_limits(BASE_DIR)
        conn = radar_cli.get_conn()
        try:
            radar_cli.init_db(conn)
            sync_db_from_jsonl(conn, BASE_DIR, radar_cli.insert_signal)
            remaining = login_remaining(conn, limits, market_now())
        finally:
            conn.close()
        targets = [name for name in targets if name in ("xianyu", "chanmama") and remaining.get(name)]
        if not targets:
            print("[登录态] 当前时段额度已用完或渠道已暂停，跳过访问。")
            return 0
        for name in targets:
            print(f"[登录态] {LOGIN_CHANNELS[name]} 本时段还可新增 {remaining[name]} 条，全天上限 {limits[name]} 条。")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("未检测到 playwright 库，请先在终端执行一次: pip3 install playwright")
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    captured: List[Dict[str, str]] = []
    cur_kw = {"kw": ""}

    with sync_playwright() as p:
        launch_kwargs: Dict[str, Any] = {
            "user_data_dir": str(PROFILE_DIR),
            "headless": False,
            "viewport": {"width": 1360, "height": 860},
        }
        if CHROME_PATH and pathlib.Path(CHROME_PATH).exists():
            launch_kwargs["executable_path"] = CHROME_PATH

        context = p.chromium.launch_persistent_context(**launch_kwargs)
        page = context.pages[0] if context.pages else context.new_page()

        if mode == "login":
            if consumer_once:
                page.goto("https://www.goofish.com/", wait_until="domcontentloaded")
                print("[闲鱼] 登录窗口已打开。登录完成后关闭窗口。", flush=True)
            else:
                page.goto("https://www.chanmama.com/", wait_until="domcontentloaded")
                p2 = context.new_page(); p2.goto("https://www.goofish.com/", wait_until="domcontentloaded")
            try:
                page.wait_for_event("close", timeout=300000)
            except Exception:
                pass
            context.close()
            return 0

        if paused is None:
            paused = set()

        def on_response(resp):
            u = resp.url
            if "api-service.chanmama.com" not in u or "chanmama" not in targets or "chanmama" in paused:
                return
            if resp.status in (401, 403, 429):
                paused.add("chanmama")
                return
            if resp.status == 200 and "json" in resp.headers.get("content-type", ""):
                try:
                    if not any(skip in u for skip in ["/config/", "/user/", "aiQuestion"]):
                        captured.extend(parse_chanmama_response(u, resp.json(), cur_kw["kw"]))
                except (ValueError, TypeError, KeyError):
                    paused.add("chanmama")

        if consumer_once:
            if mode == "login_collect":
                page.goto("https://www.goofish.com/", wait_until="domcontentloaded", timeout=15000)
                if not confirm_xianyu_login(page):
                    context.close()
                    return 0
            captured = collect_xianyu_once(page, keywords)
        else:
            page.on("response", on_response)

        if not consumer_once and "xianyu" in targets:
            captured.extend(collect_xianyu_once(page, keywords, consumer_only=False, paused=paused))

        if "chanmama" in targets:
            cm_pages = [
                ("抖音带货销量商品榜", "https://www.chanmama.com/promotionRank/tikGoodsSale/"),
                ("抖音带货爆款视频榜", "https://www.chanmama.com/awemeRank/promotionAweme/"),
            ]
            terms = ["错题", "桌面宠物", "软件", "课程"]
            if scheduled_at is not None:
                hour = scheduled_at.hour
                cm_pages = [cm_pages[hour % len(cm_pages)]]
                terms = [terms[(hour // 2) % len(terms)]] if remaining["chanmama"] >= 8 else []
            for label, cm_url in cm_pages:
                if "chanmama" in paused:
                    break
                cur_kw["kw"] = label
                print(f"[蝉妈妈抓包] 正在读取: {label}")
                try:
                    response = page.goto(cm_url, wait_until="domcontentloaded", timeout=18000)
                    if response is None or response.status >= 400:
                        paused.add("chanmama")
                        break
                    page.wait_for_timeout(4000)
                    for kw in [*terms, None]:
                        if "chanmama" in paused or re.search(r"login|captcha|verify", page.url, re.I) or page.get_by_text(
                                re.compile("请输入验证码|安全验证|请先登录|访问过于频繁")).count():
                            paused.add("chanmama")
                            break
                        if kw is None:
                            break
                        inps = page.locator("input:visible:not([readonly])[placeholder*='商品'], input:visible:not([readonly])[placeholder*='视频'], input:visible:not([readonly])[placeholder*='关键'], input:visible:not([readonly])[placeholder*='搜索']")
                        if inps.count() > 0:
                            cur_kw["kw"] = kw
                            inps.first.fill(kw)
                            inps.first.press("Enter")
                            page.wait_for_timeout(3500)
                except Exception as exc:
                    paused.add("chanmama")
                    print(f"  [WARN] 蝉妈妈停止 ({label}): {type(exc).__name__}")
                    break

        context.close()

    if not captured:
        print("[登录态] 本轮未新增样本。")
        return 0
    conn = radar_cli.get_conn()
    radar_cli.init_db(conn)
    ensure_columns(conn)
    sync_db_from_jsonl(conn, BASE_DIR, radar_cli.insert_signal)
    added = save_login_records(conn, captured, limits, targets, consumer_once=consumer_once)
    if scheduled_at is not None and not added:
        conn.close()
        return 0

    stats = radar_cli.clean_and_tag_signals(conn)
    rep = enrich_all_signals(conn, market_today().isoformat())
    if scheduled_at is None:
        dump_db_to_jsonl(conn, BASE_DIR)
        (BASE_DIR / "data" / "persona_stats.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    from export_dashboard import export_all
    export_all(conn, BASE_DIR, with_comments=consumer_once or scheduled_at is not None)
    conn.close()
    print(f"[AUTO-BROWSER] 采集完毕：截获候选={len(captured)} 条，去重后新增入库={added} 条 | 当前库内总信号={stats['total']} (有效={stats['valid']})")
    return added


def main():
    parser = argparse.ArgumentParser(description="蝉妈妈/闲鱼/小红书真机 XHR 精确抓包器")
    parser.add_argument("--login", action="store_true", help="打开 Chrome 扫码登录一次并保存 Cookie")
    parser.add_argument("--collect", action="store_true", help="全自动拦截 XHR 数据包入库")
    parser.add_argument("--targets", help="目标平台: xianyu,chanmama")
    parser.add_argument("--consumer-once", action="store_true", help="使用闲鱼消费服务词执行一轮采样，遇到验证或异常即停止")
    parser.add_argument(
        "--keywords",
        help="逗号分隔的搜索词",
    )
    args = parser.parse_args()
    mode = "login" if args.login else "collect"
    if args.consumer_once and args.login and args.collect:
        mode = "login_collect"
    targets = [t.strip() for t in (args.targets or ("xianyu" if args.consumer_once else "xianyu,chanmama")).split(",") if t.strip()]
    key = "consumer_once_keywords" if args.consumer_once else "browser_xhr_keywords"
    keywords = [k.strip() for k in (args.keywords or load_default_keywords(key)).split(",") if k.strip()]
    if args.consumer_once and (targets != ["xianyu"] or not 1 <= len(keywords) <= 4):
        parser.error("单轮采样仅支持闲鱼，关键词需为 1 至 4 个")
    run_browser_collector(mode=mode, targets=targets, keywords=keywords, consumer_once=args.consumer_once)


if __name__ == "__main__":
    main()
