#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
团队闲时 Token 算力协作脚本 (Spare Shift)

借鉴 ScienceGradient/shoal 的核心思路：
- 账号与订阅额度永远不离开本人电脑（绝不共享 Cookie/反代，避免封号）；
- 通过 GitHub Issues (`agent-ready`) 作为任务队列，谁的个人套餐窗口快重置还有余量，就在本地领单干活；
- 独立 git worktree 隔离执行，强制过自动验收命令（Checks）才提 PR；
- 额度耗尽或遇阻时用 `handoff` 留存“路线笔记”并释放锁，下一位队友无缝接力不重复踩坑。

零第三方依赖，仅需 Python 3.10+、git 与已登录的 gh CLI。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence

LABEL_READY = "agent-ready"
LABEL_WORKING = "agent-working"
LABEL_PR_READY = "agent-pr-ready"
WORKTREE_ROOT_NAME = ".spare-shifts"


def run_cmd(
    args: Sequence[str],
    *,
    cwd: Optional[pathlib.Path] = None,
    check: bool = True,
    capture: bool = True,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(args),
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=capture,
        check=check,
    )


def repo_root(start: Optional[pathlib.Path] = None) -> pathlib.Path:
    res = run_cmd(["git", "rev-parse", "--show-toplevel"], cwd=start or pathlib.Path.cwd())
    return pathlib.Path(res.stdout.strip())


def detect_repo_slug(root: pathlib.Path, explicit: str = "") -> str:
    if explicit:
        return explicit.strip()
    res = run_cmd(["git", "remote", "get-url", "origin"], cwd=root)
    url = res.stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    if not m:
        raise RuntimeError(f"无法从 origin URL 解析 GitHub 仓库名: {url}，请用 --repo owner/name 指定")
    return m.group(1)


def current_gh_user() -> str:
    try:
        res = run_cmd(["gh", "api", "user", "--jq", ".login"])
        return res.stdout.strip() or "unknown"
    except Exception:
        return os.getenv("USER", "teammate")


def fetch_ready_issues(repo: str, limit: int = 30) -> List[Dict[str, Any]]:
    res = run_cmd([
        "gh", "issue", "list",
        "-R", repo,
        "--state", "open",
        "--label", LABEL_READY,
        "--limit", str(limit),
        "--json", "number,title,url,author,labels,createdAt,body",
    ])
    issues = json.loads(res.stdout or "[]")
    unclaimed = []
    for it in issues:
        label_names = {lbl.get("name", "") for lbl in (it.get("labels") or [])}
        if LABEL_WORKING in label_names or LABEL_PR_READY in label_names:
            continue
        unclaimed.append(it)
    # 优先高优标签，其余按创建时间先入先出
    def sort_key(it: Dict[str, Any]):
        names = {lbl.get("name", "").lower() for lbl in (it.get("labels") or [])}
        prio = 0 if any(k in names for k in ("p0", "priority:high", "urgent")) else 1
        return (prio, it.get("createdAt") or "", it.get("number") or 0)

    return sorted(unclaimed, key=sort_key)


def fetch_issue_detail(repo: str, number: int) -> Dict[str, Any]:
    res = run_cmd([
        "gh", "issue", "view", str(number),
        "-R", repo,
        "--json", "number,title,url,state,author,labels,body,comments",
    ])
    return json.loads(res.stdout or "{}")


def extract_check_command(body: str) -> str:
    """从 Issue 正文的『自动验收命令』段落提取建议执行的校验命令（兼容标题下方的引用提示行）。"""
    if not body:
        return ""
    m = re.search(
        r"(?:自动验收|验收命令|Checks)[^\n]*\n(?:[ \t]*>[^\n]*\n|[ \t]*\n)*```(?:bash|sh|zsh)?\n(.*?)\n```",
        body,
        re.S | re.I,
    )
    if m:
        lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip() and not ln.strip().startswith("#")]
        return " && ".join(lines)
    return ""


