# Market Radar — 中国互联网商机挖掘与立项投研终端

在线终端（GitHub Pages）：`https://donghyq.github.io/market-radar/`  
本地入口：克隆仓库后直接打开根目录 `index.html`（单文件自包含，内置全量证据快照，无需外部网络请求或登录）。
Roadmap 追踪（GitHub Issue #2）：`https://github.com/donghyq/market-radar/issues/2`

---

## 团队成员快速上手（3 步抓数据并合入总库，支持 macOS / Windows）

1. **拉取仓库并获得权限**：管理员在 GitHub 仓库 `Settings -> Collaborators` 中添加成员账号后，成员克隆仓库并确保已登录 `gh auth login`。
2. **零命令菜单式采集**：
   - **macOS**：直接双击根目录 `Mac一键采集向导.command`（或终端执行 `python3 run_radar.py`）
   - **Windows**：使用 Python 3.10 或更新版本，双击根目录 `Windows一键采集向导.bat`。
   - 选 `[1]` 采集 App Store、Google Play、TapTap 等公开渠道，再选 `[6]` 生成并打开本地工作台。在「信号与评论」里分开查看两类记录，打开「信号」中的「评论（N）」可查看完整快照。
   - 选 `[7]` 免登录补采库内 V2EX 主题与 GitHub Issues 的公开评论，随后打开本地工作台。
   - 选 `[8]` 做闲鱼消费服务单轮采样，在同一浏览器窗口扫码登录，回到终端输入 `y` 开始。选 `[2]` 可保存闲鱼或蝉妈妈登录态，选 `[3]` 可使用保存的登录态采集商品或榜单。
   - 选 `[9]` 免登录补采已收录消费产品的公开评价。单品单轮最多 200 条，覆盖公开样本中的各评分和日期。评价少或暂时读不到的产品仍保留在信号库。
3. **无损合并上传**：在菜单选 `[5]`（或执行 `python3 scripts/sync_github.py`），脚本会自动拉取远端队友刚抓的数据按唯一指纹去重合并，重新编译看板并同步上线，不会互相覆盖。

---

## 一、系统架构与工程设计

本工具专为团队设计，用于从中国互联网公开及半公开交易渠道持续采集真实用户痛点，经去噪与立项评估后，生成具备商业核算（成本、利润、周期、人数、合规）的立项决策矩阵。

### 1.1 整体架构图

```
+-----------------------------------------------------------------------------------+
|                               1. 多源信号采集层                                   |
|  - 免登录 API 采集 (scripts/radar_cli.py & scripts/discovery_scanner.py)          |
|    * Apple 中国区 App Store (iTunes Search + CustomerReviews 各星级公开评价)      |
|    * Bilibili (Web Search + Reply API，计算 Favorites/Play 收藏率与高赞痛点评论)  |
|    * 微信公众号 (搜狗微信检索解析，提取一线变现复盘与行业实测数据)                |
|    * V2EX 开发者与需求节点 (Topics API，捕获独立开发与工具求购信号)               |
|  - 登录态复用 XHR 自动抓包 (scripts/auto_browser_collector.py)                    |
|    * 基于 Playwright 持久化 Chrome Profile + page.on('response') 内存拦截 JSON    |
|    * 覆盖：蝉妈妈投流榜 / 闲鱼高想要虚拟商品 / 小红书高赞求链接帖                 |
|  - 离线 CSV 投递箱 (inbox/*.csv)                                                  |
+-----------------------------------------------------------------------------------+
                                         |
                                         v
+-----------------------------------------------------------------------------------+
|                        2. 数据处理、清洗与无冲突持久化层                          |
|  - 格式归一化：统一映射为 15 个标准字段 (channel, category, title, content...)    |
|  - 唯一指纹去重：基于 MD5(channel|title|author) 生成 10 位 uid，增量 UPSERT       |
|  - 硬规则去噪：正则拦截纯导流软文（如“加微/进群/免费领”）与低信息量短评 (<15字)   |
|  - 多人零冲突存储 (scripts/collab_utils.py)：                                     |
|    * Git 仅追踪纯文本按行追加的 data/signals/signals_master.jsonl                 |
|    * 每个立项方向独立存储为 data/ideas/<CODE>.json，多人并行修改物理零冲突        |
|    * 市场归档可重建本地 SQLite（db/market.db）                                    |
|    * 每次运行自动生成按日快照 data/archives/YYYY-MM-DD.json，历史数据永久保留     |
+-----------------------------------------------------------------------------------+
                                         |
                                         v
+-----------------------------------------------------------------------------------+
|                       3. 立项评估与主从式投研终端渲染层                           |
|  - 评分权重：付费证据(40) + 获客路径(25) + 交付周期(15) + 竞争缝隙(10) + 测款(10) |
|  - 复利与成长核算：评估项目是否具备滚雪球壁垒（组件库/行业规则库）与团队技能沉淀  |
|  - 市场部六维账本：成本预估 / 利润与来源 / 工期 / 人数 / 三阶段路径 / 合规风险    |
|  - 静态单文件构建 (scripts/export_dashboard.py)：                                 |
|    * 将 JSON 数据、脚本和样式内联到 scripts/dashboard/template.html              |
|    * 输出根目录 index.html 与 docs/index.html (供 GitHub Pages 自动发布)          |
+-----------------------------------------------------------------------------------+
```

