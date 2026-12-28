const SHORT_TITLES = {
  'STRAT-02': 'Steam「AI灵魂桌宠」挂机游戏',
  'STRAT-01': '具身宠物「灵魂大脑」· Microduck',
  'AUTO-01': '2张图爆单裂变 · 违禁词防封台',
  'PROJ-01': '免Claude · 开智小曲动画工坊',
  'TEAM-FE4500': 'TK达人寄样防白嫖 · 自动催片',
  'AUTO-02': '离线防泄密 · 标书废标红线审查',
  'PROJ-02': '判决书转60秒律所案源图解视频',
  'PROJ-03': '考研精确到页打卡 · 教培续费战报',
  'AUTO-03': '门窗定制30秒防飞单报价器',
  'PROJ-04': '反续费套路 · 离线语音提词粗剪',
  'PROJ-05': '一晚3毛钱 · 大肥鱼弹幕整活包',
};
const HERO_TITLES = {
  'STRAT-02': 'Steam 桌面挂机游戏「AI 灵魂桌宠 / 摸鱼小鸭牧场」（免版号全球发行 · 与 Microduck 软硬联动）',
  'STRAT-01': '具身 AI 宠物「灵魂大脑」固件中控 + 步态校准 + 高校实训套件（基于 Microduck）',
  'AUTO-01': '抖音/小红书「2张图带货爆款裂变 + 违禁词防封清洗」批量工作台',
  'PROJ-01': '国内免 Claude「开智小曲 / Remotion 知识动画」一键生成工坊',
  'TEAM-FE4500': 'TikTok 跨境卖家「达人寄样防白嫖自动催片 + 挂车监控」桌面助手',
  'AUTO-02': '工程与政企投标「离线防泄密 · 标书废标红线与串标雷区审查器」',
  'PROJ-02': '律所/财税高客单 IP「枯燥判决书 → 60秒动态图解获客视频」生成器',
  'PROJ-03': '一鱼两吃：闲鱼考研精确到页打卡表 + 教培机构「家长群续费战报」',
  'AUTO-03': '门窗与全屋定制老板「手机点选30秒出图 · 防同行比价飞单报价器」',
  'PROJ-04': '反自动续费套路 · 29.9元买断「离线语音同步悬浮提词 + 气口粗剪器」',
  'PROJ-05': '一晚仅耗3毛钱 · DeepSeek-V4.1-Flash「大肥鱼弹幕整活直播整合包」',
};
function heroTitle(p) {
  return HERO_TITLES[p.code] || cleanText(p.title).replace(/^(?:【[^】]+】|项目\s*\d+[：:])\s*/, "");
}
const RESEARCH_QUESTIONS = {
  'STRAT-02': '20 秒「陪你加班写代码、会暖心护短与蠢萌摔跤的桌面小鸭子」实机短视频，能否在 2 周内攒够 3,000 个 Steam 愿望单？',
  'STRAT-01': '手搓复刻玩家与高校实验室是否愿为「免配环境 Sim2Real 校准固件 + DeepSeek 情绪大脑」付费？',
  'AUTO-01': '带货创作者是否愿意为批量出图付费？',
  'PROJ-01': '收藏教程、遇到配置困难的人，是否愿意为成片付费？',
  'TEAM-FE4500': '熟人客户是否愿意为寄样跟进付定金？需求能否复制到其他卖家？',
  'AUTO-02': '投标团队是否愿意为检查付费，并愿意提供可用于验证的样本？',
  'PROJ-02': '律所是否愿意为样片付费，审核耗时会不会抵消制作效率？',
  'PROJ-03': '先验证哪类客户会付款：备考用户，还是需要续费沟通的教培机构？',
  'AUTO-03': '门窗商家是否会用快速报价替代现有流程，并为此付费？',
  'PROJ-04': '对扣费和操作不满的用户，是否愿意为离线买断版付费？',
  'PROJ-05': '直播创作者是否愿意为互动效果和低运行成本付费？',
};
const BRIEFS = {
  'STRAT-02': '避开国内小游戏版号限制与重度独游长周期风险，复用「灵魂大脑」状态机做一款驻留屏幕底部的 Steam 挂机陪伴桌宠，先赚全球买断美金，再与实体 Microduck 同步记忆。',
  'STRAT-01': '趁双足机器人硬件成本降至 1500 元左右、复刻人数激增，不做低毛利外壳加工，专注为机械躯壳装上「灵魂大脑」（多模态情绪交互固件 + 真机步态校准 + 高校实训套件）。',
  'AUTO-01': '帮图文带货创作者用一张商品图批量生成素材，并提示需要人工复核的文案。',
  'PROJ-01': '把讲义、课程笔记或科普文稿转换成带配音的知识动画，省掉手写分镜和配置环境的时间。',
  'TEAM-FE4500': '让跨境卖家按寄样状态跟进达人，及时发现未交片或未挂商品链接的订单。',
  'AUTO-02': '在本地检查标书的易漏项，帮助投标团队在提交前复核格式和约束。',
  'PROJ-02': '把判决书或政策材料做成短视频样片，帮助律所和财税创作者降低图解制作成本。',
  'PROJ-03': '用同一套规划能力生成备考打卡表，或生成教培机构发给家长的成长报告。',
  'AUTO-03': '让门窗和定制柜商家在手机上选择规格，向顾客发出可追踪的报价单。',
  'PROJ-04': '把语音跟随提词和停顿粗剪放进同一款离线工具，用买断价格验证需求。',
  'PROJ-05': '让直播创作者用本地规则处理常见弹幕，减少模型调用并保留互动效果。',
};
const FACTORS = [
  ['付费意愿', '付费意愿'], ['获客截流', '获客渠道'], ['研发交付', '研发交付'],
  ['竞争缝隙', '竞争空间'], ['48h测款', '快速验证'],
];
const STAGES = [
  ['planned', '待验证'], ['running', '验证中'], ['pass', '已达到条件'],
  ['fail', '未达到条件'], ['unclear', '结果不充分'],
];
const VALIDATION_KEY = 'mr_validation_v1';

let selectedCode = new URLSearchParams(location.hash.slice(1)).get('project') || '';
let workMode = localStorage.getItem('mr_work_mode') || 'focus';
let savedReports = readReports();

function readReports() {
  try {
    const data = JSON.parse(localStorage.getItem(VALIDATION_KEY) || '{}');
    return data && typeof data === 'object' && !Array.isArray(data) ? data : {};
  } catch { return {}; }
}

function shortTitle(p) {
  if (p.code?.startsWith('RADAR-')) return cleanText(p.title).replace('[自动发现候选] 基于近期飙升开源项目 ', '开源候选 · ').replace(' 的本土化工具/服务封装', '');
  return SHORT_TITLES[p.code] || cleanText(p.title).replace(/^(?:【[^】]+】|项目\s*\d+[：:])\s*/, '');
}

function evidenceFor(p) {
  return [...new Set(p.evidence_ids || [])].map(id => SIG_MAP[id]).filter(Boolean);
}

function sourceLabel(p) {
  return cleanText(p.category_tag).split('·')[0].trim() || '来源未标注';
}

function factorValues(p) {
  const detail = cleanText(p.score_detail);
  return FACTORS.map(([source, label]) => {
    const m = detail.match(new RegExp(source + '\\s*(\\d+)\\s*/\\s*(\\d+)'));
    if (!m || +m[2] <= 0 || +m[1] > +m[2]) return { label };
    return { label, score: +m[1], max: +m[2] };
  });
}