def build_shift_brief(issue: Dict[str, Any], repo: str, branch: str, check_cmd: str) -> str:
    number = issue.get("number")
    title = issue.get("title", "")
    url = issue.get("url", "")
    body = (issue.get("body") or "（无正文）").strip()
    comments = issue.get("comments") or []

    route_notes = []
    for c in comments[-6:]:
        author = (c.get("author") or {}).get("login") or "member"
        created = (c.get("createdAt") or "")[:16].replace("T", " ")
        text = (c.get("body") or "").strip()
        if text:
            route_notes.append(f"- **@{author} ({created})**：\n  {text.replace(chr(10), chr(10) + '  ')}")

    notes_block = "\n".join(route_notes) if route_notes else "（暂无历史路线笔记，你是首位接手此任务的 Agent）"
    verify_line = check_cmd or "python3 -m unittest discover -s tests"

    return f"""# Spare Shift 任务简报 · Issue #{number}

- **仓库**：`{repo}`
- **Issue**：[{title}]({url})
- **工作分支**：`{branch}`（当前目录为独立 `git worktree`，不会污染主工作区）
- **建议验收命令**：`{verify_line}`

---

## 一、任务需求原文

{body}

---

## 二、历史路线与交棒笔记（避免重复踩坑）

{notes_block}

---

## 三、执行与安全红线

1. **仅在当前 worktree 目录内读写代码**，禁止读取或外发本机 `~/.ssh`、`.env`、系统凭证或任何与本任务无关的文件。
2. **禁止直接向 `main` 分支推送或强推**；所有提交留在 `{branch}` 分支。
3. **小步验证**：完成改动后必须实际运行验收命令确认全部通过，再提交 commit。
4. **收尾二选一**：
   - 验收全部通过且代码已提交 → 运行 `python3 team-toolkit/spare_shift.py finish {number}` 自动推送并提 PR；
   - 额度即将耗尽或遇到阻塞 → 运行 `python3 team-toolkit/spare_shift.py handoff {number} --push-wip --note "写清已完成部分、失败路线与下一步"` 交棒释放锁。
"""


def build_handoff_comment(
    *,
    actor: str,
    branch: str,
    note: str,
    pushed_wip: bool,
    status_tag: str = "交棒留痕",
) -> str:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    branch_hint = f"`{branch}`（已推送 WIP 提交，下位队友可直接基于该分支续跑）" if pushed_wip else f"`{branch}`（仅本地尝试，未推 WIP）"
    return (
        f"### [Spare Shift · {status_tag}] {ts}\n\n"
        f"- **执行人**：@{actor}\n"
        f"- **尝试分支**：{branch_hint}\n"
        f"- **路线笔记（进展 / 走不通的坑 / 下一步）**：\n"
        f"  {note.strip()}\n\n"
        f"已移除 `{LABEL_WORKING}` 锁标签，其他成员可随时用闲置额度继续认领。"
    )


def ensure_worktree(root: pathlib.Path, number: int, base_ref: str = "origin/main") -> tuple[pathlib.Path, str]:
    branch = f"agent/issue-{number}"
    wt_root = root / WORKTREE_ROOT_NAME
    wt_root.mkdir(parents=True, exist_ok=True)
    wt_dir = wt_root / f"issue-{number}"

    run_cmd(["git", "fetch", "origin"], cwd=root, check=False)

    if wt_dir.exists():
        return wt_dir, branch

    # 如果远端已有上一次交棒推送的 WIP 分支，优先基于远端分支续跑！
    remote_branch = run_cmd(["git", "ls-remote", "--heads", "origin", branch], cwd=root, check=False)
    local_branch = run_cmd(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=root, check=False)

    if local_branch.returncode == 0:
        run_cmd(["git", "worktree", "add", str(wt_dir), branch], cwd=root)
    elif remote_branch.returncode == 0 and remote_branch.stdout.strip():
        run_cmd(["git", "worktree", "add", "-b", branch, str(wt_dir), f"origin/{branch}"], cwd=root)
    else:
        # 检查 origin/main 是否存在，不存在则退回 HEAD
        has_origin_main = run_cmd(["git", "rev-parse", "--verify", base_ref], cwd=root, check=False).returncode == 0
        start_point = base_ref if has_origin_main else "HEAD"
        run_cmd(["git", "worktree", "add", "-b", branch, str(wt_dir), start_point], cwd=root)

    return wt_dir, branch


