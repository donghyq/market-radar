# 证据规则库使用说明

## 规则库的分工

- **信号与评论证据规则**负责意图、推广、可信度和付费证据判定。配置在 [evidence_rules.json](evidence_rules.json)。
- **分类规则**负责按用途归品类、按源站产品 ID 和别名归产品。配置独立维护，市场热度和产品聚合图可共用。 [分类规则配置](classification/classification_rules.json) · [分类执行器](classification/classifier.py)
- **政策与企业规则**负责地域分表、产业、资料类型、政策导向、政治事件和案件阶段。修改 JSON 后重新采集或导出即可回算已有记录。每项命中保存规则名、版本与依据。该执行器可在其他 Python 工具中使用，调用 `default_rules().classify(table, row)`。地名基表来自 Natural Earth 5.1.2，别名和采集范围单独维护。 [领域规则](institutions/rules.json) · [领域执行器](institutions/classifier.py)

分类配置用 `categories` 维护细分用途的稳定 `id`、匹配表达式和采集上下文，用 `groups` 维护看板统计的大类。产品可配置别名、源站 ID 和有歧义别名的上下文。修改分类时更新分类库自己的 `rule_version`。证据快照和 CSV 保留细分用途、分类依据及关联信号编号。

政策核验配置维护官方目录子类到主题的映射、补充产业规则、标题中明确的适用地域和热图的主题分组。目录中的「其他」仍需标题或原文支持。中央机构发布的文件保留发文层级，明确全国适用或地方适用的证据另外记录。 [政策核验配置](institutions/policy_verification.json)

将根目录下的 `rules/` 整体复制到其他工具即可复用。规则放在 `evidence_rules.json`，执行器是 `engine.py`，只使用 Python 3.11 标准库并读写 UTF-8 JSONL。

```sh
python rules/engine.py input.jsonl --output output.jsonl
```

示例输入，每行一条记录：

```jsonl
{"id":"p1","platform":"V2EX","record_type":"signal","thread_id":"1","title":"求一个好用的记账工具","source_url":"https://example.test/t/1"}
{"platform":"V2EX","record_type":"comment","thread_id":"1","comment_id":"2","parent_url":"https://example.test/t/1","source_url":"https://example.test/t/1#r_2","author_id":"3","content":"我做了个工具，私信我免费领安装包。"}
```

## 输入和输出

- `record_type` 为 `signal` 或 `comment`。提供 `platform` 或 `channel`，并保留采集到的 `id` 或 `comment_id`、`title`、`content`、`source_url` 和源站时间字段。`source_published_at` 和 `commented_at` 接收带时区的 ISO 8601 时间。
- 在同一批次提供上下文。原帖和评论通过同平台的 `thread_id` 关联，或通过评论的 `parent_url` 匹配原帖的 `source_url`。有明确引用时提供 `reply_to_id`，有源站稳定作者 ID 时提供 `author_id`。App Store 可提供评价对应的 `app_version`。同一作者跨帖重复的判定以本批记录为范围。也可提供已经保存的 `parent_text`。
- 输出按输入顺序保留 `schema_version`、`rule_version`、记录标识、来源字段、意图、标签、证据状态与 `matches`。每条命中记录规则 ID、来源和原文片段。评论的画像依据随 `profile_tags` 输出。
- 评论可同时输出多项 `intents` 和 `topic_tags`。例如同步失败可标为「同步异常」和「同步与备份」。`matches` 中的 `label` 和 `label_kind` 将标签对应到原文与来源。本地看板支持按评论意图、主题筛选，CSV 导出包含这两列。
- 用 `counts_as_demand` 筛出可用的需求证据记录。统计独立用户时可按平台和已知作者 ID 去重。`promotional` 表示明确推广，`unverified` 表示待复核，`context` 表示背景线索，`noise` 表示噪音。原文和来源随记录保留。
- `market` 输出虚拟产品、虚拟服务或极客品类，以及商家发布、买家求助、购后反馈等角色。`facts` 保留标价、预算、实付自述和交付等原文，`matches` 保留相应的来源。目录信号可传入 `source_tier=公开目录`、`category` 和 `rating_or_price`。排序优先采用买家自述的付费依据，再结合交付物和交付时间。

## 采集与自动匹配

- `discovery`、`stack_tags` 和 `v2ex_discovery` 维护讨论、视频和软件资讯的候选范围。入选后仍要核对原站链接、发布时间与重复记录。
- 产品社区的求助、故障和建议规则使用 `source_tiers` 限定为公开产品社区。资讯引用相同用语时只作背景。采集还会检查 `community_exclude` 和 `community_promotion`，过滤公告、展示和自荐。论坛表单中的固定提问通过 `exclude_pattern` 排除。
- `discovery.frontier` 过滤 Hacker News 前沿事件标题。普通文章匹配、论坛求助匹配和前沿事件筛选分别维护，避免混用来源。
- `collection_noise` 用平台、记录类型和指定字段识别维护记录、纯链接和空泛回复。保留命中编号、原文片段和来源。已有明确需求或推广判断时优先保留原判断。仅明确设置 `override_intent` 的整句找群、版务请求可覆盖问句触发的需求标记，已识别的推广不受影响。
- `context_only_metrics` 将软件资讯和公众号拆解作为背景。即使文章引用了用户求助，也不会增加独立需求数。
- `market_anchors` 每组首项用于展示，其余为同一细分场景的别名。项目和需求各自命中同一组词或精确产品名后，检查需求证据。英文短词按边界匹配。仅有交易记录时使用 `transaction_context`。
- 分类库的 `fallback_categories` 复用已有的细分用途 ID。对同一输入字段先检查原有分类表达式，没有匹配才尝试补充表达式。只有产品名、标题、分类、查询词与正文全部无法确定用途时，才对产品名、标题、正文依次使用 `unclassified_categories`。仍未命中时保留待分类。
- 运行 `python -m unittest discover -s tests -p "test_collection_rules_036.py"` 可离线核对命中、排除、去重和恢复行为。例行匹配不需要模型服务或密钥。

## 维护

修改 JSON 中的匹配条件时保留稳定的规则 ID，并递增 `rule_version`。意图规则可用 `platforms`、`source_tiers` 和 `record_types` 限定适用范围，用 `field` 指定匹配字段。需要上下文的回复可用 `parent_pattern` 检查原帖或被引用评论，命中后同时输出上下文来源。`exclude_pattern` 可去掉模板表达或推测性表述，再匹配对应规则。 [规则配置](evidence_rules.json)

主题规则放在 `comment_topics`。意图规则可设 `counts_as_demand: false`。仅命中这类规则时，修复确认、操作建议、更新说明和普通推荐以背景线索保留，仍可按标签检索。

小众软件论坛使用 `小众软件论坛` 或 `Appinn Forum`，保留主帖和回复关系。GitHub 使用 `GitHub Issues`，标题与正文可分别匹配，匹配时跳过 Markdown 引用、代码块和模板注释。使用 `--rules` 回放候选配置。 [0.2.1 开发计划](../docs/DEV_PLAN_0.2.1.md) · [扩充实测](../docs/TEST_PLAN_0.2.1.md#公开网络扩充实测)
