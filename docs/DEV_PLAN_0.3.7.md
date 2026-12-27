# Market Radar 0.3.7 核心渠道与信息配比优化计划

**待开发** · 任务 `P0-20261209-003` · 延续 [0.3.6 的平台统计口径](DEV_PLAN_0.3.6.md)。

## 任务记录

- 2026-12-09 16:00 确认任务，原定净工时 1.5 小时，原截止时间为 2026-12-13 20:00。
- 2026-12-22 更新登录态方案，采用单虚拟账号低成本探索和摸底，任务截止日期调整至 **2026-12-30**。

## 开发重点

1. **稳定核心登录态渠道。** 用一个获准使用的虚拟测试账号先摸清一个核心渠道。优先验证蝉妈妈定时报表，记录可取字段、每日有效新增、会话有效期、成本和人工介入次数。小红书、微信公众号、闲鱼按可用性排后续顺序。遇到登录失效或验证要求时暂停，账号和会话留在本地。
2. **优化 App Store 与核心渠道的展示配比。** 按真实需求、交易证据和时效提高核心渠道排序，合并同一产品的重复信息，评论按需展开。对照调整前后的默认前 20 条，核查 App Store 占比下降、核心渠道覆盖提高、重复条目减少，原始记录仍可检索。
3. **优化其他数据渠道。** 根据 0.3.6 的缺口，挑选一到两个有价值的来源试采，比较去重后新增、稳定性与维护成本，再决定是否持续接入。

首轮交付一张渠道摸底表和一组调整前后的看板样本。单账号试点先给出可行性结论，持续运行效果另行跟踪。

<details>
<summary>原草案保留的试验参数和参考入口</summary>

- 登录态优先官方报表或授权入口。原方案建议最多使用已核实额度的 80%，重跑共用预算，遇限流按站点要求冷却。后续具备条件时连续观察 7 天。
- 可对照试验 App Store 广搜每日最多 20 个应用、默认前 20 条中 App Store 与 Steam 合计最多 6 条。实际阈值结合上一版的有效增量调整。
- 其他候选包括京东、经许可的淘宝和天猫，以及财政部和广东省政府的公开政策目录。
- [定时报表说明](https://www.chanmama.com/yunyingquan/article/1751.html) · [导出额度说明](https://www.chanmama.com/yunyingquan/article/2832.html) · [闲鱼访问规则](https://terms.alicdn.com/legal-agreement/terms/suit_bu1_taobao/suit_bu1_taobao202103061039_91765.html) · [淘宝访问规则](https://terms.alicdn.com/legal-agreement/terms/suit_bu1_taobao/suit_bu1_taobao201811121436_80276.html) · [天猫访问规则](https://terms.alicdn.com/legal-agreement/terms/suit_bu1_tmall/suit_bu1_tmall201801121425_43176.html)
- [财政部](https://www.mof.gov.cn/zhengwuxinxi/zhengcefabu/) · [广东省政府](https://www.gd.gov.cn/zwgk/wjk/qbwj/index.html)

</details>