function stageName(key) {
  return STAGES.find(([id]) => id === key)?.[1] || STAGES[0][1];
}

function scoreText(p) {
  return Number.isFinite(p.score) ? String(p.score) : '—';
}

function renderProjects() {
  const list = getAllProjects();
  const signals = (DATA.signals || []).filter(record => record.record_type !== 'comment');
  const useSummary = Boolean(DATA.hosted_assets && DATA.signal_summary && !window.__MARKET_LOADED__);
  const totalSignals = useSummary ? DATA.signal_summary.total : signals.length;
  const valid = useSummary ? DATA.signal_summary.valid : signals.filter(s => !s.is_noise && s.verified_wechat !== false).length;
  const channelCount = useSummary
    ? new Set((DATA.signal_summary.channels || []).map(channelLabel).filter(Boolean)).size
    : new Set(signals.map(s => channelLabel(s.channel)).filter(Boolean)).size;
  if (!list.some(p => p.code === selectedCode)) selectedCode = list[0]?.code || '';
  const archived = (DATA.archives || []).length;
  document.getElementById('tab-projects').innerHTML = `
    <div class="research-heading">
      <div>
        <div class="research-kicker"><span aria-hidden="true"></span> 商机研究 / 本期观察</div>
        <h2>机会工作台</h2>
        <p>从市场信号出发，找到下一个值得验证的方向。</p>
      </div>
      <div class="mode-select" aria-label="查看方式">
        <button type="button" class="btn" id="quickMode" aria-pressed="${workMode === 'quick'}" onclick="setWorkMode('quick')">速读概览</button>
        <button type="button" class="btn" id="focusMode" aria-pressed="${workMode === 'focus'}" onclick="setWorkMode('focus')">完整深度</button>
        <button type="button" class="btn" id="testingMode" aria-pressed="${workMode === 'testing'}" onclick="setWorkMode('testing')">48h 验证中</button>
        <button type="button" class="btn" id="matrixMode" aria-pressed="${workMode === 'matrix'}" onclick="setWorkMode('matrix')">横向比较</button>
      </div>
    </div>
    ${renderDailyBrief()}
    <div class="research-stats" aria-label="本期数据概况">
      <div><span>候选方向</span><strong id="kpiProjects">${list.length}</strong><small>包含本机提报</small></div>
      <div><span>有效信号</span><strong>${valid}</strong><small>采集 ${totalSignals} · 过滤 ${totalSignals - valid}</small></div>
      <div><span>实际来源渠道</span><strong>${channelCount}</strong><small>按来源平台统计</small></div>
      <div><span>已归档批次</span><strong>${archived}</strong><small>按采集批次归档</small></div>
    </div>
    ${list.length ? workMode === 'matrix' ? renderMatrix(list) : workMode === 'testing' ? renderTestingView(list) : `
    <div class="research-desk">
      <aside class="desk-panel watch-panel">
        <div class="panel-head"><h3>候选方向</h3><span class="panel-count">${list.length} 个</span></div>
        <div class="watch-sort"><span>方向 / 验证状态</span><span>评分 ↓</span></div>
        <div id="watchList" onkeydown="navigateCandidates(event)"></div>
      </aside>
      <div id="researchSelection" class="research-selection"></div>
    </div>` : '<div class="inspector">当前批次暂无候选方向。</div>'}
  `;
  if (list.length && workMode !== 'matrix' && workMode !== 'testing') updateSelection(list);
}

function renderWatchlist(list) {
  return list.map((p, i) => `
    <button type="button" class="watch-item" data-rank="${i}" aria-pressed="${p.code === selectedCode}" onclick="selectProject(${i})">
      <span class="watch-rank">${String(i+1).padStart(2, '0')}</span>
      <span class="watch-label"><strong>${esc(shortTitle(p))}</strong><small>${esc(stageName(savedReports[p.code]?.stage))} · ${evidenceFor(p).length} 条关联</small></span>
      <span class="watch-score">${scoreText(p)}</span>
    </button>`).join('');
}

function updateSelection(list) {
  const watch = document.getElementById('watchList');
  if (!watch.children.length) watch.innerHTML = renderWatchlist(list);
  for (const item of watch.children) {
    item.setAttribute('aria-pressed', String(list[Number(item.dataset.rank)]?.code === selectedCode));
  }
  const index = list.findIndex(p => p.code === selectedCode);
  const p = list[index];
  if (!p) return;
  const selection = document.getElementById('researchSelection');
  selection.innerHTML = `
    <div class="research-main">
      <section class="desk-panel project-brief" aria-labelledby="activeProject">
        <div class="brief-grid">
          <div>
            <div class="brief-eyebrow"><span class="asset-code">${esc(p.code)}</span><span>${esc(sourceLabel(p))}</span><span class="asset-code" style="color:var(--gold);border-color:#5c4d26;background:#262013;">${esc((p.compounding && p.compounding.tier) || "重点方向")}</span></div>
            ${hasDeepDive(p.code)
              ? `<button type="button" class="btn dd-jump" onclick="openDeepDive('${esc(p.code)}')">查看立项深挖 →</button>`
              : `<button type="button" class="btn dd-jump" onclick="openDeepDiveModal('${esc(p.code)}')">发起立项深挖</button>`}
            <h3 id="activeProject">${esc(heroTitle(p))}</h3>
            <p class="brief-lead">${esc(p.plain_what_to_do || BRIEFS[p.code])}</p>
          </div>
          ${scoreDial(p)}
        </div>
        ${p.ai_sharp_review ? `
        <div class="sharp-callout">
          <div class="sharp-badge">AI 锐评 · 商业切入点与真实数据诊断</div>
          <p>${esc(p.ai_sharp_review)}</p>
        </div>` : ""}
        ${RESEARCH_QUESTIONS[p.code] ? `<div class="brief-question"><span>关键问题</span><p>${esc(RESEARCH_QUESTIONS[p.code])}</p></div>` : ""}
      </section>
      ${workMode === 'quick' ? `
      <section class="desk-panel" style="padding:14px 16px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <strong style="font-size:13.5px;">核心商业速览（一屏看懂投多少、赚多少、需要几人）</strong>
          <button type="button" class="btn" onclick="setWorkMode('focus')">切换完整深度档案 →</button>
        </div>
        <div class="quick-digest-grid">
          <div class="card-cell"><span class="cell-k">利润预估与收入来源</span><div class="cell-v">${esc(p.biz_eval?.profit || "待核算")}</div></div>
          <div class="card-cell"><span class="cell-k">所需人数与研发周期</span><div class="cell-v">${esc(p.biz_eval?.team || "1~2人")} · ${esc(p.biz_eval?.time || "1周内")}</div></div>
          <div class="card-cell"><span class="cell-k">初期资金成本与合规</span><div class="cell-v">${esc(p.biz_eval?.cost || "<100元")}</div></div>
        </div>
      </section>
      <div class="research-panels" style="grid-template-columns:1fr;">
        ${renderFactors(p)}
      </div>
      ` : `
      <div class="research-panels">
        ${renderLinkedEvidence(p)}
        ${renderFactors(p)}
      </div>
      <section class="desk-panel archive-open">
        <div class="panel-head"><h3>完整立项评估档案（执行流程 · 长期技术壁垒 · 成本利润与合规核算）</h3><span class="panel-count">${esc(p.code)}</span></div>
        <div class="archive-open-body">
          ${renderUnfoldedArchive(p)}
        </div>
      </section>`}
    </div>
    <aside class="research-context">
      ${renderValidation(p)}
      ${p.who_pays_and_price ? `<section class="desk-panel"><div class="panel-head"><h3>客群与定价</h3></div><div class="context-note">${esc(p.who_pays_and_price)}</div></section>` : ''}
    </aside>`;
}

