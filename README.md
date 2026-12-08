# Market Radar

市场与产业研究看板，汇总市场信号、企业披露、政策和技术动态，并保留证据来源。

[在线看板](https://donghyq.github.io/market-radar/) · [v0.3.3 发布页](https://github.com/donghyq/market-radar/releases/tag/v0.3.3) · [市场库（含评论）](https://github.com/donghyq/market-radar/releases/download/v0.3.3/market-radar-v0.3.3-market.zip) · [四库整包](https://github.com/donghyq/market-radar/releases/download/v0.3.3/market-radar-v0.3.3-databases.zip)

## v0.3.3 更新

- **企业发展方向**支持按产业大类、细分行业和公司下钻，联动地图与明细。雷达图分别显示研发披露条数和招聘岗位数。
- **产品与市场反响**把公司发布公告和用户评价关联到具体产品，首批覆盖 8 个 App，收录 154 条评价。
- **财务与营收**随产业或公司选择切换季度曲线，按原币展示，并支持固定公司样本比较。

## 本地使用

本地采集和导出需要 Python 3.10 或以上。

1. 下载或克隆仓库，双击 `index.html` 离线查看公开看板。
2. 查看评论和完整证据时，把数据库 ZIP 中的 `db/` 解压到新下载的 `v0.3.3` 项目副本根目录，运行 `python run_radar.py export-local`，打开 `.market-radar/index.html`。
3. 手动采集时，双击 `Windows一键采集向导.bat` 或 `Mac一键采集向导.command`，选 `1` 采集、选 `6` 查看本地看板。也可运行 `python run_radar.py run-all`。

团队成员可用向导选项 `5` 同步公开归档和看板。操作需要 GitHub 仓库写权限和已登录的 GitHub CLI。

## 定时采集与数据

GitHub Actions 每天北京时间 **18:00** 触发一次，增量更新市场、政策、企业和技术四类公开归档及看板。[查看采集任务](https://github.com/donghyq/market-radar/actions/workflows/daily_radar.yml)

`v0.3.3` 的市场库基线快照共有 **36,377 条记录**，其中信号 5,245 条、评论 31,132 条。在线看板可以查看信号和公开评论，托管任务会恢复已有评论并归档新增。四库整包还包含 424 条历史就业记录。

## 团队闲时额度协作（Spare Shift）

成员个人订阅套餐（Codex / Claude Code 等）在窗口重置前若有闲置额度，可通过 `agent-ready` Issue + 本机隔离 worktree 认领团队异步任务、过测试后自动提 PR，实现“共享算力产出，不共享账号凭证”。详见 [闲时额度协作指南](team-toolkit/SPARE_SHIFT.md)。

[版本记录与开发计划](docs/VERSION_HISTORY.md) · [规则库维护](rules/README.md) · [闲时协作指南](team-toolkit/SPARE_SHIFT.md)
