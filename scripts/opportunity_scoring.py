#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
商机筛选漏斗与规则算分引擎 (AI 抽客观标签与白话情报 + 固定规则硬算分 + 真实需求端交叉印证)

职责切分：
1. 情报抽取层：
   - 配置了环境变量 DEEPSEEK_API_KEY 时，拉取 README 前 2400 字并调用模型（temperature=0 + 严格 JSON）生成中文人话标题、白话说明、走红原因与处置建议；
   - 未配置 Key 时，使用领域特征提取器产出真实中文描述，绝不输出“近期在 GitHub 社区获得高星关注，反映一线开发者兴趣”等套话！
2. 真实需求×技术交叉印证（match_market_signals）：
   - 严禁拿纯应用目录（AppStore应用 / Notion模板 / Steam商品列表 / GitHub自身）充当“需求印证”；
   - 只在真实交易与痛点渠道（闲鱼真实交易 / AppStore差评 / 小红书笔记 / B站视频与评论 / 微信公众号 / 蝉妈妈 / V2EX）中匹配精准实体词或明确痛点词；
   - 过滤掉 `video / image / photo / model / free / studio / agent` 等泛词汇，杜绝“Uncensored AI 视频生成器胡乱命中 PhotoGrid 拼图软件”这类假碰撞！
3. Python 规则算分层（100% 可复现、可调参）：
   - 需求与热度分（30分）：Stars + Fork率 + 真实需求端信号印证数（硬封顶：无需求端印证总分最高 65 分）；
   - 人群与变现分（30分）：C端大众=28 / 中小B行业=26 / 纯开发者=10；
   - 交付成本分（20分）：Web/SaaS=18 / 桌面GUI=16 / CLI脚本=14 / 底层内核或开发库=6；
   - 主线战略加分（20分）：命中「AI 灵魂宠物 / Microduck / 端侧语音 / 桌宠」直接可复用=20，间接相关=10，无关=0；
   - 风险门控：命中盗版/模拟器/系统破解/无审查色情生成等高风险项，标红隔离出主榜，留在原料池可查。