function scoreDial(p) {
  const value = Number.isFinite(p.score) ? Math.max(0, Math.min(100, p.score)) : 0;
  return `<div class="score-dial" aria-label="评估分 ${scoreText(p)}，满分 100">
    <svg viewBox="0 0 120 120" aria-hidden="true">
      <circle class="dial-guide" cx="60" cy="60" r="56"/>
      <circle class="dial-track" cx="60" cy="60" r="48"/>
      <circle class="dial-fill" cx="60" cy="60" r="48" pathLength="100" stroke-dasharray="${value} 100" transform="rotate(-90 60 60)"/>
    </svg>
    <div class="dial-caption" aria-hidden="true"><strong>${scoreText(p)}</strong><span>评估分 / 100</span></div>
  </div>`;
}

function navigateCandidates(event) {
  const directions = {ArrowUp:-1, ArrowDown:1, ArrowLeft:-1, ArrowRight:1};
  const step = directions[event.key];
  const item = event.target.closest('.watch-item');
  if (!item || !step) return;
  const next = Number(item.dataset.rank) + step;
  if (next < 0 || next >= event.currentTarget.children.length) return;
  event.preventDefault();
  selectProject(next);
  document.querySelector('.watch-item[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
}

function selectProject(index) {
  const list = getAllProjects();
  if (!list[index]) return;
  if (list[index].code === selectedCode && workMode !== 'matrix') return;
  selectedCode = list[index].code;
  history.replaceState(null, '', '#project=' + encodeURIComponent(selectedCode));
  if (workMode === 'matrix') {
    workMode = 'focus';
    renderProjects();
    const active = document.querySelector('.watch-item[aria-pressed=true]');
    active?.focus({preventScroll: true});
    document.getElementById('tab-projects').scrollIntoView({block: 'start'});
  } else {
    updateSelection(list);
    document.querySelector('.watch-item[aria-pressed=true]')?.focus({preventScroll: true});
  }
}

function setWorkMode(mode) {
  if (mode === workMode) return;
  workMode = mode;
  try { localStorage.setItem('mr_work_mode', mode); } catch {}
  renderProjects();
  document.getElementById(mode === 'quick' ? 'quickMode' : mode === 'focus' ? 'focusMode' : mode === 'testing' ? 'testingMode' : 'matrixMode')?.focus();
}

function renderFactors(p) {
  const reasons = p.score_reasons || {};
  const payScore = factorValues(p)[0]?.score ?? 30;
  const warnHtml = payScore < 20 ? `<div style="margin-bottom:10px;padding:7px 10px;border-radius:6px;background:rgba(239,68,68,0.12);border:1px solid rgba(239,68,68,0.35);color:#fca5a5;font-size:12px;">注意：该方向尚未验证真实付费交易（付费分 &lt; 20），严禁直接投入重度开发，须先测款。</div>` : "";
  return `
    <section class="desk-panel" aria-label="立项评分依据">
      <div class="panel-head"><h3>立项评分与给分依据</h3><span class="panel-count">客观证据档位制</span></div>
      <div class="factor-body">
        ${warnHtml}
        ${factorValues(p).map(({label, score, max}) => {
          const rText = reasons[label] || "";
          return `
          <div class="factor-row">
            <div><span style="font-weight:500;color:var(--text);">${label}</span><span class="mono">${max ? score + ' / ' + max : '—'}</span></div>
            ${max ? `<meter min="0" max="${max}" value="${score}" aria-label="${label}"></meter>` : ''}
            ${rText ? `<div class="factor-reason">${esc(rText)}</div>` : ''}
          </div>`;
        }).join('')}
        <details class="rubric-guide">
          <summary>查看评分标尺说明（每档怎么给分？）</summary>
          <ul class="rubric-list">
            <li><strong>付费意愿 (40分)</strong>：闲鱼/蝉妈妈同款想要&gt;500或已收定金=35~40分；想要50~500或万评内购App=26~34分；仅口头求链接无交易=15~22分；无付费迹象=0~14分（一票否决预警）。</li>
            <li><strong>获客渠道 (25分)</strong>：高赞痛点帖评论区可直接截流或有现成精准群=20~25分；靠闲鱼/Steam长尾搜索自然获客=14~19分；需起号赌流量或买量=5~12分。</li>
            <li><strong>研发交付 (15分)</strong>：复用现有代码3~5天出MVP=12~15分；1~2周含硬件/跨端联调=9~11分；超2周重度开发=0~8分。</li>
            <li><strong>竞争空间 (10分)</strong>：切中大厂盲区或软硬/离线隐私独家切口=8~10分；存量红海做差异化单点=5~7分；大厂免费功能已覆盖=0~4分。</li>
            <li><strong>快速验证 (10分)</strong>：48小时内零代码挂闲鱼/发样片即可测出真金白银询单=8~10分；需做出完整版才能测=3~6分。</li>
          </ul>
        </details>
      </div>
    </section>`;
}

function renderMatrix(list) {
  return `
    <section class="desk-panel matrix-panel">
      <div class="panel-head"><h3>候选方向比较</h3><span class="panel-count">按评估分排序 · 分项显示得分 / 满分</span></div>
      <div class="table-wrap" role="region" aria-label="五维评分对照表" tabindex="0">
        <table class="matrix-table">
          <thead><tr><th>排名</th><th>候选方向</th><th>总分</th>${FACTORS.map(([,label]) => `<th>${label}</th>`).join('')}<th>可查证据</th><th>验证状态</th></tr></thead>
          <tbody>${list.map((p,i) => `
          <tr>
            <td class="mono">${String(i+1).padStart(2,'0')}</td>
            <td><button type="button" class="matrix-link" onclick="selectProject(${i})">${esc(shortTitle(p))}<small>${esc(sourceLabel(p))}</small></button></td>
            <td class="matrix-total mono">${scoreText(p)}</td>
            ${factorValues(p).map(x => `<td class="mono">${x.max ? x.score + '/' + x.max : '—'}</td>`).join('')}
            <td class="mono">${evidenceFor(p).filter(s => !s.is_noise && s.verified_wechat !== false).length}</td>
            <td>${esc(stageName(savedReports[p.code]?.stage))}</td>
          </tr>`).join('')}</tbody>
        </table>
      </div>
    </section>`;
}

function evidenceKind(s) {
  if (/导表/.test(s.source_tier + ' ' + s.channel)) return '导入记录';
  if (/AppStore/i.test(s.channel)) return '用户差评';
  if (/B站/.test(s.channel)) return '视频与评论';
  if (/微信/.test(s.channel)) return '公开文章摘要';
  if (/V2EX/i.test(s.channel)) return '社区讨论';
  return '采集记录';
}

function renderLinkedEvidence(p) {
  const evidence = evidenceFor(p);
  const missing = new Set(p.evidence_ids || []).size - evidence.length;
  const active = evidence.filter(s => !s.is_noise && s.verified_wechat !== false);
  const kinds = new Set(active.map(s => channelLabel(s.channel)).filter(Boolean));
  const rows = evidence.map(s => `
    <button type="button" class="evidence-item" onclick="openSnap(${Number(s.id)})">
      <span class="evidence-meta">${escapeHtml(recordIdLabel(s))} · 时间 ${esc(signalPublishedText(s))}${signalTiming(s).tier === 'stale_archive' ? ' (超半年旧帖)' : ''} · ${esc(s.audience_tag || evidenceKind(s))}</span>
      <strong>${esc(s.title)}</strong>
      <small>${[s.author_or_app, s.metric_primary].filter(Boolean).map(esc).join(' · ')}</small>
      <span class="evidence-arrow" aria-hidden="true">↗</span>
    </button>`);
  return `
    <section class="desk-panel evidence-panel">
      <div class="panel-head"><h3>关联市场信号</h3><span class="panel-count">${active.length} 条有效 · ${kinds.size} 个渠道</span></div>
      ${evidence.length ? `
        <div class="evidence-list">${rows.slice(0,3).join('')}</div>
        ${rows.length > 3 ? `<details><summary>查看其余 ${rows.length - 3} 条关联</summary><div class="evidence-list">${rows.slice(3).join('')}</div></details>` : ''}
      ` : '<p class="panel-empty">暂无关联信号记录。</p>'}
    </section>`;
}

function renderValidation(p) {
  const report = savedReports[p.code] || {};
  return `
    <section class="desk-panel validation-panel">
      <div class="panel-head"><h3>48 小时验证</h3><span class="panel-count" id="validationStage">${stageName(report.stage)}</span></div>
      <div class="validation-body">
        <span class="section-kicker">建议动作</span>
        <p>${esc(p.plan_48h) || '暂无验证建议。'}</p>
        <details id="validationRecord">
          <summary>${report.updated ? '查看 / 更新验证记录' : '记录通过条件与实际结果'}</summary>
          <form class="validation-form" onsubmit="saveValidation(event)">
            <label>验证状态<select id="validationStatus">${STAGES.map(([key,label]) => `<option value="${key}" ${report.stage === key ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
            <label>通过条件<textarea id="validationCriterion" rows="2" maxlength="600" placeholder="例如：联系 10 位目标客户，至少 2 位支付定金">${escapeFormValue(report.criterion)}</textarea></label>
            <label>实际结果<textarea id="validationResult" rows="2" maxlength="1200" placeholder="记录触达、询价、付定金人数，以及观察到的阻碍">${escapeFormValue(report.result)}</textarea></label>
            <button class="btn btn-primary" type="submit">保存记录</button>
            <small class="quiet-note">${report.updated ? '上次保存：' + esc(report.updated) : ''}</small>
            <p id="validationMessage" role="status"></p>
          </form>
        </details>
      </div>
    </section>`;
}

function escapeFormValue(value) {
  return String(value ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function saveValidation(event) {
  event.preventDefault();
  const stage = document.getElementById('validationStatus').value;
  const criterion = document.getElementById('validationCriterion').value.trim();
  const result = document.getElementById('validationResult').value.trim();
  const message = document.getElementById('validationMessage');
  if (['pass', 'fail'].includes(stage) && (!criterion || !result)) {
    message.textContent = '请填写通过条件和实际结果，再记录结论。';
    return;
  }
  const time = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short',
  }).format(new Date());
  const next = {...savedReports};
  if (stage === 'planned' && !criterion && !result) delete next[selectedCode];
  else next[selectedCode] = {stage, criterion, result, updated: time};
  try {
    localStorage.setItem(VALIDATION_KEY, JSON.stringify(next));
  } catch {
    message.textContent = '当前浏览器无法保存记录，请保留填写内容。';
    return;
  }
  savedReports = next;
  const watch = document.getElementById('watchList');
  const scroll = watch.scrollLeft;
  watch.innerHTML = renderWatchlist(getAllProjects());
  watch.scrollLeft = scroll;
  document.getElementById('validationStage').textContent = stageName(stage);
  const exists = Boolean(next[selectedCode]);
  event.currentTarget.querySelector('.quiet-note').textContent = exists ? '上次保存：' + time : '';
  document.querySelector('#validationRecord summary').textContent = exists ? '查看 / 更新验证记录' : '记录通过条件与实际结果';
  message.textContent = exists ? '验证记录已保存。' : '已恢复为待验证。';
}


function renderUnfoldedArchive(p) {
  const steps = (p.workflow_steps || []).map((st, i) =>
    `<div class="step-row"><span class="step-no">0${i+1}</span><div>${esc(st)}</div></div>`
  ).join("");
  const comp = p.compounding || {
    tier: "可持续积累",
    snowball: "初期通过轻量服务验证需求，中期沉淀行业模板与自动化流水线转为订阅制工具。",
    skill_gain: "沉淀领域工作流编排与产品工程能力。"
  };
  const b = p.biz_eval || {
    cost: "初期成本 <100元", profit: "毛利率 90%+", time: "MVP 5~7天",
    team: "1~2人", landing: "48h测款 -> 自动化交付 -> 订阅工具", compliance: "遵守平台与数据脱敏规范"
  };
  return `
    <div class="inspector">
      <span class="sec-label">01 / 分阶段推进计划与交付流程</span>
      <div class="card-cell" style="margin-bottom:18px;">
        <div class="cell-v">${steps}</div>
      </div>

      <span class="sec-label">02 / 长期复利壁垒与团队技术沉淀</span>
      <div class="grid-2" style="margin-bottom:18px;">
        <div class="card-cell" style="border-left:2px solid var(--accent);">
          <span class="cell-k" style="color:var(--text);">长期复利与数据壁垒</span>
          <div class="cell-v">${esc(comp.snowball)}</div>
        </div>
        <div class="card-cell" style="border-left:2px solid var(--pos);">
          <span class="cell-k" style="color:var(--text);">对团队成员的技术与业务成长价值</span>
          <div class="cell-v">${esc(comp.skill_gain)}</div>
        </div>
      </div>

      <span class="sec-label">03 / 成本、收益、工期、人数与合规核算</span>
      <div class="grid-3" style="margin-bottom:0;">
        <div class="card-cell"><span class="cell-k">1. 初步资金成本预估</span><div class="cell-v">${esc(b.cost)}</div></div>
        <div class="card-cell"><span class="cell-k">2. 利润预估与多元收入来源</span><div class="cell-v">${esc(b.profit)}</div></div>
        <div class="card-cell"><span class="cell-k">3. 时间成本（研发与回本周期）</span><div class="cell-v">${esc(b.time)}</div></div>
        <div class="card-cell"><span class="cell-k">4. 需要人数与角色配置</span><div class="cell-v">${esc(b.team)}</div></div>
        <div class="card-cell"><span class="cell-k">5. 落地推进路径</span><div class="cell-v">${esc(b.landing)}</div></div>
        <div class="card-cell"><span class="cell-k">6. 国内法律与平台合规边界</span><div class="cell-v">${esc(b.compliance)}</div></div>
      </div>
    </div>
  `;
}


function renderDailyBrief() {
  const b = DATA.daily_brief;
  if (!b || !b.highlights || !b.highlights.length) return "";
  const st = b.stats || {};
  const cards = b.highlights.map((h, i) => `
    <div class="card-cell" style="border-left:3px solid ${i===2 ? 'var(--gold)' : 'var(--accent)'};padding:11px 13px;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;gap:8px;">
        <span class="pill ${i<2 ? 'pill-s' : ''}" style="font-size:11px;">${esc(h.kind)}</span>
        <strong class="mono" style="color:var(--accent);font-size:13px;">${esc(String(h.score))} 分</strong>
      </div>
      <div style="font-weight:600;color:var(--text);font-size:13px;margin-bottom:4px;">${esc(h.title)}</div>
      <div style="font-size:12px;color:var(--text-secondary);line-height:1.48;">${esc(h.reason)}</div>
    </div>
  `).join("");
  return `
    <section class="desk-panel" style="margin-bottom:14px;padding:13px 16px;">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
        <div>
          <strong style="font-size:13.5px;color:var(--text);">今日 Top 3 决策简报</strong>
          <span style="font-size:12px;color:var(--text-muted);margin-left:10px;">主榜精选 ${st.main_board_count || 0} 个 · 技术原料池分流 ${st.raw_pool_count || 0} 个 · 需求×技术碰撞 ${st.cross_matched_count || 0} 个 · 风险门控拦截 ${st.blocked_high_risk_count || 0} 个</span>
        </div>
        <button type="button" class="btn" onclick="switchTab('tab-tech')">查看技术原料池 →</button>
      </div>
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;">${cards}</div>
    </section>
  `;
}

function renderTestingView(list) {
  const active = list.filter(p => ["running", "pass", "fail", "unclear"].includes(savedReports[p.code]?.stage));
  const shown = active.length ? active : list.slice(0, 4);
  const hint = active.length
    ? `当前正在跟进或已出结果的验证项目（共 ${active.length} 个）`
    : "尚未手动标记「验证中」项目，以下默认展示排名前 4 的优先测款队列（点击项目右侧可记录实测状态）";
  const rows = shown.map((p, idx) => {
    const rep = savedReports[p.code] || {};
    const origIdx = list.findIndex(x => x.code === p.code);
    return `
      <div class="card-cell" style="margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:6px;">
          <div>
            <span class="pill pill-s">${esc(stageName(rep.stage))}</span>
            <strong style="margin-left:8px;color:var(--text);font-size:14px;">${esc(heroTitle(p))}</strong>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <span class="mono" style="font-weight:700;color:var(--accent);">${scoreText(p)} 分</span>
            <button type="button" class="btn" onclick="selectProject(${origIdx})">进入记录结果 →</button>
          </div>
        </div>
        <div style="font-size:12.5px;color:var(--text-secondary);margin-bottom:6px;"><strong style="color:var(--text);">48h 测款动作：</strong>${esc(p.plan_48h)}</div>
        ${rep.criterion ? `<div style="font-size:12px;color:var(--text-muted);">通过条件：${esc(rep.criterion)}</div>` : ""}
        ${rep.result ? `<div style="font-size:12px;color:var(--accent);margin-top:3px;">实际结果：${esc(rep.result)}</div>` : ""}
      </div>
    `;
  }).join("");
  return `<section class="desk-panel" style="padding:16px 18px;"><div style="margin-bottom:12px;font-size:12.5px;color:var(--text-secondary);">${hint}</div>${rows}</section>`;
}

/* ---------------------------------------------------------------- 立项深挖 */
let deepDiveCode = '';

const DD_QUOTE_SOURCE = {
  steam_live: '实时抓取',
  offline_reference: '调研快照',
  cache: '上次缓存',
  mixed: '实时 + 快照',
  none: '暂无原话',
};
const DD_REVIEW_SCOPE = {
  steam_purchase: 'Steam 购买评价',
  non_steam_purchase: '非 Steam 购买评价',
};

function deepDiveDirections() {
  return (DATA.project_deep_dives && DATA.project_deep_dives.directions) || [];
}

function hasDeepDive(code) {
  return deepDiveDirections().some(item => item.project_code === code);
}

function openDeepDive(code) {
  deepDiveCode = code;
  switchTab('tab-deep-dive');
  document.getElementById('tab-deep-dive')?.scrollIntoView({block: 'start'});
}

function selectDeepDive(code) {
  deepDiveCode = code;
  renderDeepDive();
}

function ddNumber(value) {
  return Number(value || 0).toLocaleString('zh-CN');
}

function ddQuote(item) {
  if (!item) return '<div class="dd-quote dd-quote-empty">本轮没有抓到对应原话。</div>';
  const source = DD_QUOTE_SOURCE[item.source] || '来源未标注';
  return `
    <figure class="dd-quote">
      <blockquote>${esc(item.text)}</blockquote>
      <figcaption>${esc(item.app || '')} · 游玩 ${ddNumber(item.hours)} 小时 · ${ddNumber(item.votes)} 人赞同 · ${esc(source)}</figcaption>
    </figure>`;
}

function ddBenchmarkRows(list) {
  return list.map(item => `
    <tr>
      <td>
        <a class="dd-link" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.name || String(item.appid))}</a>
        <small>${esc(item.note || '')}</small>
        ${item.stale ? '<small class="dd-stale">本轮接口失败，沿用上次数据</small>' : ''}
      </td>
      <td class="mono">${esc(item.price_text || '—')}</td>
      <td class="mono">${ddNumber(item.dlc_count)}</td>
      <td class="mono">${ddNumber(item.total_reviews)}<small>${esc(DD_REVIEW_SCOPE[item.review_scope] || '')}</small></td>
      <td class="mono">${Number(item.positive_rate || 0).toFixed(1)}%</td>
      <td>${esc(item.business_model || '')}</td>
      <td>${esc(item.takeaway || '')}</td>
    </tr>`).join('');
}

function ddSignalStrip(signals) {
  const channels = (signals.channels || []).map(row => `${esc(row.label)} ${ddNumber(row.count)}`).join(' · ');
  const samples = (signals.samples || []).slice(0, 4).map(row => `
    <li>
      <span class="dd-tag">${esc(row.channel)}</span>
      ${row.url ? `<a class="dd-link" href="${esc(row.url)}" target="_blank" rel="noopener noreferrer">${esc(row.title)}</a>` : esc(row.title)}
      <small>${esc(row.metric || '')}${row.price ? ' · ' + esc(row.price) : ''}</small>
    </li>`).join('');
  return `
    <div class="dd-signals">
      <div class="dd-signals-head">
        <span class="sec-label">站内真实信号</span>
        <span class="panel-count">${ddNumber(signals.total)} 条 · ${channels || '暂无'}</span>
      </div>
      <ul class="dd-signal-list">${samples || '<li>暂无匹配信号</li>'}</ul>
    </div>`;
}

function ddRedlineList(list) {
  return list.map((item, index) => `
    <li>
      <div class="dd-item-head"><span class="mono">${String(index + 1).padStart(2, '0')}</span><strong>${esc(item.title)}</strong></div>
      <p>${esc(item.detail)}</p>
      ${ddQuote(item.evidence)}
    </li>`).join('');
}

function ddPayList(list) {
  return list.map((item, index) => `
    <li>
      <div class="dd-item-head"><span class="mono">${String(index + 1).padStart(2, '0')}</span><strong>${esc(item.title)}</strong></div>
      <p>${esc(item.detail)}</p>
      ${item.price_anchor ? `<div class="dd-anchor"><span>定价锚点</span>${esc(item.price_anchor)}</div>` : ''}
      ${ddQuote(item.evidence)}
    </li>`).join('');
}

function ddRepoRows(list) {
  return list.map(item => `
    <tr>
      <td>
        <a class="dd-link" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.full_name)}</a>
        <small>${esc(item.intent || '')}</small>
      </td>
      <td class="mono">${ddNumber(item.stars)}</td>
      <td class="mono">${Number(item.fork_rate || 0).toFixed(1)}%</td>
      <td>${esc(item.language || '未标注')}</td>
      <td>${esc(item.purpose || item.description || '')}</td>
      <td>${esc(item.takeaway || '—')}</td>
    </tr>`).join('');
}

function ddLedgerRows(list) {
  return list.map(item => `
    <tr>
      <td><span class="pill">${esc(item.stage || '')}</span></td>
      <td>${esc(item.target || '')}</td>
      <td>${esc(item.metric || '')}</td>
      <td><span class="pill ${item.status && item.status !== '待回填' ? 'pill-s' : ''}">${esc(item.status || '待回填')}</span></td>
      <td>${esc(item.current || '—')}</td>
    </tr>`).join('');
}

const DD_JOB_KEY = 'mr_deep_dive_job_v1';
let ddPollTimer = null;

function readDeepDiveJob() {
  try {
    const raw = JSON.parse(localStorage.getItem(DD_JOB_KEY) || 'null');
    if (!raw || typeof raw !== 'object') return null;
    if (Date.now() - Number(raw.startedAt || 0) > 15 * 60 * 1000) return null;
    return raw;
  } catch { return null; }
}

function saveDeepDiveJob(job) {
  try {
    if (!job) localStorage.removeItem(DD_JOB_KEY);
    else localStorage.setItem(DD_JOB_KEY, JSON.stringify(job));
  } catch {}
}

function clearDeepDiveJob() {
  if (ddPollTimer) { clearTimeout(ddPollTimer); ddPollTimer = null; }
  saveDeepDiveJob(null);
  renderDeepDiveJobBanner();
}

function isLocalFileMode() {
  return typeof location !== 'undefined' && location.protocol === 'file:';
}

function renderDeepDiveJobBanner() {
  const host = document.getElementById('ddJobStatus');
  if (!host) return;
  const job = readDeepDiveJob();
  if (!job) {
    host.hidden = true;
    host.innerHTML = '';
    return;
  }
  host.hidden = false;
  const linkUrl = job.runUrl || job.workflowUrl || '';
  const prLink = job.prUrl ? `<a class="dd-link" href="${esc(job.prUrl)}" target="_blank" rel="noopener noreferrer">PR #${esc(String(job.prNumber || ''))}</a>` : '';
  const runLink = linkUrl ? `<a class="dd-link" href="${esc(linkUrl)}" target="_blank" rel="noopener noreferrer">查看云端日志 ↗</a>` : '';
  const reloadBtn = job.done ? `<button type="button" class="btn btn-sm" onclick="location.reload()">刷新页面查看</button>` : '';
  host.innerHTML = `
    <div class="dd-job-banner ${job.error ? 'is-err' : job.done ? 'is-done' : ''}">
      <div class="dd-job-text">
        <span class="pill ${job.done ? 'pill-s' : ''}">${esc(job.badge || '处理中')}</span>
        <strong>${esc(job.label || '立项深挖任务')}</strong>
        <span>${esc(job.statusText || '已派发，等待云端启动…')}</span>
      </div>
      <div class="dd-job-links">
        ${prLink}
        ${runLink}
        ${reloadBtn}
        <button type="button" class="btn btn-sm" onclick="clearDeepDiveJob()">收起</button>
      </div>
    </div>`;
}