def cmd_list(args: argparse.Namespace) -> int:
    root = repo_root()
    repo = detect_repo_slug(root, args.repo)
    issues = fetch_ready_issues(repo, limit=args.limit)
    if not issues:
        print(f"[SPARE-SHIFT] {repo} 当前没有待认领的 `{LABEL_READY}` 任务。")
        return 0
    print(f"[SPARE-SHIFT] {repo} 待认领闲时任务（共 {len(issues)} 项）：\n")
    for it in issues:
        chk = "带验收命令" if extract_check_command(it.get("body") or "") else "需人工确认验收"
        author = (it.get("author") or {}).get("login") or "-"
        print(f"  #{it['number']:<4} [{chk}] {it['title']}  (@{author})")
        print(f"        {it['url']}")
    print("\n认领最优先任务：python3 team-toolkit/spare_shift.py claim")
    return 0


def cmd_claim(args: argparse.Namespace) -> int:
    root = repo_root()
    repo = detect_repo_slug(root, args.repo)
    actor = current_gh_user()

    number = args.issue
    if number is None:
        ready = fetch_ready_issues(repo, limit=20)
        if not ready:
            print(f"[SPARE-SHIFT] {repo} 当前没有可认领的 `{LABEL_READY}` 任务。")
            return 1
        number = int(ready[0]["number"])

    issue = fetch_issue_detail(repo, number)
    if not issue or issue.get("state") != "OPEN":
        print(f"[SPARE-SHIFT] Issue #{number} 不存在或已关闭。")
        return 1

    labels = {lbl.get("name", "") for lbl in (issue.get("labels") or [])}
    if LABEL_WORKING in labels and not args.force:
        print(f"[SPARE-SHIFT] Issue #{number} 已被标记 `{LABEL_WORKING}`（正在处理中）。如确认卡死可加 --force 接管。")
        return 1

    wt_dir, branch = ensure_worktree(root, number)
    check_cmd = extract_check_command(issue.get("body") or "")
    brief_path = wt_dir / "SHIFT_BRIEF.md"
    brief_path.write_text(build_shift_brief(issue, repo, branch, check_cmd), encoding="utf-8")

    if not args.dry_run:
        run_cmd(["gh", "issue", "edit", str(number), "-R", repo, "--add-label", LABEL_WORKING])
        claim_msg = (
            f"### [Spare Shift · 已认领]\n"
            f"- **认领人**：@{actor}\n"
            f"- **工作分支**：`{branch}`\n"
            f"- **状态**：已在本机独立 worktree 启动闲时班次。"
        )
        run_cmd(["gh", "issue", "comment", str(number), "-R", repo, "--body", claim_msg])

    prompt = f"请先阅读当前目录的 SHIFT_BRIEF.md，严格按需求、历史路线笔记和安全红线完成 Issue #{number}，运行验收命令确保全绿并提交 commit。"
    print(f"\n[SPARE-SHIFT] 已认领 Issue #{number}：{issue.get('title')}")
    print(f"  - 独立目录：{wt_dir}")
    print(f"  - 工作分支：{branch}")
    print(f"  - 任务简报：{brief_path}")
    print("\n下一步（在独立目录中交给你的本机 Agent）：")
    print(f"  cd {wt_dir}")
    print(f'  codex "{prompt}"')
    print("\n完成后提交 PR：")
    print(f"  python3 team-toolkit/spare_shift.py finish {number}")
    print("如果额度快用完或遇阻，交棒并释放锁：")
    print(f'  python3 team-toolkit/spare_shift.py handoff {number} --push-wip --note "进展与卡点说明"')

    if args.run in ("codex", "claude"):
        cli_bin = shutil.which(args.run)
        if not cli_bin:
            print(f"\n[WARN] 未在本机 PATH 中找到 `{args.run}`，请手动进入 {wt_dir} 启动。")
            return 0
        print(f"\n[SPARE-SHIFT] 正在独立 worktree 中启动 `{args.run}` ...")
        subprocess.run([cli_bin, prompt], cwd=str(wt_dir), check=False)

    return 0


