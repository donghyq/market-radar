# Market Radar

市场与产业研究看板，汇总市场信号、企业披露、政策和技术动态，并保留证据来源。

[在线看板](https://donghyq.github.io/market-radar/) · [最新源码 v0.3.5](https://github.com/donghyq/market-radar/tree/v0.3.5) · [版本记录与开发计划](docs/VERSION_HISTORY.md)

## v0.3.5 更新

- **市场评论与证据**沿用北京时间最近 72 小时的滚动补采和采样前去重。静态上架目录继续可查，人群与时效统计从需求和交易信号计算。
- **企业信息**支持按产业大类、细分行业和公司下钻，联动研发披露、招聘岗位、产品与评价、季度营收和地图。
- **技术雷达**定向收集近期 GitHub 仓库和 Show HN，按能力零件、封装变现和内部提效展示。配置 DeepSeek 时可生成四问分析并复用缓存。
- **工程与团队协作**沿用线上首屏按需加载与 PR CI。Spare Shift 支持用独立 worktree 领单、交棒和提交 PR。[0.3.5 开发计划](docs/DEV_PLAN_0.3.5.md)

数据库下载包来自 **v0.3.3** 的发布快照。[发布页](https://github.com/donghyq/market-radar/releases/tag/v0.3.3) · [市场库（含评论）](https://github.com/donghyq/market-radar/releases/download/v0.3.3/market-radar-v0.3.3-market.zip) · [四库整包](https://github.com/donghyq/market-radar/releases/download/v0.3.3/market-radar-v0.3.3-databases.zip)

## 本地使用

本地采集和导出需要 Python 3.10 或以上。

1. 下载或克隆仓库，双击 `index.html` 离线查看公开看板。
2. 查看评论和完整证据时，把数据库 ZIP 中的 `db/` 解压到新下载的 `v0.3.3` 项目副本根目录，运行 `python run_radar.py export-local`，打开 `.market-radar/index.html`。
3. 手动采集时，双击 `Windows一键采集向导.bat` 或 `Mac一键采集向导.command`，选 `1` 采集、选 `6` 查看本地看板。也可运行 `python run_radar.py run-all`。

团队成员手工提交代码、文档或采集归档时，先推送功能分支，再向 `main` 提交 PR。

## 定时采集与数据

GitHub Actions 每天北京时间 **09:20、14:20** 更新公开市场动态和讨论，**18:00** 更新市场、政策、企业、技术及前沿事件。[查看采集任务](https://github.com/donghyq/market-radar/actions/workflows/daily_radar.yml) · [0.3.6 采集与验收说明](docs/DEV_PLAN_0.3.6.md)

公开市场渠道按日期和平台打乱查询目标，分三轮采集。符合时间和质量要求的新增不设每日条数上限。闲鱼和蝉妈妈各自默认每天最多新增 200 条，按北京时间 24 小时分配，凌晨少、晚间多。小红书保持关闭。使用 `python run_radar.py login-plan` 查看当日安排。已登录的本机可通过 `python run_radar.py run-login-schedule` 启动分时采集，按 Ctrl+C 停止。详见[登录态额度配置](config/login_limits.json)。

`v0.3.3` 的市场库基线快照共有 **36,377 条记录**，其中信号 5,245 条、评论 31,132 条。在线看板可以查看信号和公开评论，托管任务会恢复已有评论并归档新增。四库整包还包含 424 条历史就业记录。

## 团队闲时额度协作（Spare Shift）

成员个人订阅套餐（Codex / Claude Code 等）在窗口重置前若有闲置额度，可通过 `agent-ready` Issue + 本机隔离 worktree 认领团队异步任务、过测试后自动提 PR，实现“共享算力产出，不共享账号凭证”。详见 [闲时额度协作指南](team-toolkit/SPARE_SHIFT.md)。

[规则库维护](rules/README.md) · [闲时协作指南](team-toolkit/SPARE_SHIFT.md)