function scheduleDeepDivePoll(delayMs) {
  if (ddPollTimer) clearTimeout(ddPollTimer);
  if (isLocalFileMode()) return;
  ddPollTimer = setTimeout(() => { pollDeepDiveStatus(); }, delayMs);
}

async function pollDeepDiveStatus() {
  const job = readDeepDiveJob();
  if (!job || job.done || job.error || isLocalFileMode()) return;
  try {
    const res = await fetch('/api/deep-dive', { headers: { Accept: 'application/json' } });
    if (!res.ok) {
      scheduleDeepDivePoll(20000);
      return;
    }
    const data = await res.json();
    const run = data.latest_run;
    const pr = data.open_pr;
    if (data.workflow_url) job.workflowUrl = data.workflow_url;
    if (pr) {
      job.prNumber = pr.number;
      job.prUrl = pr.html_url;
    }
    const runCreated = run && run.created_at ? Date.parse(run.created_at) : 0;
    const matchedRun = run && (!runCreated || runCreated >= (job.startedAt - 60000));
    if (matchedRun) {
      job.runUrl = run.html_url || job.workflowUrl;
      if (run.status === 'queued' || run.status === 'waiting') {
        job.badge = '排队中';
        job.statusText = '云端流水线已接单，正在等待启动…';
      } else if (run.status === 'in_progress') {
        job.badge = '采集中';
        job.statusText = '正在抓取 Steam / GitHub / 站内信号并生成规则…';
      } else if (run.status === 'completed') {
        if (run.conclusion === 'success') {
          if (pr) {
            job.badge = '合并中';
            job.statusText = '采集与导出已完成，正在等待 CI 绿灯自动合入 main…';
          } else {
            job.badge = '已上线';
            job.statusText = '云端已合入 main，Cloudflare Pages 约 30 秒后生效，可刷新查看。';
            job.done = true;
          }
        } else {
          job.badge = '失败';
          job.statusText = `云端任务结束（${run.conclusion || '异常'}），请打开云端日志排查。`;
          job.error = true;
        }
      }
    }
    saveDeepDiveJob(job);
    renderDeepDiveJobBanner();
    if (!job.done && !job.error) scheduleDeepDivePoll(15000);
  } catch {
    scheduleDeepDivePoll(20000);
  }
}