"""

import base64
import json
import os
import pathlib
import re
import ssl
import urllib.request
from typing import Any, Dict, List, Optional

SSL_CTX = ssl._create_unverified_context()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

# 只允许真实需求/交易/痛点渠道参与“需求×技术交叉印证”，绝不把纯软件目录当需求！
REAL_DEMAND_CHANNELS = (
    "闲鱼", "小红书", "差评", "B站", "微信", "蝉妈妈", "V2EX", "京东服务",
)

HIGH_RISK_KEYWORDS = (
    "grand theft auto", "gta vi", "gta 6", "switch games", "xbox series", "recompilation",
    "mobilegestalt", "jailbreak", "crack", "pirat", "凭据提取", "宽带密码",
    "uncensored", "nsfw", "undress",
)
MID_RISK_KEYWORDS = ("scrape", "crawler", "bypass", "anti-detect", "逆向", "爬虫")
CONSUMER_OR_SMB_KEYWORDS = (
    "video editor", "video production", "remotion", "manim", "subtitle", "animation",
    "pdf", "invoice", "resume", "study", "desktop pet", "idle game", "godot",
    "remote desktop", "teamviewer", "电商", "带货", "报价", "标书", "宠物", "桌宠", "律师",
)
DEV_ONLY_KEYWORDS = (
    "compiler", "kernel", "driver", "shader", "dxil", "arm64", "rust", "profiler",
    "portwatch", "kubernetes", "docker", "terminal", "cli", "sdk", "framework", "linter",
    "debugger", "emulator", "compatibility layer", "git worktree", "ansible",
    "it automation", "devops", "fleet of bots", "coding agent", "claude code",
    "mcp server", "agent skills", "remote-jobs", "browser automation for agents",
)

# 泛词黑名单：严禁靠这些烂大街的词制造虚假跨渠道碰撞
GENERIC_STOP_WORDS = {
    "the", "and", "for", "with", "your", "that", "this", "from", "open", "source",
    "tool", "tools", "app", "apps", "code", "run", "runs", "free", "based", "local",
    "using", "agent", "agents", "model", "models", "data", "video", "image", "photo",
    "editor", "studio", "generator", "generation", "platform", "system", "simple",
    "make", "makes", "build", "world", "first", "alternative", "desktop", "work",
    "works", "full", "auto", "smart", "helper", "assistant", "project", "projects",
    "开源", "工具", "软件", "平台", "系统", "模型", "视频", "图片", "免费", "自动",
    "项目", "功能", "支持", "应用", "本地", "助手", "生成", "处理", "制作", "开发",
}

# 已知热门开源项目的精准中文领域摘要模板（在无 API Key 时也能输出地道人话，拒绝半截英文）
CURATED_ZH_PROFILES: List[tuple] = [
    ("microduck", "开源双足机器鸭硬件与强化学习控制", "把原本数万元的双足强化学习机器人拉低到千元级开源可复刻方案，支持走路、摔倒自起等步态训练。", "可与团队「AI 灵魂宠物」主线直接复用，重点切入国内复刻玩家卡住的真机校准固件与中文语音中控。"),
    ("hyperframes", "AI 代码驱动视频剪辑工具", "用编程式时间轴编辑实拍素材或让 AI 直接生成和重制视频片段，替代传统时间线手动拖拽剪辑。", "若面向国内非技术博主，需评估能否封装成免配环境的中文模板工具；先对照 B 站 Remotion 教程评论区痛点。"),
    ("openmontage", "Agent 驱动的多管线视频生产系统", "把 12 条视频生产管线封装给 AI Agent 自动调度剪辑与合成，主打端到端自动出片。", "可拆解其分镜与多管线调度思路，直接反哺团队的知识动画或律所图解视频生产线。"),
    ("orca", "多编码 Agent 桌面调度台", "把多个 AI 编程助手（Codex、Claude Code 等）统一放进桌面端并行派活与管理。", "纯开发者提效软件，国内对外收费受众偏窄，适合作为团队内部日常多 Agent 研发参考。"),
    ("rustdesk", "开源自建远程桌面软件", "开源的 TeamViewer / 向日葵免费替代方案，支持自建中继服务器实现低延迟远程控屏。", "成熟老牌基建项目，直接做通用远程软件已无机会；仅作团队内部远程调机或硬件演示工具。"),
    ("playwright-mcp", "微软官方浏览器自动化 MCP 服务", "把 Playwright 浏览器操作封装为标准 MCP 接口，让 AI Agent 可直接读网页、点按钮与填表单。", "团队研发基建组件：可直接接入内部采集与自动化测试流水线，不适合单独对外卖钱。"),
    ("ansible", "IT 运维批量自动化部署工具", "老牌开源服务器批量配置与运维编排工具，用 YAML 剧本同时管理成百上千台机器。", "纯企业运维底层工具，与团队当前消费/桌宠主线无关，不纳入商机候选。"),
    ("remote-jobs", "海外远程技术公司目录列表", "人工维护的全球支持远程办公的科技公司名录与招聘页面合集。", "纯静态信息合集仓库，无产品壁垒，仅作海外远程就业参考。"),
    ("open-generative-ai", "多模型无审查 AI 生图生视频聚合前端", "聚合了 Flux 等多种开源生图与视频生成模型的无内容审核 Web 工作台。", "含“无审查（Uncensored）”高合规风险，国内严禁公网部署此类产品，直接隔离出主榜。"),
    ("agent-autoloop", "命令行 Agent 后台自循环执行器", "让终端里的编码 Agent 在后台持续自动接任务、跑测试并推进，只在遇到关键决策时弹窗提醒人拍板。", "极佳的团队内部提效参考，可直接吸收其“后台值守+人工卡点拍板”思路优化 Codex 工作流。"),
    ("linger", "纯本地运行的个人电脑 AI Agent", "主打完全在用户自己电脑本地运行、不依赖大厂云端托管的个人助理 Agent 框架。", "适合作为团队桌面 AI 陪伴宠物在“端侧隐私记忆与本地常驻架构”上的重要技术参考。"),
    ("rust-anything", "用 AI 把旧代码逐步重写为 Rust 的迁移工具", "一边对照原程序行为做回归校验，一边让 AI 把 Python/Node 代码逐模块迁移成 Rust。", "纯程序员底层重构工具，对外变现面窄，归入研发向内提效参考。"),
    ("fast-anything", "自动定位并重写慢函数的性能加速工具", "先做性能剖析找出 Python/Node 里最慢的 5% 热点代码，再交给 AI 自动重写提速并验证结果一致。", "纯开发者性能优化工具，归入研发向内提效参考。"),
    ("agent_skills", "Jane Street 开源的 Agent 技能规范集", "量化名企开源的一组用于约束和增强 AI 编程 Agent 工程能力的 Skill 模板。", "直接学习其高质量 Skill 编写范式，反哺团队 `team-toolkit` 规范。"),
    ("dsh-go", "手机端运行的 DeepSeek Harness 与远控助手", "把 DeepSeek Harness 装进手机本地运行，并支持直接遥控桌面电脑执行开发与自动化任务。", "与团队 Codex + DeepSeek Harness 工具栈高度契合，建议优先作为内部研发提效工具试用。"),
    ("filmcraft", "开源非线性视频剪辑软件", "从零构建的开源专业非线性视频剪辑工具，社区 Fork 率近 40%，二开与插件定制非常活跃。", "高 Fork 率说明剪辑二开需求极强，可关注其中文模板/AI 粗剪插件生态或反套娃买断剪辑工具切口。"),
    ("rea-video", "爆款视频逐镜头拆解分析工具", "把任意实拍或 AI 视频按镜头拆解脚本、节奏与分镜结构，方便创作者复刻爆款。", "非常契合国内短视频/带货博主痛点，建议查闲鱼/小红书“拉片拆解”需求验证中文一键客户端付费意愿。"),
    ("openfilm", "开源 AI 视频制作 Agent", "把任意编码 Agent 变成自动化视频生产管线，直接从创意生成完整视频片段。", "可作为团队演示短片和知识动画自动生成管线的底层参考或封装候选。"),
    ("claude-animated-shorts", "2D 角色动画短视频生成技能", "面向短视频爆款的 2D 角色动画故事自动生成工作流，直接产出成片。", "直接呼应国内知识动画与故事短视频需求，但需验证国内免 Claude 替换 DeepSeek 后的成片质量与定价。"),
    ("opengame", "AI 游戏开发全流程 Agent", "面向独立游戏开发者的 AI 助手，打通 Unity 等引擎资产与代码生成流程。", "若团队尝试桌面挂机/小游戏验证，可直接引入试用，压缩美术与原型搭建耗时。"),
    ("n8n-io/nod", "带独立运行环境的开源个人自动化 Agent", "能自主操作电脑处理催发票、表单与重复行政事务的开源个人代理。", "典型中小 B 与个体效率方向，观察其本地部署门槛，评估封装为中文办公自动化工具的可行性。"),
    ("forma", "1.2 MB 极简无头 3D 建模引擎", "用纯 Rust 重写的轻量无头 Blender，专为 AI Agent 程序化生成 3D 资产设计。", "若后续涉及桌宠 3D 形象或机器鸭外观件生成，可作为轻量化底层能力零件储备。"),
    ("pixelfx", "244 种代码驱动像素特效库", "内置 244 种可直接调用的像素艺术特效代码片段，轻量易集成。", "适合作为桌宠/像素风挂机游戏快速补齐视觉动效的免费零件，绕开重美术短板。"),
    ("jev-chat-jarvis", "回复前自动分析上下文的聊天决策助手", "在用户发送回复前自动阅读对话历史给出策略建议的聊天辅助工具。", "可对照国内微信/客服/销售话术场景验证付费意愿，注意规避外挂式平台风控。"),
    ("figcraft", "开源界面设计与原型工具", "面向产品设计的开源 Figma 轻量替代品，社区 Fork 率超 35%。", "偏设计师通用工具，国内已有即时设计等成熟免费竞品，不建议直接做通用版，仅作组件参考。"),
    ("agent2api", "本地 AI 路由网关与客户端接管工具", "把本地多 Agent 客户端统一接管并转为标准 API 网关复用，Fork 率达 27.5%。", "适合作为团队内部多模型路由与自带 Key（BYOK）架构的技术参考零件。"),
]


def fetch_github_readme_excerpt(repo_full_name: str, max_chars: int = 2400) -> str:
    if not repo_full_name or "/" not in repo_full_name:
        return ""
    headers = {"User-Agent": UA, "Accept": "application/vnd.github.v3+json"}
    gh_tok = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or ""
    if gh_tok:
        headers["Authorization"] = f"Bearer {gh_tok}"
    try:
        url = f"https://api.github.com/repos/{repo_full_name}/readme"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        raw = base64.b64decode(data.get("content", "")).decode("utf-8", errors="ignore")
        cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", raw)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:max_chars]
    except Exception:
        return ""


RADAR_CHANNEL_LABELS = {
    "capability_parts": "能力零件池",
    "wrapper_biz": "封装变现池",
    "internal_eff": "内部提效池",
    "risk_watch": "高风险观察",
    "discard_toy": "底层玩具（已折叠）",
}

VALID_POSITIONINGS = {
    "底层玩具（丢弃）",
    "可复用零件（收进产品线）",
    "适合封装变现（待测需求）",
    "内部提效（团队试用）",
}

CAPABILITY_PART_KEYWORDS = (
    "voice", "tts", "asr", "vad", "webrtc", "realtime", "speech", "audio", "whisper",
    "desktop pet", "桌宠", "overlay", "tray", "godot", "live2d", "vrm", "avatar",
    "microduck", "lerobot", "mujoco", "esp32", "servo", "robot", "vision", "screen",
    "local model", "ollama", "llama", "edge", "memory", "linger",
)

WRAPPER_BIZ_KEYWORDS = (
    "video", "remotion", "manim", "subtitle", "animation", "montage", "hyperframes",
    "pdf", "ocr", "invoice", "document", "markdown", "excel", "crawl", "scrape",
    "ecommerce", "shopify", "tiktok", "translate", "dubbing", "podcast", "clip",
    "screen recorder", "teleprompter", "watermark", "compress",
)

TOY_OR_LEGACY_KEYWORDS = (
    "kernel", "driver", "nvdriver", "xnulinux", "llm.asm", "assembly", "bootloader",
    "shader", "dxil", "recompil", "compatibility layer", "portwatch", "remote-jobs",
    "awesome-", "ansible", "rustdesk",
)


def infer_radar_channel(
    name: str,
    desc: str,
    topics: Optional[List[str]] = None,
    explicit_channel: str = "",
    positioning: str = "",
    compliance_risk: str = "无",
) -> str:
    if compliance_risk.startswith("高"):
        return "risk_watch"
    if positioning == "底层玩具（丢弃）":
        return "discard_toy"
    if explicit_channel in ("capability_parts", "wrapper_biz", "internal_eff"):
        return explicit_channel
    blob = f"{name} {desc} {' '.join(topics or [])}".lower()
    if any(k in blob for k in CAPABILITY_PART_KEYWORDS):
        return "capability_parts"
    if any(k in blob for k in WRAPPER_BIZ_KEYWORDS):
        return "wrapper_biz"
    if any(k in blob for k in ("agent", "mcp", "codex", "claude", "harness", "cli", "skill", "workflow", "playwright", "test", "profiler")):
        return "internal_eff"
    if positioning == "可复用零件（收进产品线）":
        return "capability_parts"
    if positioning == "适合封装变现（待测需求）":
        return "wrapper_biz"
    return "internal_eff"


def build_four_questions(
    name: str,
    desc: str,
    audience: str,
    form: str,
    risk: str,
    pet_fit: str,
    stars: int = 0,
    forks: int = 0,
    open_issues: int = 0,
    age_days: int = -1,
    topics: Optional[List[str]] = None,
    explicit_channel: str = "",
) -> Dict[str, str]:
    """对技术雷达项目执行 4 问硬分析：降本判断 / Fork与折腾信号 / 四选一定位 / 落地变现缺口。"""
    blob = f"{name} {desc} {' '.join(topics or [])}".lower()
    fork_pct = round(forks / stars * 100, 1) if stars > 0 else 0.0

    # 1. 四选一定位
    is_toy = (
        form == "底层内核或开发库"
        or any(k in blob for k in TOY_OR_LEGACY_KEYWORDS)
        or (len((desc or "").strip()) < 10 and stars > 0)
    )
    if risk.startswith("高") or is_toy:
        positioning = "底层玩具（丢弃）"
    elif pet_fit == "直接可复用" or explicit_channel == "capability_parts" or any(k in blob for k in CAPABILITY_PART_KEYWORDS):
        positioning = "可复用零件（收进产品线）"
    elif audience in ("C端大众", "中小B行业") or explicit_channel == "wrapper_biz" or any(k in blob for k in WRAPPER_BIZ_KEYWORDS):
        positioning = "适合封装变现（待测需求）"
    else:
        positioning = "内部提效（团队试用）"

    # 2. 降了什么成本？
    if any(k in blob for k in ("voice", "tts", "asr", "vad", "webrtc", "speech", "realtime")):
        cost_reduction = "把原本昂贵或高延迟的云端语音链路压缩为低延迟/端侧可用方案，直接降低互动产品单用户算力成本。"
    elif any(k in blob for k in ("video", "remotion", "manim", "montage", "hyperframes", "subtitle", "dubbing")):
        cost_reduction = "把人工数小时剪辑/配字幕/做动画压到几分钟代码或批量出片，人力耗时降 5~10 倍。"
    elif any(k in blob for k in ("pdf", "ocr", "document", "invoice", "excel", "crawl", "scrape")):
        cost_reduction = "把手工整理文档/核对表格/抓数据的重复劳动自动化，显著压缩中小 B 人力耗时。"
    elif any(k in blob for k in ("microduck", "lerobot", "mujoco", "esp32", "robot")):
        cost_reduction = "把数万元科研级机器人方案打到千元开源可复刻级别，大幅拉低具身技术试错门槛。"
    elif any(k in blob for k in ("agent", "mcp", "codex", "harness", "playwright", "autoloop", "skill")):
        cost_reduction = "减少研发手工写胶水代码与重复调试耗时，属于内部工程效率放大器。"
    elif positioning == "底层玩具（丢弃）":
        cost_reduction = "偏底层内核、老牌存量或极客整活轮子，对团队当前业务没有直接降本或变现杠杆。"
    else:
        cost_reduction = "属于通用效率或小众工具探索，尚未体现 5 倍以上明显成本跃迁，需实测验证。"

    # 3. Fork 率与折腾门槛信号
    age_note = f"（建仓 {age_days} 天）" if age_days >= 0 else ""
    issue_note = f"，当前 {open_issues} 个开放 Issue" if open_issues > 0 else ""
    if stars > 0 and fork_pct >= 12:
        fork_issue_signal = f"Fork 率 {fork_pct}%（{forks:,}/{stars:,}）偏高{age_note}{issue_note}——说明大量人在真动手复刻/二开，若安装麻烦就存在现成“一键打包”付费需求。"
    elif stars > 0 and fork_pct >= 6:
        fork_issue_signal = f"Fork 率 {fork_pct}%（{forks:,}/{stars:,}）属中等{age_note}{issue_note}——有一定二开尝试，建议翻看 Issue 确认是不是卡在环境配置或中文适配。"
    elif stars > 0:
        fork_issue_signal = f"Star {stars:,} 但 Fork 率仅 {fork_pct}%{age_note}{issue_note}——偏“点赞收藏吃灰”型关注，慎防极客自嗨，必须有社媒需求印证再动手。"
    else:
        fork_issue_signal = f"社区早期讨论项目{age_note}，尚无足够 Fork 与 Issue 样本，仅作风向观察。"

    # 4. 普通人离用上还差哪一步？（收费溢价点）
    if risk.startswith("高"):
        landing_gap = "存在明显版权、模拟器或无审查合规风险，只标风险观察，不投入公域变现。"
    elif positioning == "底层玩具（丢弃）":
        landing_gap = "纯底层系统/极客玩具，普通人没有使用场景，不存在封装溢价空间。"
    elif positioning == "可复用零件（收进产品线）":
        landing_gap = "它本身是底层能力零件（缺开箱即用客户端、中文配置与稳定联调），直接嵌进团队产品或打包成免配置镜像才有溢价。"
    elif positioning == "适合封装变现（待测需求）":
        if form == "CLI脚本":
            landing_gap = "目前停留在英文命令行/手动配环境阶段；普通人卡在安装、图形界面与国内模型/网络适配，做成双击可用的中文极简客户端就是溢价点。"
        else:
            landing_gap = "缺中文场景模板、国内付费闭环与低门槛新手引导；先去闲鱼/B站/小红书验证是否有真实求助帖再决定封装。"
    else:
        landing_gap = "面向程序员的内部效率工具，外部付费盘子窄，直接给团队接入提效即可，不花时间对外包装。"

    return {
        "cost_reduction": cost_reduction,
        "fork_issue_signal": fork_issue_signal,
        "positioning": positioning,
        "landing_gap": landing_gap,
    }


def heuristic_extract_tags(
    name: str,
    desc: str,
    readme: str = "",
    topics: Optional[List[str]] = None,
    stars: int = 0,
    forks: int = 0,
    open_issues: int = 0,
    age_days: int = -1,
    explicit_channel: str = "",
) -> Dict[str, str]:
    short = name.split("/")[-1]
    blob = f"{name} {desc} {readme[:800]} {' '.join(topics or [])}".lower()

    if any(k in blob for k in HIGH_RISK_KEYWORDS):
        risk = "高（无审查/版权/模拟器风险）"
    elif any(k in blob for k in MID_RISK_KEYWORDS):
        risk = "中（爬虫/平台风控）"
    else:
        risk = "无"

    if any(k in blob for k in ("kernel", "driver", "recompil", "shader", "emulator", "arm64", "compatibility layer", "firmware")):
        form = "底层内核或开发库"
    elif any(k in blob for k in ("desktop", "tray", "gui", "mac", "windows", "godot", "desktop pet", "remote desktop")):
        form = "桌面GUI"
    elif any(k in blob for k in ("web", "saas", "dashboard", "studio", "browser", "tracker", "directory")):
        form = "Web/SaaS"
    else:
        form = "CLI脚本"

    dev_hits = sum(1 for k in DEV_ONLY_KEYWORDS if k in blob)
    biz_hits = sum(1 for k in CONSUMER_OR_SMB_KEYWORDS if k in blob)
    if risk.startswith("高"):
        audience = "纯开发者" if dev_hits >= 1 else "C端大众"
    elif dev_hits >= 1 and biz_hits == 0:
        audience = "纯开发者"
    elif biz_hits >= 1 and dev_hits == 0:
        audience = "C端大众" if any(k in blob for k in ("game", "pet", "study", "music", "桌宠", "游戏", "microduck")) else "中小B行业"
    elif form in ("底层内核或开发库", "CLI脚本"):
        audience = "纯开发者"
    else:
        audience = "中小B行业"

    if any(k in blob for k in ("microduck", "桌宠", "desktop pet", "lerobot", "mujoco", "esp32", "voice", "tts", "vad", "webrtc", "godot", "linger")):
        pet_fit = "直接可复用"
    elif any(k in blob for k in ("agent", "harness", "memory", "mcp", "codex", "deepseek", "openmontage", "hyperframes")):
        pet_fit = "间接相关"
    else:
        pet_fit = "无关"

    fork_pct = round(forks / stars * 100, 1) if stars > 0 else 0.0
    if stars > 0 and forks > 0:
        why_hot = f"Star 达 {stars:,}、Fork 达 {forks:,}（复刻率 {fork_pct}%），说明实操复刻热度较高。" if fork_pct >= 12 else f"社区热度达 {stars:,} Star（{forks:,} Fork），属于同类高关注项目。"
    elif stars > 0:
        why_hot = f"在海外技术社区获得 {stars} 赞讨论，处于早期关注阶段。"
    else:
        why_hot = "未获取到足够社区讨论量，仅作基础收录。"

    # 优先匹配精准中文解读，避免半截英文和模板套话
    curated = next(((t, w, d) for k, t, w, d in CURATED_ZH_PROFILES if k in short.lower() or k in name.lower()), None)
    if curated:
        zh_title, what_it_does, disposal = curated
        plain_title = f"{zh_title}（{short}）"
    else:
        clean_desc = re.sub(r"\s+", " ", (desc or "").strip())
        # 清洗掉旧版抓取器遗留的“海外独立开发者近期展示项目...”废话
        if "反映一线工具需求风向" in clean_desc:
            clean_desc = name
        what_it_does = clean_desc[:110] if clean_desc else f"开源项目 {name}（建议点击链接查看英文原页）。"
        if risk.startswith("高"):
            disposal = "存在明显版权、模拟器或无审查合规风险，已自动隔离出主商业候选榜，仅作技术观察。"
            prefix = "高风险观察"
        elif pet_fit == "直接可复用":
            disposal = "与团队「能力零件 / 实时交互与桌宠」方向直接相关，建议研发优先评估可复用模块。"
            prefix = "能力零件"
        elif audience == "纯开发者":
            disposal = "偏底层或开发者自用工具，直接对外卖钱受众窄，归入研发向内提效参考。"
            prefix = "研发提效"
        else:
            disposal = f"面向{audience}的潜在工具方向，目前尚缺国内真实买家证据，建议先查闲鱼/小红书求助帖再决定是否晋级。"
            prefix = "待验工具"
        title_snip = re.sub(r"\s+\S*$", "", short if len(short) <= 22 else short[:22])
        plain_title = f"{prefix} · {title_snip}"

    fq = build_four_questions(
        name=name,
        desc=f"{desc} {what_it_does}",
        audience=audience,
        form=form,
        risk=risk,
        pet_fit=pet_fit,
        stars=stars,
        forks=forks,
        open_issues=open_issues,
        age_days=age_days,
        topics=topics,
        explicit_channel=explicit_channel,
    )
    radar_channel = infer_radar_channel(
        name=name,
        desc=desc,
        topics=topics,
        explicit_channel=explicit_channel,
        positioning=fq["positioning"],
        compliance_risk=risk,
    )

    return {
        "target_audience": audience,
        "delivery_form": form,
        "compliance_risk": risk,
        "pet_line_fit": pet_fit,
        "plain_title": plain_title,
        "what_it_does": what_it_does,
        "why_hot": why_hot,
        "disposal_advice": disposal,
        "cost_reduction": fq["cost_reduction"],
        "fork_issue_signal": fq["fork_issue_signal"],
        "positioning": fq["positioning"],
        "landing_gap": fq["landing_gap"],
        "radar_channel": radar_channel,
        "radar_channel_label": RADAR_CHANNEL_LABELS.get(radar_channel, "技术原料池"),
        "extract_mode": "rule_curated" if curated else "rule_fallback",
    }


def extract_intel_with_llm(
    name: str,
    desc: str,
    readme: str = "",
    topics: Optional[List[str]] = None,
    stars: int = 0,
    forks: int = 0,
    open_issues: int = 0,
    age_days: int = -1,
    explicit_channel: str = "",
) -> Dict[str, str]:
    """配置了环境变量 DEEPSEEK_API_KEY 时调用大模型生成精准中文情报与四问硬分析；未配置时自动走本地规则回退。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return heuristic_extract_tags(
            name, desc, readme, topics,
            stars=stars, forks=forks, open_issues=open_issues,
            age_days=age_days, explicit_channel=explicit_channel,
        )

    api_base = (os.getenv("DEEPSEEK_API_BASE") or "https://api.deepseek.com/v1").strip().rstrip("/")
    model = (os.getenv("DEEPSEEK_MODEL") or "deepseek-chat").strip()

    prompt = (
        "你是面向小型工程团队的技术商业分析员。请阅读以下开源项目信息，全部用平实中文输出严格 JSON 对象，禁止套话和空话。\n"
        "JSON 必须包含以下 12 个字符串键：\n"
        '1. "target_audience": 只能从 ["C端大众", "中小B行业", "纯开发者"] 中选一个\n'
        '2. "delivery_form": 只能从 ["Web/SaaS", "桌面GUI", "CLI脚本", "底层内核或开发库"] 中选一个\n'
        '3. "compliance_risk": 只能从 ["无", "中（爬虫/平台风控）", "高（无审查/版权/模拟器风险）"] 中选一个\n'
        '4. "pet_line_fit": 与实时语音/端侧模型/桌宠/具身主线的契合度，只能从 ["直接可复用", "间接相关", "无关"] 中选一个\n'
        '5. "plain_title": 中文人话短标题，格式 "[场景或用途]（原仓库名）"，不超过 28 字\n'
        '6. "what_it_does": 30~60 字纯中文白话说明它解决什么问题、怎么用\n'
        '7. "why_hot": 20~40 字提炼近期受到关注的具体技术或业务卖点\n'
        '8. "disposal_advice": 30~60 字明确建议（具体怎么测需求，或直言不适合对外卖钱仅作研发参考）\n'
        '9. "cost_reduction": 25~55 字回答“它把什么旧成本或耗时打下来 5~10 倍？没有就直言是普通新轮子”\n'
        '10. "fork_issue_signal": 25~55 字结合 Star/Fork 率/Issue 判断是“点赞吃灰”还是“高复刻、存在打包付费需求”\n'
        '11. "positioning": 严格四选一：["底层玩具（丢弃）", "可复用零件（收进产品线）", "适合封装变现（待测需求）", "内部提效（团队试用）"]\n'
        '12. "landing_gap": 25~55 字回答“非技术用户离用上还差哪一步（安装包/界面/中文适配）？那一步就是收费溢价点”\n\n'
        f"项目名: {name}\nStars: {stars} / Forks: {forks} / Open Issues: {open_issues}\nTopics: {', '.join(topics or [])}\n"
        f"Description: {desc}\nREADME 节选: {readme[:2000]}"
    )

    try:
        payload = json.dumps(
            {
                "model": model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": "只返回合法 JSON，必须全部使用简明平实的中文表达。"},
                    {"role": "user", "content": prompt},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{api_base}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25, context=SSL_CTX) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
        parsed = json.loads(content)
        valid_aud = {"C端大众", "中小B行业", "纯开发者"}
        valid_form = {"Web/SaaS", "桌面GUI", "CLI脚本", "底层内核或开发库"}
        valid_risk = {"无", "中（爬虫/平台风控）", "高（无审查/版权/模拟器风险）"}
        valid_fit = {"直接可复用", "间接相关", "无关"}
        fallback = heuristic_extract_tags(
            name, desc, readme, topics,
            stars=stars, forks=forks, open_issues=open_issues,
            age_days=age_days, explicit_channel=explicit_channel,
        )
        pos = parsed.get("positioning") if parsed.get("positioning") in VALID_POSITIONINGS else fallback["positioning"]
        risk_val = parsed.get("compliance_risk") if parsed.get("compliance_risk") in valid_risk else fallback["compliance_risk"]
        r_ch = infer_radar_channel(name, desc, topics, explicit_channel=explicit_channel, positioning=pos, compliance_risk=risk_val)
        return {
            "target_audience": parsed.get("target_audience") if parsed.get("target_audience") in valid_aud else fallback["target_audience"],
            "delivery_form": parsed.get("delivery_form") if parsed.get("delivery_form") in valid_form else fallback["delivery_form"],
            "compliance_risk": risk_val,
            "pet_line_fit": parsed.get("pet_line_fit") if parsed.get("pet_line_fit") in valid_fit else fallback["pet_line_fit"],
            "plain_title": str(parsed.get("plain_title") or fallback["plain_title"])[:50],
            "what_it_does": str(parsed.get("what_it_does") or fallback["what_it_does"])[:160],
            "why_hot": str(parsed.get("why_hot") or fallback["why_hot"])[:120],
            "disposal_advice": str(parsed.get("disposal_advice") or fallback["disposal_advice"])[:160],
            "cost_reduction": str(parsed.get("cost_reduction") or fallback["cost_reduction"])[:140],
            "fork_issue_signal": str(parsed.get("fork_issue_signal") or fallback["fork_issue_signal"])[:140],
            "positioning": pos,
            "landing_gap": str(parsed.get("landing_gap") or fallback["landing_gap"])[:140],
            "radar_channel": r_ch,
            "radar_channel_label": RADAR_CHANNEL_LABELS.get(r_ch, "技术原料池"),
            "extract_mode": f"llm:{model}",
        }
    except Exception:
        return heuristic_extract_tags(
            name, desc, readme, topics,
            stars=stars, forks=forks, open_issues=open_issues,
            age_days=age_days, explicit_channel=explicit_channel,
        )


def match_market_signals(
    repo_name: str,
    desc: str,
    what_it_does: str,
    signals: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    严格的需求×技术交叉印证：
    1. 仅匹配真实需求/痛点/交易渠道（闲鱼/小红书/AppStore差评/B站/微信/蝉妈妈/V2EX），
       彻底排除 AppStore应用目录、Notion模板、Steam商品页、GitHub自身！
    2. 只认高区分度专有词（如项目自身短名、microduck、remotion、manim、godot、playwright、桌宠、标书、报价单等），
       严禁拿 video/image/photo/agent/tool 等泛词乱匹配无关 App！
    """
    short = repo_name.split("/")[-1].lower()
    raw_text = f"{repo_name} {desc} {what_it_does}".lower()

    # 精准实体词（要求非泛词，且长度足够区分）
    strict_terms = []
    if len(short) >= 4 and short not in GENERIC_STOP_WORDS and re.fullmatch(r"[a-z0-9_-]+", short):
        strict_terms.append(short)
        if "-" in short:
            for part in short.split("-"):
                if len(part) >= 5 and part not in GENERIC_STOP_WORDS:
                    strict_terms.append(part)

    # 高辨识度专业场景词白名单（仅当项目和需求信号同时精确命中同一窄场景才算交叉印证）
    domain_anchors = (
        "microduck", "机器鸭", "remotion", "manim", "开智小曲", "知识动画", "godot",
        "桌宠", "桌面宠物", "playwright", "rustdesk", "远控", "远程桌面", "标书", "门窗报价",
        "提词器", "错题打印", "考研规划", "openmontage",
        "hyperframes", "lerobot", "mujoco", "esp32", "tts", "实时语音", "语音合成", "口播", "剪辑", "字幕",
    )
    anchor_hits = [a for a in domain_anchors if a in raw_text]

    matched = []
    for s in signals:
        if s.get("is_noise") or s.get("record_type") == "comment":
            continue
        ch = str(s.get("channel") or "")
        # 严格过滤：必须是真实需求/交易/差评渠道，绝不匹配纯软件上架目录
        if "应用(" in ch or "GitHub" in ch or not any(valid_ch in ch for valid_ch in REAL_DEMAND_CHANNELS):
            continue
        hay = f"{s.get('title', '')} {s.get('content', '')}".lower()
        direct_repo_hit = any(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", hay) for t in strict_terms[:1])
        same_anchor_hits = [a for a in anchor_hits if a in hay]
        if direct_repo_hit or len(same_anchor_hits) >= 1:
            matched.append({
                "id": s.get("id"),
                "display_id": s.get("display_id") or f"S{s.get('id')}",
                "channel": ch,
                "title": str(s.get("title") or "")[:52],
                "hit_terms": ([short] if direct_repo_hit else []) + same_anchor_hits[:2],
            })
            if len(matched) >= 5:
                break
    return matched


def compute_rule_score(
    tags: Dict[str, str],
    stars: int = 0,
    forks: int = 0,
    cross_signal_count: int = 0,
) -> Dict[str, Any]:
    fork_rate = (forks / stars) if stars > 0 else 0.0
    star_pts = 14 if stars >= 5000 else (11 if stars >= 2000 else (8 if stars >= 500 else 5))
    fork_pts = 6 if fork_rate >= 0.12 else (4 if fork_rate >= 0.06 else 2)
    cross_pts = min(10, cross_signal_count * 4)
    demand_score = min(30, star_pts + fork_pts + cross_pts)

    aud_table = {"C端大众": 28, "中小B行业": 26, "纯开发者": 10}
    aud_score = aud_table.get(tags.get("target_audience", "纯开发者"), 10)

    form_table = {"Web/SaaS": 18, "桌面GUI": 16, "CLI脚本": 14, "底层内核或开发库": 6}
    delivery_score = form_table.get(tags.get("delivery_form", "CLI脚本"), 10)

    fit_table = {"直接可复用": 20, "间接相关": 10, "无关": 0}
    strategy_score = fit_table.get(tags.get("pet_line_fit", "无关"), 0)

    raw_total = demand_score + aud_score + delivery_score + strategy_score
    capped = False
    cap_reason = ""
    total = raw_total

    if cross_signal_count == 0 and total > 65:
        total = 65
        capped = True
        cap_reason = "无社媒/交易端需求印证，规则硬封顶 65 分"

    risk = tags.get("compliance_risk", "无")
    blocked = risk.startswith("高")
    block_reason = f"触发合规门控（{risk}），不进入主商业候选榜" if blocked else ""

    if blocked:
        track = "risk_watch"
        track_label = "高风险观察（不入主榜）"
        pool_stage = "raw_pool"
    elif tags.get("positioning") == "底层玩具（丢弃）":
        track = "discard_toy"
        track_label = "底层玩具（已折叠）"
        pool_stage = "raw_pool"
    elif tags.get("pet_line_fit") == "直接可复用":
        track = "pet_mainline"
        track_label = "能力零件 / 主线复用"
        pool_stage = "raw_pool" if cross_signal_count == 0 else "eligible_main"
    elif tags.get("target_audience") == "纯开发者":
        track = "internal_dev"
        track_label = "内部提效（团队试用）"
        pool_stage = "raw_pool"
    elif total >= 72 and cross_signal_count >= 1:
        track = "cashflow_fast"
        track_label = "适合封装变现（有需求印证）"
        pool_stage = "eligible_main"
    else:
        track = "raw_watch"
        track_label = "封装变现观察（待测需求）"
        pool_stage = "raw_pool"

    return {
        "total": total,
        "raw_total": raw_total,
        "capped": capped,
        "cap_reason": cap_reason,
        "blocked": blocked,
        "block_reason": block_reason,
        "track": track,
        "track_label": track_label,
        "pool_stage": pool_stage,
        "breakdown": {
            "需求与热度": f"{demand_score}/30",
            "人群与变现": f"{aud_score}/30",
            "交付成本": f"{delivery_score}/20",
            "主线契合度": f"{strategy_score}/20",
        },
        "score_detail": f"需求与热度 {demand_score}/30 · 人群与变现 {aud_score}/30 · 交付成本 {delivery_score}/20 · 主线契合度 {strategy_score}/20",
    }


def evaluate_raw_pool_item(
    item: Dict[str, Any],
    signals: List[Dict[str, Any]],
    fetch_readme: bool = False,
) -> Dict[str, Any]:
    name = item.get("name") or item.get("author_or_app") or ""
    desc = item.get("description") or item.get("content") or ""
    stars = int(item.get("stars") or 0)
    forks = int(item.get("forks") or 0)
    open_issues = int(item.get("open_issues") or 0)
    age_days = int(item.get("age_days") if item.get("age_days") is not None else -1)
    topics = item.get("topics") or []
    explicit_channel = str(item.get("radar_channel") or "")

    cached_llm = item.get("llm_intel")
    if isinstance(cached_llm, dict) and cached_llm.get("positioning") in VALID_POSITIONINGS and cached_llm.get("cost_reduction"):
        intel = dict(cached_llm)
    else:
        readme = fetch_github_readme_excerpt(name) if (fetch_readme and "/" in name and "github.com" in str(item.get("url", ""))) else ""
        intel = extract_intel_with_llm(
            name, desc, readme=readme, topics=topics,
            stars=stars, forks=forks, open_issues=open_issues,
            age_days=age_days, explicit_channel=explicit_channel,
        )
    cross_hits = match_market_signals(name, desc, intel["what_it_does"], signals)
    scoring = compute_rule_score(intel, stars=stars, forks=forks, cross_signal_count=len(cross_hits))

    return {
        **item,
        "radar_channel": intel.get("radar_channel") or explicit_channel or "internal_eff",
        "radar_channel_label": intel.get("radar_channel_label") or "技术原料池",
        "fork_rate": round(forks / stars * 100, 1) if stars > 0 else 0.0,
        "intel": intel,
        "cross_signals": cross_hits,
        "rule_score": scoring,
    }


def build_daily_top3_brief(
    main_projects: List[Dict[str, Any]],
    raw_pool: List[Dict[str, Any]],
    signals: List[Dict[str, Any]],
) -> Dict[str, Any]:
    top_main = sorted(main_projects, key=lambda x: x.get("score", 0), reverse=True)[:2]

    cross_promoted = [
        r for r in raw_pool
        if not (r.get("rule_score") or {}).get("blocked")
        and (len(r.get("cross_signals") or []) > 0 or (r.get("intel") or {}).get("pet_line_fit") == "直接可复用")
    ]
    cross_promoted.sort(key=lambda x: (len(x.get("cross_signals") or []), (x.get("rule_score") or {}).get("total", 0)), reverse=True)

    blocked_items = [r for r in raw_pool if (r.get("rule_score") or {}).get("blocked")]
    dev_only_items = [r for r in raw_pool if (r.get("rule_score") or {}).get("track") == "internal_dev"]

    highlights = []
    for p in top_main:
        highlights.append({
            "kind": "主榜优先验证",
            "code": p.get("code"),
            "title": p.get("title"),
            "score": p.get("score"),
            "reason": (p.get("ai_sharp_review") or p.get("plain_what_to_do") or "")[:90],
        })
    if cross_promoted:
        top_tech = cross_promoted[0]
        rs = top_tech.get("rule_score") or {}
        intel = top_tech.get("intel") or {}
        highlights.append({
            "kind": "需求×技术碰撞" if top_tech.get("cross_signals") else "灵魂宠物主线技术",
            "code": top_tech.get("code") or top_tech.get("name"),
            "title": intel.get("plain_title") or top_tech.get("name"),
            "score": rs.get("total", 0),
            "reason": intel.get("disposal_advice") or intel.get("what_it_does") or "",
            "url": top_tech.get("url", ""),
        })

    return {
        "highlights": highlights[:3],
        "stats": {
            "main_board_count": len(main_projects),
            "raw_pool_count": len(raw_pool),
            "cross_matched_count": sum(1 for r in raw_pool if r.get("cross_signals")),
            "pet_line_count": sum(1 for r in raw_pool if (r.get("intel") or {}).get("pet_line_fit") == "直接可复用"),
            "blocked_high_risk_count": len(blocked_items),
            "internal_dev_count": len(dev_only_items),
            "total_signals": len([s for s in signals if s.get("record_type") != "comment"]),
        },
        "blocked_names": [r.get("name") for r in blocked_items[:5]],
    }
