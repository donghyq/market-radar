#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Market Radar 团队通用交互式采集与协同向导 (兼容 macOS / Windows / Linux)
非技术成员无需记忆命令行参数，直接运行 `python3 run_radar.py` 或双击启动脚本即可按数字菜单操作。
"""

import argparse
import datetime
import os
import uuid
import json
import pathlib
import re
import threading
import time
import subprocess
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent
SCRIPTS = ROOT / "scripts"
PY = sys.executable


def run_script(script_name: str, extra_args=None) -> int:
    cmd = [PY, "-X", "utf8", str(SCRIPTS / script_name)] + (extra_args or [])
    print("\n>>> 执行:", " ".join(cmd), flush=True)
    started = time.monotonic()
    code = subprocess.run(cmd, cwd=str(ROOT)).returncode
    if os.getenv("MR_BATCH_ID"):
        stage = extra_args[0] if extra_args else script_name
        print(f"[采集步骤] {stage} {time.monotonic() - started:.2f}s exit={code}", flush=True)
    return code


def ensure_playwright():
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        print("\n[首次自动配置] 正在为您安装浏览器抓包依赖 playwright ...")
        res = subprocess.run([PY, "-m", "pip", "install", "playwright"])
        return res.returncode == 0


def run_xianyu_once():
    if not ensure_playwright():
        return 1
    return run_script("auto_browser_collector.py", ["--login", "--collect", "--consumer-once"])


class BatchProgress:
    """Resume an interrupted job locally or restore the failed stages of a published batch."""

    def __init__(self, batch, context, publish_comments):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", batch):
            raise ValueError("无效采集批次")
        self.path = ROOT / ".market-radar" / "progress" / f"{batch}.json"
        self.lock = threading.Lock()
        self.done = set()
        self.failed = {}
        self.meta = dict(scope=context["MR_SCOPE"], scheduled=os.getenv("RADAR_SLOT", "manual"),
                         public=publish_comments)
        self.complete = False
        summaries = list((ROOT / "data/coverage").glob(f"*/runs/{batch}/summary.json"))
        if len(summaries) > 1:
            raise ValueError("同一批次存在多份汇总")
        previous = summaries[0] if summaries else self.path
        if previous.exists():
            state = json.loads(previous.read_text(encoding="utf-8"))
            if any(state.get(k, v) != v for k, v in self.meta.items()):
                raise ValueError("同一批次不能变更任务范围、时段或评论发布设置")
            context["MR_WINDOW_END"] = state["started"]
            self.done.update(state.get("completed_steps", []))
            if summaries:
                latest = ROOT / "data/collection_status.json"
                current = json.loads(latest.read_text(encoding="utf-8")) if latest.exists() else {}
                if current.get("batch_id") != batch and current.get("checked", "") > state["checked"]:
                    # A late rerun must not replace a newer published window.
                    self.complete = True
                elif not state.get("failed_steps") and not self.path.exists():
                    self.complete = True

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        state = dict(self.meta, started=os.environ["MR_WINDOW_END"], completed_steps=sorted(self.done))
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(state), encoding="utf-8")
        temp.replace(self.path)

    def run(self, name, args=None):
        step = name if not args else args[0]
        if step in self.done:
            return 0
        code = run_script(name, args) if args else run_script(name)
        with self.lock:
            if code:
                self.failed[step] = code
            else:
                self.done.add(step)
            self.save()
        return code


def collect_market(run):
    discovery_status = run("auto_discover_ideas.py")
    market_status = run("radar_cli.py", ["update-market", "--daily-sample"])
    return discovery_status or market_status


def collect_domains(*, daily=False, history=False, allow_partial=False, publish_comments=False, market_only=False):
    if daily:
        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
        batch = os.environ.get("RADAR_RUN_ID") or f"{now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
        context = dict(MR_BATCH_ID=batch, MR_WINDOW_END=now.isoformat(timespec="seconds"),
                       MR_SCOPE="market" if market_only else "full", MR_PARTIAL="0")
        progress = None
        if os.getenv("RADAR_RUN_ID"):
            progress = BatchProgress(batch, context, publish_comments)
            if progress.complete:
                print(f"批次 {batch} 已导出或已有更新批次，继续核对发布结果。")
                return 0
        context.update(MR_FAILED_STEPS="[]", MR_COMPLETED_STEPS="[]")
        previous = {name: os.environ.get(name) for name in context}
        os.environ.update(context)
        try:
            return _collect(daily, history, allow_partial, publish_comments, market_only, progress)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    return _collect(daily, history, allow_partial, publish_comments, market_only)


def _collect(daily, history, allow_partial, publish_comments, market_only, progress=None):
    run = progress.run if progress else run_script
    if publish_comments:
        restore_status = run_script("radar_cli.py", ["restore-published-comments"])
        if restore_status:
            return restore_status
    if progress:
        # Preserve the original sampling window even if the first source is interrupted.
        progress.save()
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [] if market_only else [pool.submit(run, "collect_institutions.py", [domain] + (["--history"] if history else [])) for domain in ("policy", "enterprise")]
        if market_only:
            tasks.append(pool.submit(collect_market, run))
            if daily and os.getenv("RADAR_SLOT") == "20 1 * * *":
                tasks.append(pool.submit(run, "frontier_events.py"))
        elif daily:
            tasks.extend((
                pool.submit(run, "tech_radar.py"),
                pool.submit(run, "frontier_events.py"),
                pool.submit(collect_market, run),
            ))
        statuses = [task.result() for task in tasks]
    if progress and publish_comments and "update-market" in progress.failed:
        # Exit 3 means individual sources failed but radar_cli finished the archive.
        # An interrupted writer must leave the batch open for checkpoint recovery.
        if progress.failed["update-market"] != 3:
            return progress.failed["update-market"]
    scheduled_feedback = daily and os.getenv("RADAR_SLOT") in ("20 1 * * *", "20 6 * * *")
    if not history and (not market_only or scheduled_feedback):
        product_args = ["collect-product-feedback"] + (["--daily-sample"] if daily else [])
        statuses.append(run("radar_cli.py", product_args))
    export_args = ["export", "--publish-comments"] if publish_comments else ["export"]
    if daily:
        os.environ["MR_PARTIAL"] = "1" if any(statuses) else "0"
    if progress:
        os.environ["MR_COMPLETED_STEPS"] = json.dumps(sorted(progress.done))
        os.environ["MR_FAILED_STEPS"] = json.dumps(sorted(progress.failed))
    export_status = run_script("radar_cli.py", export_args)
    if export_status:
        return export_status
    if progress:
        progress.path.unlink(missing_ok=True)
    failed = next((code for code in statuses if code), 0)
    if failed and allow_partial:
        print("部分来源未完成，已导出本轮成功入库的资料。", flush=True)
        return 0
    return failed


def open_local_workbench():
    if run_script("radar_cli.py", ["export", "--with-comments"]):
        print("本地工作台生成失败，请查看上方错误。")
        return
    html_file = ROOT / ".market-radar" / "index.html"
    if not html_file.is_file():
        print("未找到生成的本地工作台。")
        return
    webbrowser.open(html_file.as_uri())
    print("已在默认浏览器打开:", html_file)


def menu():
    while True:
        print("\n============================================================")
        print("  Market Radar · 团队市场信号采集与协同总台")
        print("============================================================")
        print("  [1] 日常免登录采集（市场、政策、企业及技术雷达）")
        print("  [2] 首次扫码保存闲鱼 / 蝉妈妈登录态（用于商品和榜单采集）")
        print("  [3] 使用本机登录态采集闲鱼价格、想要数和蝉妈妈榜单")
        print("  [4] 查看或添加团队长期监测词库 (config/watch_keywords.json)")
        print("  [5] 将我本机新抓的数据与团队 GitHub 总库安全合并并发布线上看板")
        print("  [6] 生成并打开本地最新工作台（含评论）")
        print("  [7] 免登录补采库内 V2EX / GitHub Issues 的公开评论并打开本地工作台")
        print("  [8] 闲鱼消费服务单轮采样（在同一窗口登录并采集）")
        print("  [9] 免登录补采已收录消费产品的公开评价")
        print("  [10] 更新政策、企业公开信息和产品市场反响")
        print("  [11] 归档 2025 年就业调研原始文件")
        print("  [12] 回补 1978 年以来的政策与企业档案")
        print("  [13] 补采已登记产品的公开评价并打开本地工作台")
        print("  [0] 退出")
        print("------------------------------------------------------------")
        choice = input("请输入功能编号 [0-12] 并回车: ").strip()

        if choice == "0":
            print("已退出。")
            break
        elif choice == "1":
            collect_domains(daily=True)
        elif choice == "2":
            if ensure_playwright():
                run_script("auto_browser_collector.py", ["--login"])
        elif choice == "3":
            if not ensure_playwright():
                continue
            kw = input("\n请输入你想抓取的关键词（多个词用逗号隔开，直接回车则使用团队默认词库）:\n> ").strip()
            tg = input("请选择采集平台 [直接回车=闲鱼和蝉妈妈 / 仅闲鱼输入 xianyu]:\n> ").strip()
            args = ["--collect"]
            if tg:
                args += ["--targets", tg]
            if kw:
                args += ["--keywords", kw]
            run_script("auto_browser_collector.py", args)
        elif choice == "4":
            cfg_p = ROOT / "config" / "watch_keywords.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            print("\n当前团队共享抓包词库:", ", ".join(cfg.get("browser_xhr_keywords", [])))
            new_kw = input("输入要永久追加到团队词库的新词（逗号分隔，直接回车跳过）:\n> ").strip()
            if new_kw:
                for k in [x.strip() for x in new_kw.replace("，", ",").split(",") if x.strip()]:
                    if k not in cfg["browser_xhr_keywords"]:
                        cfg["browser_xhr_keywords"].append(k)
                cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                print("已保存最新词库:", ", ".join(cfg["browser_xhr_keywords"]))
        elif choice == "5":
            print("\n正在拉取团队远端最新数据、执行无损去重合并并同步至 GitHub...")
            run_script("sync_github.py")
        elif choice in ("6", "7"):
            if choice == "7" and run_script("radar_cli.py", ["collect-comments"]):
                print("公开评论采集失败，请查看上方错误。")
                continue
            open_local_workbench()
        elif choice == "8":
            run_xianyu_once()
        elif choice == "9":
            if run_script("radar_cli.py", ["collect-consumer-reviews"]) == 0:
                webbrowser.open((ROOT / ".market-radar" / "index.html").as_uri())
        elif choice == "10":
            collect_domains()
        elif choice == "11":
            if not run_script("import_employment.py"):
                open_local_workbench()
        elif choice == "12":
            collect_domains(history=True)
        elif choice == "13":
            run_script("radar_cli.py", ["collect-product-feedback"])
            open_local_workbench()
        else:
            print("无效选项，请输入 0~13。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Market Radar 采集向导。省略命令打开交互菜单。")
    parser.add_argument("action", nargs="?", choices=("run-all", "run-market", "run-login-schedule", "login-plan",
                                                      "collect-consumer-reviews", "export-local", "xianyu-once",
                                                      "collect-institutions", "backfill-institutions", "import-employment", "collect-product-feedback"),
                        help="日常采集、免登录补采消费评价、导出本地看板或闲鱼单轮采样")
    parser.add_argument("--allow-partial", action="store_true", help="来源失败时仍导出已入库资料，导出失败仍返回错误")
    parser.add_argument("--publish-comments", action="store_true", help="托管采集时恢复和更新公开评论归档")
    args = parser.parse_args(argv)
    if args.publish_comments and args.action not in ("run-all", "run-market"):
        parser.error("--publish-comments 仅适用于 run-all 或 run-market")
    if args.action is None:
        menu()
        return 0
    if args.action == "xianyu-once":
        return run_xianyu_once()
    if args.action in ("login-plan", "run-login-schedule"):
        return run_script("login_schedule.py", ["--run"] if args.action == "run-login-schedule" else [])
    if args.action in ("run-all", "run-market", "collect-institutions"):
        return collect_domains(daily=args.action != "collect-institutions", market_only=args.action == "run-market", allow_partial=args.allow_partial,
                               publish_comments=args.publish_comments)
    if args.action == "backfill-institutions":
        return collect_domains(history=True, allow_partial=args.allow_partial)
    if args.action == "collect-product-feedback":
        status = run_script("radar_cli.py", [args.action])
        public = run_script("radar_cli.py", ["export"])
        local = run_script("radar_cli.py", ["export", "--with-comments"])
        return public or local or status
    if args.action == "import-employment":
        return run_script("import_employment.py") or run_script("radar_cli.py", ["export", "--with-comments"])
    command = ["export", "--with-comments"] if args.action == "export-local" else [args.action]
    return run_script("radar_cli.py", command)


if __name__ == "__main__":
    raise SystemExit(main())