function projectOptionsHtml(selectedProjectCode) {
  const projects = typeof getAllProjects === 'function' ? getAllProjects() : [];
  const options = ['<option value="">新建独立立项方向（不绑定已有卡片）</option>'];
  for (const p of projects) {
    const label = `${p.code} · ${shortTitle(p)}`;
    const sel = p.code === selectedProjectCode ? ' selected' : '';
    options.push(`<option value="${esc(p.code)}"${sel}>${esc(label)}</option>`);
  }
  return options.join('');
}

function prefillDeepDiveForm(projectCode) {
  const titleEl = document.getElementById('ddFormTitle');
  const concEl = document.getElementById('ddFormConclusion');
  const kwEl = document.getElementById('ddFormKeywords');
  if (!titleEl || !concEl) return;
  if (!projectCode) {
    titleEl.value = '';
    concEl.value = '';
    if (kwEl) kwEl.value = '';
    return;
  }
  const projects = typeof getAllProjects === 'function' ? getAllProjects() : [];
  const p = projects.find(item => item.code === projectCode);
  if (!p) return;
  titleEl.value = shortTitle(p);
  concEl.value = p.plain_what_to_do || BRIEFS[p.code] || RESEARCH_QUESTIONS[p.code] || '';
  if (kwEl && !kwEl.value.trim()) {
    const fallbackKw = cleanText(shortTitle(p)).replace(/[「」·]/g, ' ').trim();
    kwEl.value = fallbackKw;
  }
}

