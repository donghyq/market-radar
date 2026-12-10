# 离线调研快照说明

`steam_pet_benchmarks.json` 是 2026-12-09 立项调研时手工抓取的 Steam 标杆快照，字段为：

- `appid` / `name` / `price` / `dlc_cnt` / `release`：国区商店页信息；
- `total_rev` / `pos_rate`：当时的评价体量与好评率口径；
- `neg` / `pos`：精选中文评价，每条为 `[游玩小时数, 赞同数, 原文]`。

用途有两个：

1. 实时接口拿不到中文原话时，作为玩家原话的兜底来源，快照中会标记 `source=offline_reference`；
2. 与实时抓取的价格、评价体量做交叉校验。

价格、DLC 数量、发售日、评价总量与好评率一律以 `scripts/project_deep_dive.py` 的实时抓取结果为准，快照里的旧数值不参与展示。