---

## 二、目录结构与模块职责

```text
market-radar/
├── index.html                        # 编译后的单文件投研终端（本地双击即开）
├── docs/
│   └── index.html                    # GitHub Pages 线上发布副本
├── data/
│   ├── signals/
│   │   └── signals_master.jsonl      # 全量信号唯一可信源（按行 JSONL，支持 Git 自动合并）
│   ├── ideas/
│   │   ├── AUTO-DISC-01.json         # 系统广谱扫描发现的独立立项档案
│   │   ├── AUTO-DISC-02.json
│   │   ├── AUTO-DISC-03.json
│   │   └── TEAM-FE4500.json          # 团队成员通过人脉录入的立项档案
│   └── archives/
│       └── 2026-11-18.json           # 每日例行运行生成的历史统计快照
├── inbox/
│   └── chanmama_xianyu_xhs_signals.csv # 外部平台 CSV 导表投递目录
├── exports/
│   └── signals_full.csv              # 带 UTF-8 BOM 的全量信号导出表（可直接拖入 Excel/飞书）
├── rules/                            # 可整体迁移的证据规则、执行器与使用说明
├── scripts/
│   ├── radar_cli.py                  # 主命令行入口（采集、清洗、人脉提报、评估、导出）
│   ├── discovery_scanner.py          # 消费级虚拟产品与服务的公开渠道采集
│   ├── auto_browser_collector.py     # Playwright 真机登录态复用 + XHR JSON 自动抓包器
│   ├── collab_utils.py               # JSONL <-> SQLite 双向同步、历史归档与评分计算工具
│   ├── export_dashboard.py           # 终端页面编译器（将 JSON 与 JS 内联打包为单文件 HTML）
│   ├── collectors/                   # V2EX、GitHub Issues、小众软件论坛采集模块
│   ├── evidence/                     # 评论入库、画像和本地证据缓存
│   └── dashboard/                    # 看板模板、交互、样式和展示配置
└── .github/workflows/
    └── daily_radar.yml               # GitHub Actions 每日 08:30 自动增量采集与发布工作流
```

---

## 三、数据处理流水线说明（从采集到立项）

1. **历史基线恢复（`sync_db_from_jsonl`）**  
   每次执行市场采集命令时，先读取 `data/signals/signals_master.jsonl` 重建或合并至本地 `db/market.db`，确保多人协作时老数据不丢失。
2. **多源增量抓取（`collect` / `discovery_scanner.py` / `auto_browser_collector.py`）**  
   默认采集 App Store 各星级评价、Google Play 美国区与 TapTap 的网页可见评价、Steam 与 Notion 的公开评价、京东公开服务目录及社区求助。搜词和来源在 `config/consumer_queries.json`。授权评论可用 `inbox/*.csv` 导入，评论行填写 `record_type=comment`、`channel`、`comment_id`、`parent_url` 和 `content`。
3. **硬规则去噪与痛点打标（`clean_and_tag_signals`）**  
   - 长度 `< 15` 字符或命中营销导流正则（`免费领|扣111|加微|私信领|进群交流` 且无实质差评/销量指标）的记录标记 `is_noise = 1`，在终端中默认折叠并标注。
   - 根据正文与量化指标自动匹配标签：`付费意愿已验证`、`现有方案体验差/求平替`、`国内环境/使用门槛卡点`、`Token/算力成本高`、`B端交付与续费痛点`。