function ensureDeepDiveModal() {
  let modal = document.getElementById('deepDiveModal');
  if (modal) return modal;
  modal = document.createElement('div');
  modal.id = 'deepDiveModal';
  modal.className = 'dd-modal-backdrop';
  modal.hidden = true;
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'ddModalTitle');
  modal.addEventListener('click', ev => {
    if (ev.target === modal) closeDeepDiveModal();
  });
  modal.innerHTML = `
    <div class="dd-modal desk-panel">
      <div class="panel-head">
        <h3 id="ddModalTitle">新建立项深挖</h3>
        <button type="button" class="btn btn-sm" onclick="closeDeepDiveModal()">关闭</button>
      </div>
      <form id="ddCreateForm" class="dd-form" onsubmit="submitDeepDiveForm(event)">
        <p class="dd-form-hint">只需填写方向名称和关注关键词；提交后云端自动补全红线/买单规则、抓取竞品与站内信号并合入看板（约 2~3 分钟）。</p>
        <label class="dd-field">
          <span>关联机会工作台项目（选填）</span>
          <select id="ddFormProject" onchange="prefillDeepDiveForm(this.value)"></select>
        </label>
        <label class="dd-field">
          <span>方向名称 *</span>
          <input id="ddFormTitle" type="text" maxlength="120" required placeholder="例如：桌面陪伴产品 · 独自工作时的低打扰桌面陪伴" />
        </label>
        <label class="dd-field">
          <span>一句话定位 / 想验证的问题</span>
          <textarea id="ddFormConclusion" rows="2" maxlength="400" placeholder="例如：不做重度电子宠物，专注屏幕边缘 Agent 状态提示与自动工作手帐"></textarea>
        </label>
        <label class="dd-field">
          <span>关注关键词 *（逗号分隔，用于捞 GitHub 参考与站内信号）</span>
          <input id="ddFormKeywords" type="text" required placeholder="例如：桌宠, Agent 状态, 番茄钟, 白噪音" />
        </label>
        <label class="dd-field">
          <span>对标 Steam 商店链接或 AppID（选填，非 Steam 方向可留空）</span>
          <textarea id="ddFormSteam" rows="2" placeholder="直接粘贴 Steam 链接或数字 AppID，逗号或换行分隔，如：https://store.steampowered.com/app/2113850/"></textarea>
        </label>
        <div id="ddFormError" class="dd-form-error" hidden></div>
        <div class="dd-form-actions">
          <button type="button" class="btn" onclick="closeDeepDiveModal()">取消</button>
          <button type="submit" id="ddSubmitBtn" class="btn btn-primary">提交并开始深挖</button>
        </div>
      </form>
    </div>`;
  document.body.appendChild(modal);
  return modal;
}

