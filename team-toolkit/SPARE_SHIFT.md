# 团队闲时额度协作指南（Spare Shift）

## 一句话讲懂：这是干嘛的？

大家手里各自有 Codex / Claude Code / Copilot 等个人订阅套餐，但订阅额度往往有 **5 小时或每周重置窗口**——下班、睡前或周末用不完，到点就白白清零了。

直接互相借账号或搭反代容易触发平台封号。**Spare Shift 的思路反过来：账号和额度永远留在你自己电脑上，我们共享的是“干出来的代码和 PR”。**

```text
队友把明确的小活发成 GitHub Issue（打 agent-ready 标签，写好测试命令）
        │
        ▼
谁手里的订阅额度快重置还有余量，就在自己电脑跑一句 claim 领单
        │  （自动加锁防撞单 + 建独立目录，绝不弄乱你当前正在写的代码）
        ▼
本机 Codex / Claude 在独立目录里写代码、跑通验收测试
        ├── 全部通过 → 跑一句 finish，自动推分支、提 PR 等人工合并
        └── 额度用完或卡住 → 跑一句 handoff，把进度和踩过的坑写回 Issue 并解锁，下位队友接着干
```

---

## 一、什么任务适合放进去？什么不适合？

| 适合放进 `agent-ready` 池子 | 不适合放进池子（别浪费额度） |
| :--- | :--- |
| 需求边界明确、有现成报错或明确验收标准的任务 | 模糊开放性需求（如“把界面做得更好看”） |
| 补单元测试、修某个已知小 Bug、给脚本加参数 | 需要反复跟产品/老板确认方向的大重构 |
| 调研/适配某个开源工具并跑通最小脚本 | 强依赖某个人本地私密登录态或线下硬件的任务 |

---

## 二、三种日常场景（复制命令就能用）

> 前提：本机已装 Python 3.10+、git，且 `gh auth status` 已登录有仓库写权限的 GitHub 账号。

### 场景 1：我有个明确小活，想丢给团队闲置额度来做
1. 打开 GitHub 仓库 → **Issues → New Issue**；
2. 选择模板 **「闲时 Agent 可认领任务 (agent-ready)」**；
3. 写清三件事：**要改什么、允许改哪些文件、跑什么命令算通过**，提交即可（会自动带上绿色 `agent-ready` 标签）。

### 场景 2：我套餐额度快重置了，顺手帮团队干一单
```bash
# 1. 看看池子里有哪些没人领的任务
python3 team-toolkit/spare_shift.py list

# 2. 自动领最优先的一条（也可以写编号，如 claim 12）
#    会自动给 Issue 加 agent-working 锁，并在 .spare-shifts/issue-编号 建好独立工作目录和任务简报
python3 team-toolkit/spare_shift.py claim

# 想领完直接拉起本机 codex 或 claude 开干，可以加上 --run：
python3 team-toolkit/spare_shift.py claim --run codex
```

领单后，终端会打印独立目录路径和一段给 Agent 的提示词。等你的本机 Agent 改完代码并 `git commit` 后，运行：
```bash
# 自动运行 Issue 里的验收测试；只有全部通过才会推分支、提 PR、释放锁
python3 team-toolkit/spare_shift.py finish 12
```

PR 合并后，随时清理本地临时目录：
```bash
python3 team-toolkit/spare_shift.py cleanup 12 --delete-branch
```

### 场景 3：做到一半额度耗尽，或者遇到难题卡住了
**千万别直接关掉窗口不管**（那样下次队友又得从头试一遍）。跑一句交棒命令：
```bash
python3 team-toolkit/spare_shift.py handoff 12 --push-wip \
  --note "已完成数据读取；卡在图表边界渲染，已试过方案A无效，建议下位从 dashboard_app.js 第200行入手"
```
这条命令会自动把你当前的半成品提交推到分支、把你写的路线笔记贴到 Issue 评论区，并摘掉 `agent-working` 锁。下一位队友再 `claim 12` 时，脚本会自动拉你推上去的分支并把你的笔记放进 `SHIFT_BRIEF.md`，直接接着干。

---

## 三、常见问题（团队最关心的 4 件事）

1. **会不会导致我的 Codex / Claude 账号被封？**
   不会。所有调用都在你自己的电脑、你自己的网络环境下发起，和平时你自己写代码没有任何区别，不存在异地多 IP 或账号共享。
2. **会不会弄乱我现在正在开发的分支和未提交文件？**
   不会。脚本使用 `git worktree` 在 `.spare-shifts/issue-<编号>` 单独开一个隔离副本（已加入 `.gitignore`），你主目录当前切在哪个分支、改了一半的代码都完全不受影响。
3. **跑队友建的任务安不安全？**
   仅认领本团队仓库的内部 Issue；领单前用 `list` 看一眼标题和内容，任务简报里也会明确约束 Agent 只在当前 worktree 内读写，不碰本机 `~/.ssh`、`.env` 或其他目录。
4. **怎么知道自己的套餐额度什么时候快过期？**
   可选安装开源桌面工具 **Shoal Workbench**（`ScienceGradient/shoal`，MIT 开源，不登录公网账号即可纯本地运行），能在一个窗口里看到本机所有编程客户端的剩余额度和窗口重置倒计时。
