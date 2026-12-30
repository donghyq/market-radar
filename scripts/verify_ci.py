#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Market Radar CI 核心门禁校验脚本：
1. 数据完整性与无重复 ID 校验（signals_master.jsonl）；
2. 线上公开首屏 docs/index.html 体积预算（默认 <= 1,500 KB）与拆分载荷（hosted-market.json / hosted-institutions.json）完整性校验；
3. 公开产物隐私边界守门（禁止出现本地 author_profile_url 或私密招聘 cohort 字段）；
4. 核心立项卡 evidence_ids 有效性校验；
5. Playwright 无头浏览器全主/子标签页冒烟测试（市场 / 立项深挖 / 企业 / 政策 / 团队 / 技术雷达），断言零 JS pageerror。
"""

import argparse
import http.server
import json
import pathlib
import socketserver
import threading
import time
from urllib.parse import urlsplit
from hosted_payloads import read_payload

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent


def extract_bundle_from_html(html_path: pathlib.Path) -> dict:
    text = html_path.read_text(encoding="utf-8")
    raw = text.split("const DATA = ", 1)[1].split(";\n</script>", 1)[0]
    return json.loads(raw)


def check_data_integrity(base_dir: pathlib.Path, max_docs_html_kb: int = 1500) -> dict:
    errors = []

    jsonl_path = base_dir / "data/signals/signals_master.jsonl"
    if not jsonl_path.is_file():
        errors.append("缺少 data/signals/signals_master.jsonl")
    else:
        seen_ids = set()
        for lineno, line in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"signals_master.jsonl 第 {lineno} 行 JSON 解析失败: {exc}")
                continue
            sid = rec.get("id")
            if sid in seen_ids:
                errors.append(f"signals_master.jsonl 存在重复信号 ID: {sid}")
            seen_ids.add(sid)

    docs_html = base_dir / "docs/index.html"
    if not docs_html.is_file():
        errors.append("缺少 docs/index.html")
        return {"errors": errors}

    docs_kb = docs_html.stat().st_size / 1024
    if docs_kb > max_docs_html_kb:
        errors.append(f"线上首屏 docs/index.html 体积 {docs_kb:.1f} KB 超过预算上限 {max_docs_html_kb} KB")

    bundle = extract_bundle_from_html(docs_html)
    if "comment_coverage" in bundle:
        errors.append("docs/index.html 首屏不应内联本地评论统计 comment_coverage")

    hosted = bundle.get("hosted_assets") or {}
    market_rel = urlsplit(hosted.get("market", "")).path
    inst_rel = urlsplit(hosted.get("institutions", "")).path
    for chunk in hosted.get("comment_chunks") or []:
        chunk_rel = urlsplit(chunk).path
        if not (docs_html.parent / chunk_rel).is_file():
            errors.append(f"缺少线上评论分片文件: {chunk_rel}")

    all_public_signals = list(bundle.get("signals") or [])
    market_kb = 0.0
    inst_kb = 0.0

    if market_rel:
        mp = docs_html.parent / market_rel
        if not mp.is_file():
            errors.append(f"缺少线上市场载荷文件: {mp}")
        else:
            market_kb = mp.stat().st_size / 1024
            m_data = json.loads(read_payload(mp))
            all_public_signals = list(m_data.get("signals") or [])
            if jsonl_path.is_file() and {r["id"] for r in all_public_signals} != seen_ids:
                errors.append("市场归档与看板信号 ID 不一致，停止发布")
            if not m_data.get("market_heat"):
                errors.append("hosted-market.json 缺少 market_heat 数据")

    if inst_rel:
        ip = docs_html.parent / inst_rel
        if not ip.is_file():
            errors.append(f"缺少线上企业政策载荷文件: {ip}")
        else:
            inst_kb = ip.stat().st_size / 1024
            i_data = json.loads(read_payload(ip))
            inst_obj = i_data.get("institutions") or {}
            if any(r.get("cohort") for r in inst_obj.get("job_postings", [])):
                errors.append("公开企业载荷混入了内部 cohort 字段")
            if "employment_surveys" in inst_obj:
                errors.append("公开企业载荷混入了内部 employment_surveys 字段")
            enterprise_total = sum(len(inst_obj.get(table) or [])
                                   for table in ("research_directions", "job_postings", "financial_reports"))
            if (bundle.get("nav_counts") or {}).get("enterprise_total") != enterprise_total:
                errors.append("首屏企业信息计数与企业载荷记录总数不一致")
            profiles = i_data.get("enterprise_directory", {}).get("profiles") or {}
            archive = base_dir / "data/enterprise_profiles.json"
            if archive.is_file():
                companies = json.loads(archive.read_text(encoding="utf-8"))["companies"]
                if not companies or profiles.keys() != companies.keys():
                    errors.append("托管版企业档案与企业名录不一致")
            if bundle.get("nav_counts", {}).get("enterprise_profiles") != len(profiles):
                errors.append("首屏企业档案数与托管版企业名录不一致")

    for row in all_public_signals:
        if row.get("author_profile_url"):
            errors.append(f"公开信号混入了用户主页链接 author_profile_url: {row.get('id')}")
            break

    public_ids = {row.get("id") for row in all_public_signals}
    for proj in bundle.get("projects") or []:
        eids = proj.get("evidence_ids") or []
        if eids and not any(eid in public_ids for eid in eids):
            errors.append(f"立项卡 {proj.get('code')} 的 evidence_ids ({eids[:3]}...) 在公开信号中全部缺失")

    return {
        "errors": errors,
        "docs_html_kb": round(docs_kb, 1),
        "market_kb": round(market_kb, 1),
        "inst_kb": round(inst_kb, 1),
        "signals": len(all_public_signals),
        "projects": len(bundle.get("projects") or []),
    }


def check_docs_file_sizes(base_dir: pathlib.Path, max_mb: int = 24) -> dict:
    """发布目录 docs/ 单文件体积守门：托管平台对单个文件有体积上限，超限会导致整站发布失败。"""
    limit = max_mb * 1024 * 1024
    docs = base_dir / "docs"
    errors = []
    largest = 0.0
    if docs.is_dir():
        for path in sorted(docs.rglob("*")):
            if not path.is_file():
                continue
            size = path.stat().st_size
            if size > limit * 0.85:
                print(f"[CI-WARN] {path.name} 占单文件预算 {size/limit:.0%}")
            largest = max(largest, size)
            if size > limit:
                errors.append(
                    f"发布目录文件 {path.relative_to(base_dir).as_posix()} 体积 {size / 1048576:.1f} MiB 超过上限 {max_mb} MiB"
                )
    return {"errors": errors, "largest_mb": round(largest / 1048576, 1)}


def check_browser_smoke(base_dir: pathlib.Path, chrome_path: str = "") -> dict:
    from playwright.sync_api import sync_playwright

    docs_dir = base_dir / "docs"

    class QuietServer(socketserver.TCPServer):
        allow_reuse_address = True

    class SilentHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(docs_dir), **kwargs)
        def log_message(self, format, *args):
            return

    errors = []
    timings = {}
    with QuietServer(("127.0.0.1", 0), SilentHandler) as httpd:
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as p:
                launch_args = {"headless": True}
                if chrome_path and pathlib.Path(chrome_path).is_file():
                    launch_args["executable_path"] = chrome_path
                browser = p.chromium.launch(**launch_args)
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page_errors = []
                page.on("pageerror", lambda e: page_errors.append(str(e)))

                t0 = time.perf_counter()
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="domcontentloaded")
                page.wait_for_selector("#watchList .watch-item", timeout=10000)
                timings["first_paint_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                enterprise_badge = page.locator('.nav-primary [data-section="enterprise"] .nav-record-count')
                initial_count = enterprise_badge.inner_text()
                expected_count = page.evaluate("DATA.nav_counts.enterprise_total.toLocaleString('zh-CN')")
                if initial_count != expected_count:
                    errors.append(f"企业数据加载前的导航计数为 {initial_count}，预期为 {expected_count}")

                # 1. 市场信息全部子页（验证懒加载市场信号、热力双图与桑基图）
                page.locator('button[data-panel="tab-deep-dive"]').click()
                page.wait_for_selector("#tab-deep-dive:not([hidden]) .dd-module", timeout=10000)
                module_count = page.locator("#tab-deep-dive .dd-module").count()
                if module_count != 4:
                    errors.append(f"立项深挖页面渲染出 {module_count} 个模块，预期 4 个")

                page.locator('button[data-panel="tab-heat"]').click()
                page.wait_for_selector("#heatChart", timeout=15000)
                page.wait_for_selector("#heatIndexChart", timeout=15000)

                page.locator('button[data-panel="tab-product-aggregation"]').click()
                page.wait_for_selector("#productFlowCanvas", timeout=15000)

                page.locator('button[data-panel="tab-persona"]').click()
                page.wait_for_timeout(120)

                page.locator('button[data-panel="tab-signals"]').click()
                page.wait_for_selector("#sigTbody tr", timeout=15000)
                timings["sig_rows"] = page.locator("#sigTbody tr").count()

                # 2. 企业信息全部子页（验证懒加载企业目录、产品与营收）
                # Simulate a missing fragment. The shell's hiring targets must never
                # be rendered as the directory, even after the automatic retry.
                failed_requests = []

                def fail_fragment(route):
                    failed_requests.append(route.request.url)
                    route.fulfill(status=503, body="temporarily unavailable")

                manifest = "data/hosted-institutions.json"
                parts = json.loads((docs_dir / manifest).read_text(encoding="utf-8")).get("parts")
                fragment = "**/" + (urlsplit(parts[0]).path if parts else manifest) + "*"
                page.route(fragment, fail_fragment)
                page.locator('button[data-section="enterprise"]').click()
                page.wait_for_selector("#tab-directions:not([hidden])", timeout=15000)
                retry = page.locator("#tab-directions [role=alert] button")
                retry.wait_for(timeout=15000)
                if len(failed_requests) != 2 or page.locator("#tab-directions .inst-head-count").count():
                    errors.append("企业分片失败后未按预期重试，或误显示了不完整的企业名录")
                page.unroute(fragment, fail_fragment)
                retry.click()
                page.wait_for_function("() => window.__INST_LOADED__ === true", timeout=15000)
                page.wait_for_selector("#tab-directions .inst-head-count", timeout=15000)
                timings["enterprise_profiles"] = page.evaluate("Object.keys(DATA.enterprise_directory.profiles).length")
                if timings["enterprise_profiles"] != page.evaluate("DATA.nav_counts.enterprise_profiles"):
                    errors.append("重新加载后企业档案数与发布数量不一致")
                loaded_count = page.evaluate(
                    "ENTERPRISE_TABLES.reduce((total, table) => total + (DATA.institutions[table]?.length || 0), 0).toLocaleString('zh-CN')"
                )
                if enterprise_badge.inner_text() != loaded_count:
                    errors.append(f"企业数据加载后的导航计数与实际 {loaded_count} 条记录不一致")
                for panel in ("tab-products", "tab-finance", "tab-directions"):
                    page.locator(f'button[data-panel="{panel}"]').click()
                    page.wait_for_timeout(150)

                # 3. 政策信息全部子页
                page.locator('button[data-section="policy"]').click()
                page.wait_for_timeout(150)
                page.locator('button[data-panel="tab-events"]').click()
                page.wait_for_timeout(150)

                # 4. 团队信息与技术雷达
                page.locator('button[data-section="team"]').click()
                page.wait_for_timeout(100)
                for panel in ("tab-toolkit", "tab-submit", "tab-whitepaper", "tab-roadmap"):
                    page.locator(f'button[data-panel="{panel}"]').click()
                    page.wait_for_timeout(80)
                page.locator('button[data-section="tech"]').click()
                page.wait_for_timeout(100)

                if page_errors:
                    errors.extend([f"浏览器 JS 报错: {e}" for e in page_errors])
                browser.close()
        finally:
            httpd.shutdown()

    return {"errors": errors, "timings": timings}


def main():
    parser = argparse.ArgumentParser(description="Market Radar CI 质量与性能门禁")
    parser.add_argument("--max-docs-kb", type=int, default=1500, help="docs/index.html 首屏最大允许体积(KB)")
    parser.add_argument("--max-docs-file-mb", type=int, default=24, help="docs/ 下单个文件最大允许体积(MiB)")
    parser.add_argument("--browser", action="store_true", help="运行 Playwright 全模块冒烟测试")
    parser.add_argument("--chrome-path", default="", help="可选本机 Chrome 路径")
    args = parser.parse_args()

    res = check_data_integrity(BASE_DIR, max_docs_html_kb=args.max_docs_kb)
    print(f"[CI-DATA] docs/index.html={res.get('docs_html_kb')} KB, market={res.get('market_kb')} KB, inst={res.get('inst_kb')} KB, signals={res.get('signals')}, projects={res.get('projects')}")
    size_res = check_docs_file_sizes(BASE_DIR, max_mb=args.max_docs_file_mb)
    print(f"[CI-SIZE] docs/ 单文件最大体积={size_res['largest_mb']} MiB（上限 {args.max_docs_file_mb} MiB）")
    all_errors = list(res["errors"]) + list(size_res["errors"])

    if args.browser:
        b_res = check_browser_smoke(BASE_DIR, chrome_path=args.chrome_path)
        print(f"[CI-BROWSER] timings={b_res['timings']}")
        all_errors.extend(b_res["errors"])

    if all_errors:
        for err in all_errors:
            print(f"[CI-FAIL] {err}")
        raise SystemExit(1)
    print("[CI-PASS] 所有数据完整性、隐私边界、首屏体积预算与浏览器全模块冒烟检查通过。")


if __name__ == "__main__":
    main()