function openDeepDiveModal(projectCode = '') {
  const modal = ensureDeepDiveModal();
  const select = document.getElementById('ddFormProject');
  const errBox = document.getElementById('ddFormError');
  const steamEl = document.getElementById('ddFormSteam');
  const kwEl = document.getElementById('ddFormKeywords');
  if (select) {
    select.innerHTML = projectOptionsHtml(projectCode);
    select.value = projectCode || '';
  }
  if (kwEl) kwEl.value = '';
  if (steamEl) steamEl.value = '';
  prefillDeepDiveForm(projectCode || '');
  if (errBox) {
    if (isLocalFileMode()) {
      errBox.textContent = '当前为本地离线文件模式，请打开线上看板（Cloudflare Pages）后再一键发起云端深挖。';
      errBox.hidden = false;
    } else {
      errBox.textContent = '';
      errBox.hidden = true;
    }
  }
  modal.hidden = false;
  document.getElementById('ddFormTitle')?.focus();
}

function closeDeepDiveModal() {
  const modal = document.getElementById('deepDiveModal');
  if (modal) modal.hidden = true;
}

async function submitDeepDiveForm(event) {
  event.preventDefault();
  const errBox = document.getElementById('ddFormError');
  const btn = document.getElementById('ddSubmitBtn');
  if (isLocalFileMode()) {
    if (errBox) {
      errBox.textContent = '当前为本地离线文件模式，无法调用云端接口，请在线上看板操作。';
      errBox.hidden = false;
    }
    return;
  }
  const payload = {
    action: 'create',
    project_code: (document.getElementById('ddFormProject')?.value || '').trim(),
    title: (document.getElementById('ddFormTitle')?.value || '').trim(),
    conclusion: (document.getElementById('ddFormConclusion')?.value || '').trim(),
    keywords: (document.getElementById('ddFormKeywords')?.value || '').trim(),
    steam_apps: (document.getElementById('ddFormSteam')?.value || '').trim(),
  };
  if (errBox) { errBox.textContent = ''; errBox.hidden = true; }
  if (btn) { btn.disabled = true; btn.textContent = '正在派发…'; }
  try {
    const res = await fetch('/api/deep-dive', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      if (errBox) {
        errBox.textContent = data.error || `派发失败（HTTP ${res.status}）`;
        errBox.hidden = false;
      }
      return;
    }
    saveDeepDiveJob({
      requestId: data.request_id || '',
      action: 'create',
      label: `新建深挖：${payload.title}`,
      badge: '已派发',
      statusText: data.message || '已派发云端深挖任务，预计 2~3 分钟后生效。',
      workflowUrl: data.workflow_url || '',
      startedAt: Date.now(),
      done: false,
      error: false,
    });
    closeDeepDiveModal();
    switchTab('tab-deep-dive');
    renderDeepDiveJobBanner();
    scheduleDeepDivePoll(12000);
  } catch {
    if (errBox) {
      errBox.textContent = '网络请求失败，请检查网络连接后重试。';
      errBox.hidden = false;
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '提交并开始深挖'; }
  }
}

async function triggerDeepDiveRefresh(projectCode) {
  if (isLocalFileMode()) {
    saveDeepDiveJob({
      action: 'refresh',
      label: '刷新立项深挖数据',
      badge: '本地模式',
      statusText: '当前为本地离线文件模式，请在线上看板点击刷新数据。',
      startedAt: Date.now(),
      done: false,
      error: true,
    });
    renderDeepDiveJobBanner();
    return;
  }
  const btn = document.getElementById('ddRefreshBtn');
  if (btn) { btn.disabled = true; btn.textContent = '正在派发…'; }
  try {
    const res = await fetch('/api/deep-dive', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ action: 'refresh', project_code: projectCode || '' }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      saveDeepDiveJob({
        action: 'refresh',
        label: '刷新立项深挖数据',
        badge: '派发失败',
        statusText: data.error || `接口返回 HTTP ${res.status}`,
        startedAt: Date.now(),
        done: false,
        error: true,
      });
      renderDeepDiveJobBanner();
      return;
    }
    saveDeepDiveJob({
      requestId: data.request_id || '',
      action: 'refresh',
      label: projectCode ? `刷新深挖数据（${projectCode}）` : '刷新全部立项深挖数据',
      badge: '已派发',
      statusText: data.message || '已触发最新数据刷新，预计 2~3 分钟后生效。',
      workflowUrl: data.workflow_url || '',
      startedAt: Date.now(),
      done: false,
      error: false,
    });
    renderDeepDiveJobBanner();
    scheduleDeepDivePoll(12000);
  } catch {
    saveDeepDiveJob({
      action: 'refresh',
      label: '刷新立项深挖数据',
      badge: '网络异常',
      statusText: '无法连接到 /api/deep-dive，请稍后重试。',
      startedAt: Date.now(),
      done: false,
      error: true,
    });
    renderDeepDiveJobBanner();
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '刷新数据'; }
  }
}