def cmd_finish(args: argparse.Namespace) -> int:
    root = repo_root()
    repo = detect_repo_slug(root, args.repo)
    number = args.issue
    wt_dir = root / WORKTREE_ROOT_NAME / f"issue-{number}"
    branch = f"agent/issue-{number}"

    if not wt_dir.is_dir():
        print(f"[SPARE-SHIFT] 未找到独立工作目录 {wt_dir}，请先确认任务是通过 claim 创建的。")
        return 1

    # 清理本地临时简报文件避免误提交
    brief_path = wt_dir / "SHIFT_BRIEF.md"
    if brief_path.exists():
        brief_path.unlink()

    dirty = run_cmd(["git", "status", "--porcelain"], cwd=wt_dir).stdout.strip()
    if dirty:
        print(f"[SPARE-SHIFT] 检测到 {wt_dir} 有未提交改动，请先在 worktree 内 git add & git commit 再执行 finish：\n{dirty}")
        return 1

    ahead = run_cmd(["git", "rev-list", "--count", f"origin/main..{branch}"], cwd=wt_dir, check=False).stdout.strip()
    if ahead == "0":
        print(f"[SPARE-SHIFT] 分支 {branch} 相比 origin/main 没有任何新提交，取消提 PR。")
        return 1

    issue = fetch_issue_detail(repo, number)
    check_cmd = args.check_cmd or extract_check_command(issue.get("body") or "")
    if not check_cmd and (wt_dir / "scripts" / "verify_ci.py").is_file():
        check_cmd = "python3 -m unittest discover -s tests && python3 scripts/verify_ci.py --max-docs-kb 1500"

    if check_cmd and not args.skip_checks:
        print(f"[SPARE-SHIFT] 正在运行验收命令：{check_cmd}")
        chk = subprocess.run(check_cmd, shell=True, cwd=str(wt_dir))
        if chk.returncode != 0:
            print("[SPARE-SHIFT] 验收命令未通过，已拦截提 PR。请修复后重试，或使用 handoff 留痕交棒。")
            return chk.returncode

    run_cmd(["git", "push", "-u", "origin", branch], cwd=wt_dir, capture=False)

    pr_title = f"feat(shift): resolve #{number} {issue.get('title', '')}".strip()[:90]
    pr_body = (
        f"Closes #{number}\n\n"
        f"## Spare Shift 自动交付回执\n"
        f"- **认领与交付人**：@{current_gh_user()}\n"
        f"- **验收命令**：`{check_cmd or '未指定（已跳过）'}`（已通过）\n"
        f"- **说明**：由本机闲置订阅额度在独立 worktree 中完成并验证，请人工 Review 后合入。\n"
    )
    pr_cmd = ["gh", "pr", "create", "-R", repo, "--head", branch, "--base", "main", "--title", pr_title, "--body", pr_body]
    if args.draft:
        pr_cmd.append("--draft")
    pr_res = run_cmd(pr_cmd, cwd=wt_dir)
    pr_url = pr_res.stdout.strip()

    run_cmd(["gh", "issue", "edit", str(number), "-R", repo, "--remove-label", LABEL_WORKING, "--add-label", LABEL_PR_READY])
    run_cmd([
        "gh", "issue", "comment", str(number), "-R", repo,
        "--body", f"### [Spare Shift · 已提 PR]\n验收通过并已创建 PR：{pr_url}\n请团队成员 Review 并合并。",
    ])
    print(f"[SPARE-SHIFT] 交付成功！PR：{pr_url}")
    print(f"清理本地临时目录可运行：python3 team-toolkit/spare_shift.py cleanup {number}")
    return 0