4. **JSONL 回写与按日快照（`dump_db_to_jsonl`）**  
   清洗完成后将全量记录写回 `data/signals/signals_master.jsonl`，保留每条信号的首次发现日期 `first_seen` 与最新活跃日期 `last_seen`，同时输出 `data/archives/YYYY-MM-DD.json`。
5. **立项合并与单文件终端编译（`export_dashboard.py`）**  
   自动汇总 `scripts/dashboard/dashboard_config.json` 与 `data/ideas/*.json` 下的所有立项方案，按总分降序排列，内联全部证据快照生成 `index.html` 与 `docs/index.html`。

---

## 四、快速使用指南（日常操作命令）

本工具仅依赖 Python 3 标准库（仅在使用 `auto_browser_collector.py` 浏览器抓包时需本机已安装的 `playwright`），无需配置复杂虚拟环境。

### 4.1 一键日常增量更新（拉取常规渠道 + 清洗 + 重新编译看板）
Windows 的 `Windows一键采集向导.bat` 和 macOS 的 `Mac一键采集向导.command` 均可接收 `run-all`、`collect-consumer-reviews`、`export-local` 或 `xianyu-once`。省略参数打开交互菜单，`xianyu-once` 使用同一窗口登录并确认采样。

```bash
python3 run_radar.py run-all
```

### 4.2 采集虚拟产品和服务并导出本地信号与评论
```bash
python3 scripts/discovery_scanner.py
python3 scripts/radar_cli.py export --with-comments
```

打开 `.market-radar/index.html`，「信号与评论」默认查看近 7 天、全部品类、全部买单人群和全部渠道，按付费依据优先排序。选择「C 端虚拟产品与服务」时，信号和评论分别限制极客占比。

「产品聚合图」沿用用途分类，可切换用户反馈、用户画像和竞品线索。点击产品形态查看关联证据或同类产品，按编号定位记录。用户画像可以切换字段并查看覆盖率。

顶部导航依次为「市场信息」「企业信息」「政策信息」「团队信息」「技术雷达」。打开看板默认进入「机会工作台」。市场信息子页依次为机会工作台、市场热度、产品聚合图、人群与时效、信号与评论。

### 0.3.2 国内与国外政策及企业信息

根目录 `db/` 下的 `market.db`、`policy.db`、`enterprise.db`、`technology.db` 分别保存市场、政策、企业和技术资料。首次使用新版入口时会自动迁移旧版根目录的同类文件，含原 `radar.db`。迁移时请先结束旧版采集进程。若新旧位置均有库，入口会报告冲突并保留两个文件。升级后备份整个 `db/` 目录即可保存四个本地库。

- `python run_radar.py collect-institutions` 更新政策、企业公开信息与产品市场反响。`run-all` 并行采集四个领域，随后补采产品反响并统一导出。公开政策、企业和技术归档位于 `data/policy.json`、`data/enterprise.json`、`data/tech_radar.json`。
- 经济政策页支持在同一坐标轴上查看 1978 年以来各大主题的占比曲线，并提供热图和近 30 天记录及原文链接。政治事件页顶部按日期倒序展示最新 10 条，事件类型的曲线和热图默认按周显示。点击图表或列表后可在高亮区域内滚动。两页的地域图默认展开，国内显示中国地图，国外显示世界地图，目前以美国资料为主。
- 「消费、流通与市场」中的「小微企业扶持」覆盖补贴和综合扶持措施。经济政策页可按专题筛选，或按专题名和城市搜索。地方补贴收录各地政府公开文件及办理指南。补充并核对 [地方补贴来源表](config/local_subsidy_policies.csv) 后，运行 `python scripts/collect_institutions.py policy --local-subsidies` 导入，再运行日常导出更新看板。
- 政策、政治事件和各类企业资料分别写入同库内的 `*_domestic`、`*_international`、`*_unresolved` 实表，原表名提供联合只读视图。岗位以工作地划分，涉及境外的跨境记录归国外表。公开 JSON 按同样分区发布。
- GitHub Actions 每天北京时间 18:00 采集近期来源并刷新公开看板。使用 `python run_radar.py backfill-institutions`（向导选项 12）按需回补历史。国内经济政策使用国务院办公厅年度目录的成文日期和文号，国外使用美联储决策档案。企业历史包括企业行史、年报和股东信。原文只披露年份时保留年度精度。
- 企业页包含「发展方向」「产品与市场反响」「财务与营收」。发展方向的雷达图分别用研发披露条数和岗位数作为刻度。企业地图和招聘地图分别使用公开办公地和岗位工作地。
- `python run_radar.py import-employment` 从仓库根目录的三份 25 届秋招表和 AI 就业调查报告重建企业库中的本地历史岗位及抽样统计。
- Windows BAT 和 macOS 向导支持相同参数，交互菜单的 `10`、`11` 分别对应公开信息采集和就业调研导入。详见 [0.3.2 开发计划](docs/DEV_PLAN_0.3.2.md)。

