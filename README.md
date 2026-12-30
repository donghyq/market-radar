# Market Radar

市场与产业研究看板，汇总市场信号、企业披露、政策和技术动态，支持追溯原始证据。

[在线看板](https://donghyq.github.io/market-radar/) · [已发布源码 v0.3.6-r1](https://github.com/donghyq/market-radar/tree/v0.3.6-r1) · [版本记录与开发计划](docs/VERSION_HISTORY.md)

## v0.3.6-r1 更新

[本次热修复](docs/DEV_PLAN_0.3.6.md)针对定时采集超时，增加多来源并行采集、App Store 评价增量翻页和中断续采。

| 功能 | [v0.3.5](docs/DEV_PLAN_0.3.5.md) | [v0.3.6-r1](docs/DEV_PLAN_0.3.6.md) |
| --- | --- | --- |
| 定时采集（北京时间） | 每天 18:00 更新一次 | 09:20、14:20 更新市场动态，18:00 更新全部公开渠道，支持中断续采 |
| 微信公众号 | 搜狗微信检索 | 接入 231 个公开订阅，按原文链接、标题和摘录去重 |
| 评论来源 | Google Play 21 款、TapTap 8 款 | Google Play 57 款、TapTap 12 款，新增产品社区回帖 |
| 美国财报 | 从 SEC 获取季度营收 | 缺失时从公司官网公告和季报 PDF 补采 |
| 登录态采集 | 本机手动执行 | 全天分时采集，闲鱼和蝉妈妈各自每天最多新增 200 条 |

公开渠道不设每日入库上限。截至 2026 年 12 月 28 日，**1,017 篇公众号文章**通过规则核验，作为背景资料单列。旧文仍待补齐。[核验结果与提交记录](docs/VERSION_HISTORY.md#036-开发提交)

## 本地使用

1. **查看看板**　双击 `index.html`。在“信号与评论”选择“全部时间”，搜索 `有效公众号` 可查看已核验文章。
2. **手动采集**　使用 Python 3.10+ 运行 `python run_radar.py run-all`，或打开一键采集向导，选 `1` 采集、选 `6` 查看。
3. **登录态调度**　用 `python run_radar.py login-plan` 查看[额度分配](config/login_limits.json)。本机登录后运行 `python run_radar.py run-login-schedule`，按 Ctrl+C 停止。

如需采集季报 PDF，在项目根目录运行以下命令。

```sh
python -m pip install --target .market-radar/issuer-pdf --only-binary=:all: -r requirements-issuer.txt
```

## 数据下载与协作

数据库下载包来自 [v0.3.3 发布快照](https://github.com/donghyq/market-radar/releases/tag/v0.3.3)。下载[市场库（含评论）](https://github.com/donghyq/market-radar/releases/download/v0.3.3/market-radar-v0.3.3-market.zip)或[四库整包](https://github.com/donghyq/market-radar/releases/download/v0.3.3/market-radar-v0.3.3-databases.zip)，将 `db/` 解压到新的 v0.3.3 项目副本根目录，运行 `python run_radar.py export-local`，打开 `.market-radar/index.html`。

团队提交先推送功能分支，再向 `main` 提交 PR。[采集任务](.github/workflows/daily_radar.yml) · [规则库维护](rules/README.md) · [闲时协作指南（Spare Shift）](team-toolkit/SPARE_SHIFT.md)