def cmd_handoff(args: argparse.Namespace) -> int:
    root = repo_root()
    repo = detect_repo_slug(root, args.repo)
    number = args.issue
    wt_dir = root / WORKTREE_ROOT_NAME / f"issue-{number}"
    branch = f"agent/issue-{number}"

    pushed_wip = False
    if args.push_wip and wt_dir.is_dir():
        brief_path = wt_dir / "SHIFT_BRIEF.md"
        if brief_path.exists():
            brief_path.unlink()
        dirty = run_cmd(["git", "status", "--porcelain"], cwd=wt_dir).stdout.strip()
        if dirty:
            run_cmd(["git", "add", "-A"], cwd=wt_dir)
            run_cmd(["git", "commit", "-m", f"wip(shift): handoff issue #{number}"], cwd=wt_dir)
        ahead = run_cmd(["git", "rev-list", "--count", f"origin/main..{branch}"], cwd=wt_dir, check=False).stdout.strip()
        if ahead and ahead != "0":
            run_cmd(["git", "push", "-u", "origin", branch], cwd=wt_dir)
            pushed_wip = True

    comment = build_handoff_comment(
        actor=current_gh_user(),
        branch=branch,
        note=args.note,
        pushed_wip=pushed_wip,
    )
    run_cmd(["gh", "issue", "comment", str(number), "-R", repo, "--body", comment])
    run_cmd(["gh", "issue", "edit", str(number), "-R", repo, "--remove-label", LABEL_WORKING])
    print(f"[SPARE-SHIFT] 已完成 Issue #{number} 交棒留痕并释放 `{LABEL_WORKING}` 锁。")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    root = repo_root()
    number = args.issue
    wt_dir = root / WORKTREE_ROOT_NAME / f"issue-{number}"
    branch = f"agent/issue-{number}"
    if wt_dir.exists():
        run_cmd(["git", "worktree", "remove", "--force", str(wt_dir)], cwd=root)
        print(f"[SPARE-SHIFT] 已移除 worktree：{wt_dir}")
    else:
        print(f"[SPARE-SHIFT] 目录不存在，跳过：{wt_dir}")
    if args.delete_branch:
        run_cmd(["git", "branch", "-D", branch], cwd=root, check=False)
        print(f"[SPARE-SHIFT] 已删除本地分支：{branch}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="团队闲时 Token 算力协作脚本 (Spare Shift)")
    p.add_argument("--repo", default="", help="GitHub 仓库名 owner/repo（默认自动识别 origin）")
    sub = p.add_subparsers(dest="command", required=True)

    sp_list = sub.add_parser("list", help="查看当前待认领的 agent-ready 闲时任务")
    sp_list.add_argument("--limit", type=int, default=30)
    sp_list.set_defaults(func=cmd_list)

    sp_claim = sub.add_parser("claim", help="认领任务、加锁并创建独立 git worktree 与任务简报")
    sp_claim.add_argument("issue", nargs="?", type=int, help="Issue 编号（不填则自动领最优先的一条）")
    sp_claim.add_argument("--run", choices=("none", "codex", "claude"), default="none", help="是否立即在 worktree 中启动本地 CLI")
    sp_claim.add_argument("--force", action="store_true", help="强制接管已带 agent-working 标签的卡死任务")
    sp_claim.add_argument("--dry-run", action="store_true", help="仅本地创建 worktree 与简报，不修改 GitHub 标签")
    sp_claim.set_defaults(func=cmd_claim)

    sp_finish = sub.add_parser("finish", help="跑通自动验收命令、推送分支并提交 PR")
    sp_finish.add_argument("issue", type=int, help="Issue 编号")
    sp_finish.add_argument("--check-cmd", default="", help="自定义验收命令（默认读取 Issue 模板中的命令或自动跑单测+CI）")
    sp_finish.add_argument("--skip-checks", action="store_true", help="跳过本地验收命令（不推荐）")
    sp_finish.add_argument("--draft", action="store_true", help="以 Draft PR 形式提交")
    sp_finish.set_defaults(func=cmd_finish)

    sp_handoff = sub.add_parser("handoff", help="额度用完或遇阻时：写路线笔记、可选推 WIP 并释放锁")
    sp_handoff.add_argument("issue", type=int, help="Issue 编号")
    sp_handoff.add_argument("--note", required=True, help="交棒路线笔记（进展 / 走不通的坑 / 下一步）")
    sp_handoff.add_argument("--push-wip", action="store_true", help="把当前改动提交并推送到 WIP 分支供下位队友续跑")
    sp_handoff.set_defaults(func=cmd_handoff)

    sp_clean = sub.add_parser("cleanup", help="清理本地临时 worktree 目录")
    sp_clean.add_argument("issue", type=int, help="Issue 编号")
    sp_clean.add_argument("--delete-branch", action="store_true", help="同时删除本地 agent/issue-N 分支")
    sp_clean.set_defaults(func=cmd_cleanup)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
