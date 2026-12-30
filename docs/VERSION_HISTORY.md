# Market Radar 版本记录与开发计划

## 开发与验收

- [v0.3.6-r1](https://github.com/donghyq/market-radar/tree/v0.3.6-r1) · [定时采集热修复 #43](https://github.com/donghyq/market-radar/pull/43) 增加多来源并行采集、App Store 评价增量翻页和中断续采。[验证结果](DEV_PLAN_0.3.6.md)
- [v0.3.6 信息抓取与更新周期修复](DEV_PLAN_0.3.6.md) · 已通过 [#42](https://github.com/donghyq/market-radar/pull/42) 合入 `main` 并[发布源码](https://github.com/donghyq/market-radar/tree/v0.3.6)。公众号旧文仍待补齐。
- [0.3.7 核心渠道与信息配比优化](DEV_PLAN_0.3.7.md) · 单虚拟账号试点，优化核心渠道稳定性、App Store 展示占比和其他数据来源。

## 0.3.6 开发提交

在 [主线基线 f1360b6](https://github.com/donghyq/market-radar/commit/f1360b6ef39aa1e0a8c51ad717ff7d7ed9aab37e) 上按职责整理为 4 条提交。运行 `git log --reverse --oneline --no-merges f1360b6..v0.3.6` 可查看提交号。

| 提交 | 内容 |
| --- | --- |
| `fix(collection)` · `99877c8` | 分时采集、中断续采、来源扩展、公众号核验、财报补采及配套测试。 |
| `chore(data)` · `6ac803a` | 归档采集结果和核对报告，刷新离线及托管版看板。 |
| `docs(release)` | 汇总开发计划、验收结果和未完成项。 |
| `docs(readme)` | 对比 0.3.5 与 0.3.6，区分本地功能和已发布下载。 |

各轮采集报告保留了整合前的提交号，用于追溯当时的样本。

### 本地核对结果（2026 年 12 月 28 日）

- [公众号旧文核验](../data/coverage/2026-12-28/wechat-recovery.json)显示，全库有 1,017 篇有效文章。原始 1,001 篇中有 417 篇含摘要或摘录，覆盖率 41.66%，距 95% 目标还差 534 篇。新订阅带来的增量单独统计。
- [财报时效](../data/coverage/2026-12-28/quarterly-freshness.json)覆盖 114 / 119 家企业，按近 90 天内有季度披露计算。[评论分布和分类回放](../data/coverage/2026-12-28/expansion-audit.json)记录当天 559 条评论，App Store 占 25.22%。原有 20 条待分类记录中，规则库解决了 19 条。
- 285 个 Python 测试、48 个前端测试，以及数据完整性、隐私、首屏体积和浏览器各模块检查通过。详细口径见[开发计划](DEV_PLAN_0.3.6.md)。

## 0.3.2–0.3.5 版本记录

Git 提交记录代码和数据归档，PR 记录评审和合入，GitHub Release 提供发布页和下载包。下表按版本列出对应的功能、提交和发布状态。

| 版本 | 功能范围 | `main` 上的记录 | 标签与发布状态 |
| --- | --- | --- | --- |
| **0.3.2** | 新增政策与企业信息，建立市场、技术、政策、企业四库，并加入采集、看板与归档流程。[开发计划](DEV_PLAN_0.3.2.md) | 基线 [25ab892](https://github.com/donghyq/market-radar/commit/25ab892876f1c4dc3e0854180de2e7dc94ee622f)，[相对 0.3.1 的提交](https://github.com/donghyq/market-radar/compare/4e829faed0a137628c7c912ce39d4856d730899b...25ab892876f1c4dc3e0854180de2e7dc94ee622f)。 | 源码标签 [v0.3.2](https://github.com/donghyq/market-radar/tree/v0.3.2)。 |
| **0.3.3** | 企业信息按产业和公司下钻，联动地图、研发与招聘。新增产品发布与评价关联、季度营收曲线。[开发计划](DEV_PLAN_0.3.3.md) | 发布快照 [ebd4dec](https://github.com/donghyq/market-radar/commit/ebd4decd90d35150c9d7bc45f68799395b488f11)，[相对 0.3.2 的提交](https://github.com/donghyq/market-radar/compare/25ab892876f1c4dc3e0854180de2e7dc94ee622f...ebd4decd90d35150c9d7bc45f68799395b488f11)。 | 已发布 [v0.3.3](https://github.com/donghyq/market-radar/releases/tag/v0.3.3)，提供市场库和四库整包。 |
| **0.3.4** | 北京时间滚动补采近 72 小时评论，按平台和评论 ID 去重后采样，记录各阶段数量。[开发计划](DEV_PLAN_0.3.4.md) | 修复 [d085583](https://github.com/donghyq/market-radar/commit/d085583bb9136b9d5946551b6dc500a9025ff09a)，[首轮采集](https://github.com/donghyq/market-radar/actions/runs/47782878115)归档 [482f91f](https://github.com/donghyq/market-radar/commit/482f91fa0d10aa82aa277b5d75762d292db6c67e)。 | 源码标签 [v0.3.4](https://github.com/donghyq/market-radar/tree/v0.3.4)。 |
| **0.3.5** | 阶段 0 的首屏加速与 PR CI 纳入工程验收。归集维护者已合入的技术雷达升级、静态目录降噪及 Spare Shift 协作套件。[开发计划](DEV_PLAN_0.3.5.md) | 阶段 0 [#9](https://github.com/donghyq/market-radar/issues/9)，功能 PR [#10](https://github.com/donghyq/market-radar/pull/10)、[#11](https://github.com/donghyq/market-radar/pull/11)、[#13](https://github.com/donghyq/market-radar/pull/13)。定时采集归档 [7ad30ce](https://github.com/donghyq/market-radar/commit/7ad30ceb8ab69bd22dd4f78c37de68bc6b3f474b)，版本文档合入 [#14](https://github.com/donghyq/market-radar/pull/14)。 | 源码标签 [v0.3.5](https://github.com/donghyq/market-radar/tree/v0.3.5)。 |

## 发布快照之间的主线更新

- **0.3.3 修订**。远端标签 [v0.3.3-r1](https://github.com/donghyq/market-radar/tree/v0.3.3-r1) 简化项目指南，[v0.3.3-r2](https://github.com/donghyq/market-radar/tree/v0.3.3-r2) 调整市场导航计数。公开评论托管已进入 `r2` 的提交历史。[公开评论托管](https://github.com/donghyq/market-radar/commit/98cf431e8fa13b4ef2920c731c177ae141414101)
- **0.3.3 后续企业补充**。新增企业名录和校招岗位的提交位于 0.3.3 正式发布之后，并随主线进入 0.3.4 快照。下载的 0.3.3 数据包对应原发布快照。[企业增量](https://github.com/donghyq/market-radar/commit/80bc26374c1beabb1896e8eda6caa4726ad1e258)
- **0.3.4 前的共享工程改进**。首屏拆分与 PR CI、技术候选漏斗及评分修复均已在 0.3.4 快照中。首屏拆分与 PR CI 归入 0.3.5 阶段 0 的工程验收。[首屏与 CI（#9）](https://github.com/donghyq/market-radar/issues/9) · [实现提交](https://github.com/donghyq/market-radar/commit/c85df60e3ed8d4666aeed2636760b3f618f1b116) · [候选漏斗](https://github.com/donghyq/market-radar/commit/5eb689bcf6e3d1338ef3ea34837cc1de2cd76753) · [评分修复](https://github.com/donghyq/market-radar/commit/dcf3b2bcebb0d8e1a2efe748646905d581250ed8)