### 0.3.3 企业发展方向

- 「企业信息 → 发展方向」分为国内企业、国内高校院所、国外企业。按钮按已建档主体计数。高校院所可按机构类型、名称和学科检索。点击主题树图可查看相关机构的地图分布，点击省市可筛选名单。[高校院所档案](data/research_institutions.json)保存学科与所在地的公开依据。
- 「企业信息 → 发展方向」按行业大类、细分行业、公司逐级查看。大类树图使用官方行业产出，下钻层使用所选财年及同币种的样本企业营收。面积按金额做幂次缩放，金额和占比按原值展示。地图随行业或公司选择更新，可查看办公地、业务地点和岗位工作地的依据。
- [行业规则](rules/enterprise/industries.json)维护分类与统计来源。[企业档案](data/enterprise_profiles.json)维护公司别名、地点、员工披露和公开招聘来源。日常企业采集沿用 `python scripts/collect_institutions.py enterprise`。研发与年度财务资料随企业库归档。见 [0.3.3 开发计划](docs/DEV_PLAN_0.3.3.md)。
- 自动驾驶覆盖车载感知、车载算力、辅助驾驶、Robotaxi 和无人货运。具身智能覆盖机器人本体、关键部件、数据与仿真、应用部署。金融业细分银行、券商、保险、资管、量化投资与做市、交易清算和金融科技。企业树图在缺少可比较营收的层级按收录企业数绘制，并标明口径。
- 企业采集按档案里的 SEC CIK 与营收标签更新美国公司的年报和单季营收，按已验证的证券代码从巨潮资讯补充国内公司的季度营收。来源按累计披露时，使用相邻期间差额，并在季度明细列出计算依据。招聘优先读取企业公开职位清单，工作模式字段缺少地域时读取同一清单的办公地字段。
- 已接入 Greenhouse、Ashby、Lever 和深度求索官网的公开招聘清单，以及深度求索、MiniMax 的官方模型公告。岗位按官网职位编号归档，保留地点和可核实的日期。华为与 MiniMax 的官网采样和校招简章在企业库保留为有来源的快照。年报和半年报研发项目保留原报告页码。
- 「企业信息 → 财务与营收」通过矩形树图在产业大类、细分行业和公司间下钻。季度曲线按实际期末和原币汇总，并提供固定披露样本选项。点击数据点可查看贡献公司及资料来源，市值和年报在下方查看。
- 「企业信息 → 产品与市场反响」按公司与产品形态列出发布公告和市场证据。`python run_radar.py collect-product-feedback` 从已核对的应用商店 ID 采集产品版本和评价。应用放入市场信号库，评价放入市场评论库。评论全文和标签在 `.market-radar/index.html`，双击 Windows 或 Mac 向导选择 `13` 可单独补采并打开。
- 政策采集、企业资料和产品匹配规则分别维护。工信部公文及美国 FCC 最终规则以官方页面为来源，企业行业优先按已验证的公司档案匹配。[政策采集规则](rules/institutions/collection.json) · [企业资料规则](rules/enterprise/institution_records.json) · [产品匹配规则](rules/enterprise/products.json)
- 小米、美团、京东招聘按固定业务关键词采集各组首页，每组最多 10 项，按官网工作地点和职位编号入库。同一岗位在不同关键词下命中时合并。列表采样保留源站日期，岗位出现在采样之外时不据此判断下架。
- 发展方向展示 2026 年招聘样本。[就业调研来源](data/employment_2026.json)记录逐家核查的公告、公开职位和采集日期。招聘区下方可展开查看当年覆盖，2025 年调研保留在本地企业库。

