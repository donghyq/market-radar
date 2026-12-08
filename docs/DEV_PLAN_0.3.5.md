# Market Radar 0.3.5 技术雷达与团队协作开发计划

## 目标

以 [0.3.4 快照](https://github.com/donghyq/market-radar/commit/482f91fa0d10aa82aa277b5d75762d292db6c67e) 为基线，将维护者随后合入的技术雷达、市场噪声过滤和团队闲时协作变更纳入 0.3.5。各功能沿用其原有 PR 作为评审记录。发布状态见 [版本记录](VERSION_HISTORY.md)。

## 功能与完成状态

- **技术雷达定向采集与候选降噪** · 已合入。定向收集近 90 天新建的 GitHub 仓库和近 30 天的 Show HN，按能力零件、封装变现、内部提效展示。候选筛选收紧，技术雷达使用 DeepSeek 四问分析与结果缓存。App Store 等静态上架目录仍可追溯，人群与时效统计按真实需求和交易信号计算。[PR #10](https://github.com/donghyq/market-radar/pull/10)
- **Spare Shift 团队协作** · 已合入。用 `agent-ready` Issue 说明任务和验收条件，在本机独立 worktree 认领、执行与交棒。跑通验收命令后可提 PR，由团队审核合并。[PR #11](https://github.com/donghyq/market-radar/pull/11) · [使用指南](../team-toolkit/SPARE_SHIFT.md)
- **验收命令兼容** · 已合入。Issue 模板的验收命令代码块前可保留引用提示行，并以单元测试覆盖。[PR #13](https://github.com/donghyq/market-radar/pull/13)
- **任务池 `status` 子命令** · 后续待办。待认领、执行中和待审核任务的分组查看单独跟踪。[Issue #12](https://github.com/donghyq/market-radar/issues/12)

## 开发边界

市场评论继续按 0.3.4 的北京时间 72 小时窗口和确定性规则采样，数据增量入库、评论关联原帖与公开归档流程沿用现有实现。DeepSeek 分析用于技术雷达。团队协作通过各成员本机环境和 PR 交付，账号凭证留在各自环境。

## 验收

- 核对技术雷达的频道、来源时效、四问分析与缓存。用静态目录和真实需求样本核对市场统计口径。[技术雷达合入 CI](https://github.com/donghyq/market-radar/actions/runs/47798480068)
- 核对 Spare Shift 的独立 worktree、交棒与验收命令提取。维护者三项功能均已合入，最后一项在 `main` 的 CI 通过。[工具套件合入 CI](https://github.com/donghyq/market-radar/actions/runs/47818546583) · [兼容修复合入 CI](https://github.com/donghyq/market-radar/actions/runs/47819232666)
- 核对合入后的日常采集和增量归档。已有一次成功的定时运行。[采集任务](https://github.com/donghyq/market-radar/actions/runs/47944389858)