document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') closeDeepDiveModal();
});

function renderDeepDive() {
  const host = document.getElementById('tab-deep-dive');
  if (!host) return;
  const list = deepDiveDirections();
  if (!list.length) {
    host.innerHTML = `
      <div class="dd-page">
        <div class="dd-bar">
          <div class="dd-pills"></div>
          <div class="dd-actions">
            <button type="button" class="btn btn-primary" onclick="openDeepDiveModal('')">+ 新建立项深挖</button>
          </div>
        </div>
        <div id="ddJobStatus" hidden></div>
        <div class="inspector">尚未生成立项深挖档案。点击右上角「+ 新建立项深挖」即可由云端自动采集并生成。</div>
      </div>`;
    renderDeepDiveJobBanner();
    return;
  }
  if (!list.some(item => item.project_code === deepDiveCode)) deepDiveCode = list[0].project_code;
  const d = list.find(item => item.project_code === deepDiveCode);
  const decisions = d.product_decisions || {};
  const kpis = d.kpis || {};
  host.innerHTML = `
    <div class="dd-page">
      <div class="dd-top">
        <div class="dd-bar">
          <div class="dd-pills" role="group" aria-label="立项方向切换">
            ${list.map(item => `
              <button type="button" class="btn dd-pill" aria-pressed="${item.project_code === deepDiveCode}" onclick="selectDeepDive('${esc(item.project_code)}')">${esc(item.title)}</button>
            `).join('')}
          </div>
          <div class="dd-actions">
            <button type="button" id="ddRefreshBtn" class="btn" onclick="triggerDeepDiveRefresh('${esc(d.project_code)}')">刷新数据</button>
            <button type="button" id="ddNewBtn" class="btn btn-primary" onclick="openDeepDiveModal('')">+ 新建立项深挖</button>
          </div>
        </div>
        <div id="ddJobStatus" hidden></div>
        <div class="research-stats dd-kpis" aria-label="关键数字">
          <div><span>标杆竞品</span><strong>${ddNumber(kpis.benchmark_count)}</strong><small>款 Steam 在售产品</small></div>
          <div><span>买断定价区间</span><strong>${esc(kpis.paid_price_range || '—')}</strong><small>${ddNumber(kpis.paid_count)} 款付费 · ${ddNumber(kpis.free_count)} 款免费</small></div>
          <div><span>采样评价总量</span><strong>${ddNumber(kpis.sampled_reviews)}</strong><small>条公开评价</small></div>
          <div><span>站内真实信号</span><strong>${ddNumber(kpis.local_signal_count)}</strong><small>条已排除目录噪声</small></div>
        </div>
        <p class="dd-conclusion">${esc(d.conclusion || '')}</p>
      </div>

      <section class="desk-panel dd-module" aria-labelledby="ddModule1">
        <div class="panel-head"><h3 id="ddModule1">模块 01 / 标杆竞品与付费矩阵</h3><span class="panel-count">国区实时价格与评价 · 更新于 ${esc(d.updated_at || '')}</span></div>
        <div class="dd-scroll">
          <table class="dd-table">
            <thead><tr><th>产品</th><th>国区定价</th><th>DLC</th><th>评价体量</th><th>好评率</th><th>商业模式</th><th>一句话启发</th></tr></thead>
            <tbody>${ddBenchmarkRows(d.benchmarks || [])}</tbody>
          </table>
        </div>
        ${ddSignalStrip(d.local_signals || {})}
      </section>

      <section class="desk-panel dd-module" aria-labelledby="ddModule2">
        <div class="panel-head"><h3 id="ddModule2">模块 02 / 用户声音拆解</h3><span class="panel-count">左：生死红线 · 右：掏钱买单规律</span></div>
        <div class="dd-split">
          <div>
            <span class="sec-label">5 条生死红线</span>
            <ol class="dd-list">${ddRedlineList(d.death_redlines || [])}</ol>
          </div>
          <div>
            <span class="sec-label">3 条掏钱买单规律</span>
            <ol class="dd-list">${ddPayList(d.willingness_to_pay || [])}</ol>
          </div>
        </div>
      </section>

      <section class="desk-panel dd-module" aria-labelledby="ddModule3">
        <div class="panel-head"><h3 id="ddModule3">模块 03 / 细分技术参考</h3><span class="panel-count">${ddNumber((d.github_refs || []).length)} 个开源仓 · 定向检索自 GitHub</span></div>
        <div class="dd-scroll">
          <table class="dd-table">
            <thead><tr><th>仓库</th><th>Stars</th><th>Fork 率</th><th>语言</th><th>用途</th><th>借鉴点</th></tr></thead>
            <tbody>${ddRepoRows(d.github_refs || [])}</tbody>
          </table>
        </div>
      </section>

      <section class="desk-panel dd-module" aria-labelledby="ddModule4">
        <div class="panel-head"><h3 id="ddModule4">模块 04 / 首版产品取舍与外部测款台账</h3><span class="panel-count">${esc(d.project_code || '')}</span></div>
        <div class="dd-decisions">
          <div class="card-cell"><span class="cell-k">目标用户</span><div class="cell-v">${esc(decisions.target_user || '')}</div></div>
          <div class="card-cell"><span class="cell-k">定价锚点</span><div class="cell-v">${esc(decisions.pricing_anchor || '')}</div></div>
          <div class="card-cell"><span class="cell-k">首版核心组合</span><div class="cell-v"><ul class="dd-bullets">${(decisions.core_wedge || []).map(row => `<li>${esc(row)}</li>`).join('')}</ul></div></div>
        </div>
        <div class="dd-split">
          <div>
            <span class="sec-label">首版聚焦做</span>
            <ul class="dd-bullets">${(decisions.do_list || []).map(row => `<li>${esc(row)}</li>`).join('')}</ul>
          </div>
          <div>
            <span class="sec-label">坚决不做</span>
            <ul class="dd-bullets dd-dont">${(decisions.dont_list || []).map(row => `<li>${esc(row)}</li>`).join('')}</ul>
            <span class="sec-label">性能硬红线</span>
            <ul class="dd-bullets">${(decisions.perf_redlines || []).map(row => `<li>${esc(row)}</li>`).join('')}</ul>
          </div>
        </div>
        <span class="sec-label">外部测款验证台账</span>
        <div class="dd-scroll">
          <table class="dd-table">
            <thead><tr><th>阶段</th><th>目标</th><th>目标指标</th><th>状态</th><th>当前数据</th></tr></thead>
            <tbody>${ddLedgerRows(decisions.validation_ledger || [])}</tbody>
          </table>
        </div>
      </section>

      <p class="dd-foot">数据来源：${esc((d.sources || {}).steam || '')}；${esc((d.sources || {}).github || '')}；${esc((d.sources || {}).signals || '')}。玩家原话标注为“调研快照”的部分来自立项调研时留存的公开评价快照。</p>
    </div>`;
  renderDeepDiveJobBanner();
  const activeJob = readDeepDiveJob();
  if (activeJob && !activeJob.done && !activeJob.error && !ddPollTimer) {
    scheduleDeepDivePoll(5000);
  }
}