### 4.3 蝉妈妈 / 闲鱼 / 小红书全自动 XHR 抓包（免手动导 CSV）
```bash
# 仅首次运行：弹出 Chrome 扫码登录一次，登录态永久保存在本地 .browser_profile/
python3 scripts/auto_browser_collector.py --login

# 日常运行：自动打开对应平台并从内存截获后台 JSON 响应包直接入库
python3 scripts/auto_browser_collector.py --collect \
  --targets chanmama,xianyu,xhs \
  --keywords "知识动画代做,标书检查,报价单生成,提词器"
```

### 4.4 团队成员录入自己人脉发现的新方向（自动评分并生成独立 JSON）
除了直接在网页端 `录入新方向` 填表外，也可在终端执行：
```bash
python3 scripts/radar_cli.py submit-idea \
  --title "新项目方向名称" \
  --proposer "提报人姓名" \
  --what "输入什么 -> 系统怎么处理 -> 产出什么" \
  --buyer "目标客户与收费标准" \
  --evidence "人脉验证或已付费证据" \
  --channel "首批客户获客路径" \
  --mvp-days 5
```

### 4.5 同步最新数据与看板至 GitHub 仓库及线上 Pages

先用当前主分支的渲染代码导出页面，再使用有写入权限的 GitHub 账号同步。同步脚本只提交数据和生成后的页面；如本地渲染代码落后、页面未重新生成或远端已有新提交，同步会停止。代码改动通过 Git 提交发布。

```bash
python3 scripts/sync_github.py --check
python3 scripts/sync_github.py
```

### 4.6 本地导入评论和核对用户标签

将获准使用的评论表保存为 `inbox/comments_*.csv`（Git 忽略）。评论行包含 `record_type=comment`、`channel`、平台内唯一的 `comment_id`、`parent_url` 和 `content`。可附 `commented_at`（ISO 日期或带时区时间）、`source_url`、`author_profile_url`。已有的用户资料可填 `age`、`ip_location`（平台展示的属地）、`occupation`、`interests` 以及共同的 `profile_source`，也可为单个字段填对应的 `<字段>_source`。

运行现有 App Store 或 B 站采集流程时，应用和视频进信号库，抓到的评价和留言进本地评论库。系统用平台评论 ID 去重，以应用页或视频链接关联对应信号。App Store 评论时间采用平台返回的评价更新时间。

```bash
python scripts/radar_cli.py import-csv
python scripts/radar_cli.py export --with-comments
```

在 `.market-radar/index.html` 的信号库查看评论、标签和覆盖率，在 `.market-radar/exports/signals_full.csv` 核对标签来源。评论和这些导出都保存在 Git 忽略的本地目录，正常发布页仍走原有入口。

---

## 五、团队接力开发指南（如何扩展系统）

### 5.1 如何新增一个自动化信息采集渠道？
1. 打开 `scripts/radar_cli.py` 或 `scripts/discovery_scanner.py`。
2. 编写采集函数 `collect_your_source(conn)`，请求公开 JSON/RSS/HTML 后调用统一入库函数：
   ```python
   insert_signal(
       conn=conn,
       channel="渠道名称(如:七麦数据低分高收榜)",
       source_tier="实时API抓取",
       category="所属赛道分类",
       query_term="检索词",
       title="信号标题",
       content="完整痛点描述或用户评论原文",
       author_or_app="应用名或作者",
       metric_primary="主量化指标(如:月估收入/评论数)",
       metric_secondary="副指标(如:评分3.2)",
       rating_or_price="价格或内购属性",
       source_url="原始链接"
   )
   ```
3. 运行 `python3 scripts/radar_cli.py clean && python3 scripts/export_dashboard.py` 即可在终端中看到新增信号。

### 5.2 如何修改或新增立项深度评估档案？
- **新增独立项目**：直接在 `data/ideas/` 目录下新建一个 `.json` 文件（参考 `data/ideas/AUTO-DISC-01.json` 结构，包含 `workflow_steps`、`compounding` 复利成长评估、`biz_eval` 成本与收益核算表与 `evidence_ids` 关联证据编号数组），然后运行 `python3 scripts/export_dashboard.py`。
- **调整前端界面**：修改 `scripts/dashboard/` 中的模板、样式或脚本，运行 `python3 scripts/export_dashboard.py` 重新编译单文件 `index.html`。
