
function buildCollectCmd() {
  const kws = (document.getElementById("cgKw")?.value || "microduck,桌面宠物,标书检查").trim();
  const tgs = [];
  if (document.getElementById("cgXy")?.checked) tgs.push("xianyu");
  if (document.getElementById("cgCm")?.checked) tgs.push("chanmama");
  const tgStr = tgs.length ? tgs.join(",") : "xianyu";
  const out = document.getElementById("cgOut");
  if (out) {
    out.textContent = `python3 scripts/auto_browser_collector.py --collect --targets ${tgStr} --keywords "${kws}" && python3 scripts/sync_github.py`;
  }
}


const SIGNAL_DAY_MS = 86400000;
const MARKET_OFFSET_MS = 8 * 3600000;

function signalTiming(s, now = Date.now()) {
  const legacyDate = !s.source_published_at && s.published_time_source === 'legacy_archive_date';
  const raw = legacyDate ? s.published_at : s.source_published_at;
  const precision = legacyDate ? 'date' : s.published_time_precision;
  const unknown = {tier: 'recent_unverified', hour24: false, order: -Infinity};
  if (!raw || !['date', 'timestamp'].includes(precision)) return unknown;

  const dayOnly = precision === 'date';
  const stamp = Date.parse(dayOnly ? raw + 'T00:00:00Z' : raw);
  const today = Math.floor((now + MARKET_OFFSET_MS) / SIGNAL_DAY_MS);
  const day = Math.floor((stamp + (dayOnly ? 0 : MARKET_OFFSET_MS)) / SIGNAL_DAY_MS);
  const age = today - day;
  if (!Number.isFinite(stamp) || age < 0 || (!dayOnly && stamp > now)) return unknown;

  const tier = age <= 7 ? '7d_hot' : age <= 30 ? '30d_active' :
    age <= 90 ? '90d_recent' : age <= 180 ? '180d_halfyear' : 'stale_archive';
  return {tier, hour24: !dayOnly && now - stamp <= SIGNAL_DAY_MS,
    order: dayOnly ? stamp - MARKET_OFFSET_MS : stamp};
}

function signalPublishedText(s) {
  if (signalTiming(s).tier !== 'recent_unverified') {
    return s.source_published_at || s.published_at + '（归档标记）';
  }
  return s.published_at ? '待核实（旧记录 ' + s.published_at + '）' : '待核实';
}

function freshBadge(tier, pubDate, hour24) {
  const dt = esc(pubDate || "未知");
  if (hour24) return `<span class="fresh-badge fresh-7d">近 24 小时 · ${dt}</span>`;
  if (tier === "7d_hot") return `<span class="fresh-badge fresh-7d">近7天 · ${dt}</span>`;
  if (tier === "30d_active") return `<span class="fresh-badge fresh-30d">近30天 · ${dt}</span>`;
  if (tier === "90d_recent" || tier === "180d_halfyear") return `<span class="fresh-badge fresh-90d">近期 · ${dt}</span>`;
  if (tier === "stale_archive") return `<span class="fresh-badge fresh-stale">历史旧帖 · ${dt}</span>`;
  return `<span class="fresh-badge fresh-90d">${dt}</span>`;
}

function jumpToAudienceSignals(audName) {
  switchTab("tab-signals");
  const audSel = document.getElementById("audSelect");
  const timeSel = document.getElementById("timeSelect");
  const marketSel = document.getElementById("marketSelect");
  SIG_PAGE = 1;
  if (audSel) audSel.value = audName;
  if (timeSel) timeSel.value = "active180";
  if (marketSel) marketSel.value = "all";
  const classification = document.getElementById("classificationSelect");
  if (classification) classification.value = "";
  const signalView = document.querySelector('#recordViews button[data-record-type="signal"]');
  if (signalView) selectRecordView(signalView);
  else filterRows();
}

function renderPersonaAndFreshness() {
  const ps = DATA.persona_stats || {};
  const personas = ps.audience_personas || [];
  const maxTotal = Math.max(1, ...personas.map(p => p.total || 1));
  const showComments = Boolean(DATA.comment_coverage);
  const windows = [
    ['24h', '近 24 小时'],
    ['7d_hot', '近 7 天（其余）'],
    ['30d_active', '8–30 天'],
    ['90d_recent', '31–90 天'],
    ['180d_halfyear', '91–180 天'],
    ['stale_archive', '超过 180 天'],
    ['recent_unverified', '时间待核实'],
  ];
  const distribution = new Map(windows.map(([key]) => [key, {signals: 0, comments: 0}]));
  const now = Date.now();
  for (const record of DATA.signals || []) {
    if (record.is_noise || record.verified_wechat === false) continue;
    const {hour24, tier} = signalTiming(record, now);
    const counts = distribution.get(hour24 ? '24h' : tier);
    counts[record.record_type === 'comment' ? 'comments' : 'signals']++;
  }
  const layers = [['signals', '信号']];
  if (showComments) layers.push(['comments', '已导入评论']);
  const timeCards = layers.map(([kind, title]) => `
    <section class="timeline-layer" aria-labelledby="timeline-${kind}">
      <h3 id="timeline-${kind}">${title}</h3>
      <div class="timeline-grid">
        ${windows.map(([key, label]) => `
          <div class="card-cell" data-window="${key}">
            <span class="cell-k">${label}</span>
            <div class="timeline-count">${distribution.get(key)[kind]} <small>条</small></div>
          </div>
        `).join('')}
      </div>
    </section>
  `).join('');

  const pRows = personas.map((p, idx) => {
    const freshPct = Math.round(((p.fresh_30d || 0) / maxTotal) * 100);
    const oldPct = Math.round((((p.total || 0) - (p.fresh_30d || 0)) / maxTotal) * 100);
    const freshRatio = p.total ? Math.round((p.fresh_30d / p.total) * 100) : 0;
    return `
      <tr>
        <td width="48" class="mono" style="color:var(--text-muted);">${String(idx+1).padStart(2,"0")}</td>
        <td width="220">
          <strong style="color:var(--text);font-size:13.5px;">${esc(p.audience)}</strong>
          <div class="persona-bar-bg">
            <div class="persona-bar-fresh" style="width:${freshPct}%" title="近30天当下信号"></div>
            <div class="persona-bar-old" style="width:${oldPct}%" title="早于30天信号"></div>
          </div>
        </td>
        <td width="165" class="mono">
          <strong style="color:var(--accent);font-size:14px;">${p.fresh_30d} 条近30天</strong>
          <div style="font-size:11.5px;color:var(--text-muted);">总计 ${p.total} 条 · 当下占比 ${freshRatio}%${p.stale_cnt ? ` · 含旧帖 ${p.stale_cnt}` : ""}</div>
        </td>
        <td style="color:var(--text-secondary);">${esc(p.pay_habit)}</td>
        <td width="175" style="color:var(--text);font-weight:500;">${esc(p.price_band)}</td>
        <td width="190" style="color:var(--text-secondary);font-size:12.5px;">${esc(p.channels)}</td>
        <td width="105"><button class="btn" onclick="jumpToAudienceSignals('${esc(p.audience)}')">查看信号 →</button></td>
      </tr>
    `;
  }).join("");

  const layer = ps.signal_layer_breakdown || {};
  const demandCnt = Number(layer.demand || 0);
  const catalogCnt = Number(layer.catalog || 0);
  const contextCnt = Number(layer.context || 0);
  const layerNote = catalogCnt + contextCnt > 0
    ? `画像统计覆盖 ${demandCnt.toLocaleString('zh-CN')} 条动态。已排除静态目录 ${catalogCnt.toLocaleString('zh-CN')} 条、背景资讯 ${contextCnt.toLocaleString('zh-CN')} 条。`
    : `按近 30 天当下信号热度排序`;

  const el = document.getElementById("tab-persona");
  if (!el) return;
  el.innerHTML = `
    <div class="inspector" style="margin-bottom:18px;">
      <div class="ins-head" style="margin-bottom:16px;padding-bottom:12px;">
        <div>
          <span class="sec-label">01 / 按发布时间统计有效记录</span>
          <h2 class="ins-title">时效性分布</h2>
        </div>
      </div>
      <div id="freshnessDistribution">${timeCards}</div>
    </div>

    <div class="inspector">
      <div class="ins-head" style="margin-bottom:14px;padding-bottom:12px;">
        <div>
          <span class="sec-label">02 / 买单人群标签与付费画像统计（${esc(layerNote)}）</span>
          <h2 class="ins-title">目标客群盘子对比：谁在当下最活跃、怎么付钱、去哪获客截流</h2>
        </div>
      </div>
      <div class="table-wrap" style="margin-bottom:0;">
        <table>
          <thead>
            <tr>
              <th>序号</th>
              <th>买单人群画像标签</th>
              <th>当下活跃度 (近30天 / 总量)</th>
              <th>典型付费心理与决策特征</th>
              <th>主力接受定价区间</th>
              <th>核心获客与截流阵地</th>
              <th>下钻明细</th>
            </tr>
          </thead>
          <tbody>${pRows}</tbody>
        </table>
      </div>
    </div>
  `;
}

function recordKey(s) {
  return s.record_type === 'comment'
    ? `comment:${encodeURIComponent(s.channel)}:${encodeURIComponent(s.comment_id || s.id)}`
    : String(s.id);
}

function displayedId(s) {
  return s.display_id ?? s.id;
}

function recordIdLabel(s) {
  const id = displayedId(s);
  const number = /^[SC]\d+$/.test(id) ? id : `#${id}`;
  return `${s.record_type === 'comment' ? '评论 ' : ''}${number}`;
}

const recordIdOrder = new Intl.Collator(undefined, {numeric: true});
const SIG_MAP = Object.create(null);
let commentsByPost = new Map();
let postByComment = new Map();
window.__MARKET_LOADED__ = !(DATA.hosted_assets && DATA.hosted_assets.market);
window.__INST_LOADED__ = !(DATA.hosted_assets && DATA.hosted_assets.institutions);
// 评论载荷可能是单个脚本，也可能是按顺序加载的多个分片（单个分片受托管平台文件体积上限约束）。
const commentChunkAssets = (DATA.hosted_assets && DATA.hosted_assets.comment_chunks) || [];
const commentAsset = (DATA.hosted_assets && DATA.hosted_assets.comments) || "";
const commentSources = commentChunkAssets.length ? commentChunkAssets : (commentAsset ? [commentAsset] : []);
window.__COMMENTS_LOADED__ = !commentSources.length;
let marketPayloadPromise = null;
let instPayloadPromise = null;
let commentsPayloadPromise = null;

function rebuildSignalIndexes() {
  for (const k of Object.keys(SIG_MAP)) delete SIG_MAP[k];
  (DATA.signals || []).forEach(s => { SIG_MAP[recordKey(s)] = s; });
  const indexed = indexSignalComments(DATA.signals || []);
  commentsByPost = indexed.commentsByPost;
  postByComment = indexed.postByComment;
}
rebuildSignalIndexes();

function loadCommentScript(src) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("评论载荷加载失败: " + src));
    document.body.appendChild(script);
  });
}

function ensureCommentsLoaded() {
  if (window.__COMMENTS_LOADED__ || !commentSources.length) return Promise.resolve();
  if (commentsPayloadPromise) return commentsPayloadPromise;
  // 分片必须按顺序加载：每个分片都向 DATA.signals 追加评论，最后一个分片写入 DATA.comment_coverage。
  commentsPayloadPromise = commentSources
    .reduce((chain, src) => chain.then(() => loadCommentScript(src)), Promise.resolve())
    .then(() => {
      window.__COMMENTS_LOADED__ = true;
      rebuildSignalIndexes();
      if (typeof renderSignals === "function") renderSignals();
      const heatEl = document.getElementById("tab-heat");
      if (heatEl && !heatEl.hidden) { heatEl.innerHTML = ""; renderMarketHeat(); }
      const aggEl = document.getElementById("tab-product-aggregation");
      if (aggEl && !aggEl.hidden) { aggEl.innerHTML = ""; renderProductAggregation(); }
    })
    .catch(err => { commentsPayloadPromise = null; console.error("Failed to load comment payload:", err); });
  return commentsPayloadPromise;
}

async function loadHostedPayload(path, retry = false) {
  async function read(src) {
    for (let attempt = 0; ; attempt++) {
      let response;
      try {
        const options = retry ? {cache: attempt ? 'reload' : 'no-cache', signal: AbortSignal.timeout?.(30000)} : {};
        response = await fetch(src, options);
        if (!response.ok) throw new Error("HTTP " + response.status);
        return await response.json();
      } catch (error) {
        // Retry only the missing fragment, never an access denial or rate limit.
        if (!retry || attempt || (response && !response.ok && response.status < 500)) throw error;
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    }
  }
  const manifest = await read(path);
  if (!Array.isArray(manifest.parts)) return manifest;
  const parts = await Promise.all(manifest.parts.map(read));
  return JSON.parse(parts.join(""));
}

function ensureMarketLoaded() {
  if (window.__MARKET_LOADED__ || !DATA.hosted_assets?.market) return Promise.resolve();
  if (marketPayloadPromise) return marketPayloadPromise;
  marketPayloadPromise = loadHostedPayload(DATA.hosted_assets.market)
    .then(payload => {
      const existingComments = (DATA.signals || []).filter(r => r.record_type === "comment");
      if (Array.isArray(payload.signals)) DATA.signals = payload.signals.concat(existingComments);
      if (payload.market_heat) DATA.market_heat = payload.market_heat;
      window.__MARKET_LOADED__ = true;
      rebuildSignalIndexes();
      for (const tid of ["tab-heat", "tab-product-aggregation"]) {
        const el = document.getElementById(tid);
        if (el && el.querySelector(".loading-payload-tip")) el.innerHTML = "";
      }
      renderSignals();
      renderProjects();
      if (!document.getElementById("tab-heat").hidden) renderMarketHeat();
      if (!document.getElementById("tab-product-aggregation").hidden) renderProductAggregation();
      if (commentSources.length && !window.__COMMENTS_LOADED__) {
        setTimeout(() => { ensureCommentsLoaded(); }, 250);
      }
    })
    .catch(err => {
      marketPayloadPromise = null;
      console.error("Failed to load hosted market payload:", err);
    });
  return marketPayloadPromise;
}

function ensureInstitutionsLoaded() {
  if (window.__INST_LOADED__ || !DATA.hosted_assets?.institutions) return Promise.resolve();
  if (instPayloadPromise) return instPayloadPromise;
  instPayloadPromise = loadHostedPayload(DATA.hosted_assets.institutions, true)
    .then(payload => {
      const {institutions, enterprise_directory: directory} = payload;
      const expected = DATA.nav_counts || {};
      if (!institutions || !directory ||
          (expected.enterprise_profiles != null && Object.keys(directory.profiles || {}).length !== expected.enterprise_profiles) ||
          (expected.finance != null && (institutions.financial_reports?.length || 0) !== expected.finance)) {
        throw new Error('企业档案或财报与看板版本不一致');
      }
      DATA.institutions = institutions;
      DATA.enterprise_directory = directory;
      enterpriseDirectoryCache = null;
      window.__INST_LOADED__ = true;
    })
    .catch(err => {
      instPayloadPromise = null;
      throw err;
    });
  return instPayloadPromise;
}


function cleanText(s) {
  if (!s) return '';
  // Strip decorative emojis for a clean, institutional terminal look
  return String(s).replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]/gu, '').replace(/\s+/g, ' ').trim();
}

function esc(s) {
  return escapeHtml(cleanText(s));
}

function escapeHtml(s) {
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function channelLabel(value) {
  const channel = cleanText(value);
  if (/^App\s*Store/i.test(channel)) return 'App Store';
  if (/^(?:B\s*站|Bilibili)/i.test(channel)) return 'B 站';
  if (/^GitHub/i.test(channel)) return 'GitHub';
  if (/^Hacker\s*News/i.test(channel)) return 'Hacker News';
  if (/^V2EX/i.test(channel)) return 'V2EX';
  if (/^(?:小众软件论坛|Appinn Forum)/i.test(channel)) return '小众软件论坛';
  if (/^微信公众号/.test(channel)) return '微信公众号';
  return channel.match(/^(?:小红书|闲鱼|蝉妈妈)/)?.[0] || channel;
}

function getAllProjects() {
  let local = [];
  try { local = JSON.parse(localStorage.getItem('mr_custom_ideas') || '[]'); } catch(e) {}
  const merged = new Map((DATA.projects || []).map(p => [p.code, p]));
  if (Array.isArray(local)) local.forEach(p => { if (p?.code && !merged.has(p.code)) merged.set(p.code, p); });
  const all = [...merged.values()];
  all.sort((a,b) => (b.score || 0) - (a.score || 0));
  return all;
}

function renderDetailCard(p, idx) {
  const steps = (p.workflow_steps || []).map((st, i) =>
    `<div class="step-row"><span class="step-no">0${i+1}</span><div>${esc(st)}</div></div>`
  ).join('');

  const comp = p.compounding || {
    tier: "可持续积累 · 标准化产品资产",
    snowball: "初期通过轻量服务验证需求，中期沉淀行业模板与自动化流水线转为订阅制SaaS。",
    skill_gain: "沉淀领域工作流编排与高转化产品工程能力。"
  };

  const b = p.biz_eval || {
    cost: "初期成本 <100元", profit: "毛利率 90%+", time: "MVP 5~7天",
    team: "1~2人", landing: "48h测款 -> 自动化交付 -> 订阅SaaS", compliance: "遵守平台与数据脱敏规范"
  };

  const chips = (p.evidence_ids || []).map(eid => {
    const s = SIG_MAP[eid];
    if (!s) return '';
    return `<button class="btn" onclick="openSnap(${eid})">证据 ${escapeHtml(recordIdLabel(s))} · ${esc(cleanText(s.author_or_app).slice(0,14))} (${esc(s.metric_primary)})</button>`;
  }).join(' ');

  return `
    <div class="inspector">
      <div class="ins-head">
        <div>
          <div style="display:flex;gap:8px;align-items:center;">
            <span class="pill pill-s">RANK ${String(idx + 1).padStart(2, '0')} · ${esc(comp.tier)}</span>
            <span class="pill">${esc(sourceLabel(p))}</span>
          </div>
          <h2 class="ins-title">${esc(p.title)}</h2>
        </div>
        <div class="ins-score-box">
          <div class="ins-score-big">${scoreText(p)}<span style="font-size:13px;color:var(--text-muted);font-weight:400;"> / 100</span></div>
          <div class="ins-score-sub">${esc(p.score_detail)}</div>
        </div>
      </div>

      <span class="sec-label">01 / 产品定位与一句话定义</span>
      <div class="summary-lead">${esc(p.plain_what_to_do)}</div>

      <div class="grid-2">
        <div class="card-cell">
          <span class="cell-k">运转流程（输入 → 处理 → 产出）</span>
          <div class="cell-v">${steps}</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">目标客群、定价策略与 AI 锐评依据</span>
          <div class="cell-v" style="margin-bottom:10px;"><strong style="color:var(--text);">定价与客群：</strong>${esc(p.who_pays_and_price)}</div>
          <div class="cell-v"><strong style="color:var(--text);">AI 锐评依据：</strong>${esc(p.ai_sharp_review)}</div>
        </div>
      </div>

      <span class="sec-label">02 / 长期复利壁垒与团队技术沉淀</span>
      <div class="grid-2">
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
      <div class="grid-3">
        <div class="card-cell"><span class="cell-k">1. 初步资金成本预估</span><div class="cell-v">${esc(b.cost)}</div></div>
        <div class="card-cell"><span class="cell-k">2. 利润预估与多元收入来源</span><div class="cell-v">${esc(b.profit)}</div></div>
        <div class="card-cell"><span class="cell-k">3. 时间成本（研发与回本周期）</span><div class="cell-v">${esc(b.time)}</div></div>
        <div class="card-cell"><span class="cell-k">4. 需要人数与角色配置</span><div class="cell-v">${esc(b.team)}</div></div>
        <div class="card-cell"><span class="cell-k">5. 三阶段落地推进路径</span><div class="cell-v">${esc(b.landing)}</div></div>
        <div class="card-cell"><span class="cell-k">6. 国内法律与平台合规边界</span><div class="cell-v">${esc(b.compliance)}</div></div>
      </div>

      <span class="sec-label">04 / 48 小时测款方案与关联证据</span>
      <div class="card-cell" style="margin-bottom:12px;">
        <span class="cell-k" style="color:var(--text);">48 小时测款动作</span>
        <div class="cell-v">${esc(p.plan_48h)}</div>
      </div>
      ${chips ? `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;"><span style="font-size:12px;color:var(--text-muted);">点击查看本地免登录证据快照：</span>${chips}</div>` : ''}
    </div>
  `;
}

let SIG_PAGE = 1;
const SIG_PAGE_SIZE = 50;
let FILTERED_SIGS = [];

function channelGroup(raw) {
  const channel = String(raw || '').trim();
  if (/^App\s?Store/.test(channel)) return 'App Store';
  if (/^Hacker\s?News/.test(channel)) return 'Hacker News';
  if (channel === '小众软件') return '小众软件论坛';
  for (const prefix of ['V2EX', 'GitHub', '小众软件论坛', '微信公众号', 'B站', '小红书', '闲鱼', '蝉妈妈']) {
    if (channel.startsWith(prefix)) return prefix;
  }
  return channelLabel(channel);
}

function rotatePlatforms(sorted) {
  // Keep recency within each platform. Exhausted groups simply drop out.
  const groups = new Map();
  for (const row of sorted) {
    const key = channelGroup(row.signal.channel);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  const result = [];
  for (let i = 0; groups.size; i++) {
    for (const [key, rows] of groups) {
      result.push(rows[i]);
      if (i + 1 === rows.length) groups.delete(key);
    }
  }
  return result;
}

function collectionPanel() {
  const run = DATA.collection;
  if (!run?.checked) return '';
  const time = stamp => stamp ? new Date(stamp).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '暂无';
  const delayed = !run.success || Date.now() > Date.parse(run.next_due);
  const state = delayed ? '采集延迟' : run.partial ? '部分来源未完成' :
    (run.new_signals || run.new_comments) ? '已更新' : '本轮无新增';
  const block = (kind, title) => {
    const counts = run[kind] || {};
    const remaining = run.remaining?.[kind] || {};
    const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
    const keys = [...new Set([...Object.keys(remaining), ...Object.keys(counts)])];
    return `<div><strong>${title} · ${total} 条</strong><div class="source-summary">${keys.map(key => {
      const n = counts[key] || 0;
      const gap = remaining[key] || 0;
      const pct = total ? (100*n/total).toFixed(1) : 0;
      return `<span>${esc(key)} <b>${n}</b> · ${pct}%${gap ? ' · 还差 ' + gap : ''}</span>`;
    }).join('')}</div></div>`;
  };
  return `<details class="source-coverage"><summary>${esc(run.day)} · 北京时间 · ${state} · 本轮新增 ${run.new_signals} 条动态、${run.new_comments} 条评论 · 查看各平台占比</summary>
    <p>最近检查 ${time(run.checked)}　市场采集成功 ${time(run.success)}　最近新增 ${time(run.changed)}</p>
    ${run.alerts?.length ? '<p>' + run.alerts.map(esc).join('　') + '</p>' : ''}
    ${block('signals','当日有效新动态')}${block('comments','当日新增评论')}
    <small>按首次入库时间统计。缺口按各平台当日采集目标计算，独立于下方筛选和排序。</small></details>`;
}

function renderSignals() {
  const sigs = DATA.signals || [];
  const allAuds = [...new Set(sigs.map(s => cleanText(s.audience_tag)).filter(Boolean))];
  const allChs = [...new Set(sigs.map(s => channelLabel(s.channel)).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'zh-CN'));
  const coverage = DATA.comment_coverage;
  const comments = coverage ? sigs.filter(s => s.record_type === 'comment') : [];
  const intents = [...new Set(comments.flatMap(s => s.intents || []))].sort();
  const topics = [...new Set(comments.flatMap(s => s.topic_tags || []))].sort();
  const classifications = new Map(sigs.filter(s => s.classification)
    .map(s => [s.classification.category_id, s.classification.category]));
  const classificationOptions = [...classifications].sort((a, b) => a[1].localeCompare(b[1], 'zh-CN'));

  // Comment chunks can finish loading after someone has already started searching.
  const panel = document.getElementById('tab-signals');
  const previous = [...panel.querySelectorAll('.signal-controls input, .signal-controls select')];
  const focused = previous.find(field => field === document.activeElement);
  const recordType = selectedRecordType();
  panel.innerHTML = `
    ${collectionPanel()}
    ${coverage ? `
      <div class="record-views" id="recordViews" role="group" aria-label="按记录类型查看">
        <span>库内总量</span>
        <button type="button" class="btn" data-record-type="" aria-pressed="true" onclick="selectRecordView(this)">全部记录 ${sigs.length.toLocaleString('zh-CN')}</button>
        <button type="button" class="btn" data-record-type="signal" aria-pressed="false" onclick="selectRecordView(this)">信号 ${(sigs.length - comments.length).toLocaleString('zh-CN')}</button>
        <button type="button" class="btn" data-record-type="comment" aria-pressed="false" onclick="selectRecordView(this)">评论 ${comments.length.toLocaleString('zh-CN')}</button>
      </div>` : '<div class="record-views"><span>评论明细请在本地看板查看。</span></div>'}
    <div class="signal-controls" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px;">
      <input id="qInput" style="max-width:260px;" aria-label="搜索编号、渠道、作者、原文或标签，用空格组合多个关键词" placeholder="编号、渠道、作者或关键词，空格分隔" oninput="SIG_PAGE=1;filterRows()">
      <select id="timeSelect" style="max-width:205px;" aria-label="按发布时效筛选" onchange="SIG_PAGE=1;filterRows()">
        <option value="24h">近 24 小时</option>
        <option value="7d" selected>近 7 天</option>
        <option value="30d">近 30 天</option>
        <option value="active180">近 180 天</option>
        <option value="stale_only">超过 180 天</option>
        <option value="unknown">时间待核实</option>
        <option value="all_time">全部时间</option>
      </select>
      ${DATA.consumer_market ? `<select id="marketSelect" aria-label="市场范围" onchange="SIG_PAGE=1;filterRows()">
        <option value="consumer">C 端虚拟产品与服务</option>
        <option value="virtual_product">虚拟产品</option>
        <option value="virtual_service">虚拟服务</option>
        <option value="geek">极客品类</option>
        <option value="all" selected>全部品类</option>
      </select>` : ''}
      ${coverage || DATA.consumer_market ? `<select id="sortSelect" aria-label="排序方式" onchange="SIG_PAGE=1;filterRows()">
        ${DATA.consumer_market ? '<option value="balanced" selected>平台均衡 · 各平台最新优先</option><option value="market">有付费依据优先</option>' : ''}
        <option value="post">发帖时间优先</option>
        ${coverage ? '<option value="comment"' + (DATA.consumer_market ? '' : ' selected') + '>新评时间优先</option>' : ''}
      </select>` : ''}
      <select id="audSelect" style="max-width:215px;" aria-label="按买单人群筛选" onchange="SIG_PAGE=1;filterRows()">
        <option value="" selected>全部买单人群 (${allAuds.length}类)</option>
        ${allAuds.map(a => `<option value="${esc(a)}">${esc(a)}</option>`).join('')}
      </select>
      <select id="chSelect" style="max-width:190px;" aria-label="按渠道筛选" onchange="SIG_PAGE=1;filterRows()">
        <option value="" selected>全部渠道 (${allChs.length}个)</option>
        ${allChs.map(ch => `<option value="${esc(ch)}">${esc(ch)}</option>`).join('')}
      </select>
      ${classificationOptions.length ? `<select id="classificationSelect" aria-label="按用途分类筛选" onchange="SIG_PAGE=1;filterRows()">
        <option value="">全部用途分类</option>
        ${classificationOptions.map(([key, label]) => '<option value="' + esc(key) + '">' + esc(label) + '</option>').join('')}
      </select>` : ''}
      <select id="noiseSelect" style="max-width:120px;" aria-label="按有效性筛选" onchange="SIG_PAGE=1;filterRows()">
        <option value="valid">${coverage ? '有效记录' : '有效信号'}</option>
        ${coverage ? '<option value="demand">独立需求证据</option><option value="review">待核实</option><option value="promotion">推广线索</option>' : ''}
        <option value="wechat_pending">公众号待核实</option>
        <option value="all">含噪音</option>
      </select>
      ${intents.length ? '<select id="commentIntentSelect" aria-label="按评论意图筛选" onchange="SIG_PAGE=1;filterRows()"><option value="">全部评论意图</option>'
        + intents.map(label => '<option value="' + esc(label) + '">' + esc(label) + '</option>').join('') + '</select>' : ''}
      ${topics.length ? '<select id="commentTopicSelect" aria-label="按评论主题筛选" onchange="SIG_PAGE=1;filterRows()"><option value="">全部评论主题</option>'
        + topics.map(label => '<option value="' + esc(label) + '">' + esc(label) + '</option>').join('') + '</select>' : ''}
      <output id="signalCount" aria-live="polite" style="font-size:12.5px;color:var(--text-muted);"></output>
    </div>
    ${coverage?.total ? `<p id="commentCoverage" style="color:var(--text-muted);font-size:12px;">
      画像字段覆盖（${coverage.total} 条评论）${Object.entries(COMMENT_LABEL_NAMES).map(([key, name]) => {
        const n = coverage.counts[key];
        return `${name} ${n}/${coverage.total}（${(100*n/coverage.total).toFixed(1)}%）`;
      }).join(' · ')}
    </p>` : ''}
    <div class="table-wrap" role="region" aria-label="${coverage ? '信号与评论明细' : '信号明细'}" tabindex="0">
      <table>
        <thead><tr><th class="signal-time">展示编号 / 源站发布日</th><th width="185">渠道 / 买单人群画像</th><th width="160">来源对象</th><th>标题与本地保存的正文摘要</th><th width="155">量化指标</th><th width="95">操作</th></tr></thead>
        <tbody id="sigTbody"></tbody>
      </table>
    </div>
    <div id="sigPager" style="display:flex;justify-content:space-between;align-items:center;margin-top:12px;"></div>
  `;
  for (const old of previous) {
    const current = document.getElementById(old.id);
    if (!current || (current.options && ![...current.options].some(o => o.value === old.value))) continue;
    current.value = old.value;
    if (old === focused) {
      current.focus({preventScroll: true});
      if (old.selectionStart != null) current.setSelectionRange(old.selectionStart, old.selectionEnd);
    }
  }
  if (recordType) {
    for (const button of panel.querySelectorAll('#recordViews button')) {
      button.setAttribute('aria-pressed', String(button.dataset.recordType === recordType));
    }
  }
  filterRows();
}

function selectedRecordType() {
  return document.querySelector('#recordViews button[aria-pressed="true"]')?.dataset.recordType || '';
}

function selectRecordView(button) {
  for (const option of button.parentElement.querySelectorAll('button')) {
    option.setAttribute('aria-pressed', String(option === button));
  }
  SIG_PAGE = 1;
  filterRows();
}

function changeSigPage(delta) {
  const totalPages = Math.max(1, Math.ceil(FILTERED_SIGS.length / SIG_PAGE_SIZE));
  SIG_PAGE = Math.max(1, Math.min(totalPages, SIG_PAGE + delta));
  renderSigPage();
  document.getElementById('tab-signals')?.scrollIntoView({block:'start'});
}

function signalExcerpt(value, limit) {
  const text = cleanText(value);
  const characters = [...text];
  return characters.length > limit ? characters.slice(0, limit).join('') + '...' : text;
}

function renderSigPage() {
  const total = FILTERED_SIGS.length;
  const totalPages = Math.max(1, Math.ceil(total / SIG_PAGE_SIZE));
  if (SIG_PAGE > totalPages) SIG_PAGE = totalPages;
  const start = (SIG_PAGE - 1) * SIG_PAGE_SIZE;
  const slice = FILTERED_SIGS.slice(start, start + SIG_PAGE_SIZE);

  const now = Date.now();
  const rowsHtml = slice.map(({signal: s, matchedComment}) => {
    const source = sourceLink(s.source_url);
    const timing = signalTiming(s, now);
    const comments = commentsByPost.get(s) || [];
    let commentTime = '';
    if (matchedComment) {
      const activity = signalTiming(matchedComment, now);
      if (activity.tier !== 'recent_unverified') {
        const label = activity.hour24 ? '近 24 小时有新评论' : '评论时间';
        commentTime = `<small>${label} · ${esc(matchedComment.source_published_at)}</small><br>`;
      }
    }
    const colDate = s.observed_at || s.collected_at || '未知';
    const aud = s.audience_tag || '未分类人群';
    const title = signalExcerpt(s.title, 30);
    const summary = signalExcerpt(s.content, 200);
    const market = MARKET_SEGMENTS[s.market?.segment];
    return `
      <tr class="sig-row">
        <td class="signal-time">
          <b>${escapeHtml(recordIdLabel(s))}</b><br>
          ${freshBadge(timing.tier, signalPublishedText(s), timing.hour24)}<br>
          ${commentTime}
          <small>观测 ${esc(colDate)}</small>
        </td>
        <td>
          <span class="pill" title="${esc(s.channel)}">${esc(channelLabel(s.channel))}</span><br>
          <span class="aud-pill">${s.record_type === 'comment' ? '用户评论' : esc(aud)}</span>
        </td>
        <td><strong style="color:var(--text);font-weight:500;">${esc(s.author_or_app)}</strong><br><small style="color:var(--text-muted)">${esc(s.rating_or_price)}</small></td>
        <td>${s.is_noise ? '<span class="pill" style="color:#f87171;">已过滤噪音</span> ' : ''}${market ? '<span class="pill">' + esc(market) + '</span> ' : ''}<strong style="color:var(--text);font-weight:500;">${esc(title)}</strong><br><span style="color:var(--text-secondary)">${esc(summary)}</span></td>
        <td style="color:var(--text-secondary);">${s.record_type === 'comment'
          ? [s.metric_primary, ...commentLabelLines(s), ...commentTagLines(s)].filter(Boolean).map(esc).join('<br>')
          : esc(s.metric_primary) + '<br><small style="color:var(--text-muted)">' + esc(s.metric_secondary) + '</small>'}</td>
        <td>
          <button class="btn" data-record-key="${recordKey(s)}" onclick="openSnap(this.dataset.recordKey)">${comments.length ? `评论（${comments.length}）` : '本地快照'}</button><br>
          ${source ? `<a class="source-link" href="${esc(source.url)}" target="_blank" rel="noopener noreferrer">${source.label} ↗</a>` : ''}
        </td>
      </tr>
    `;
  }).join('');

  const tbody = document.getElementById('sigTbody');
  if (tbody) tbody.innerHTML = rowsHtml || '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:24px;">无匹配记录</td></tr>';
  const out = document.getElementById('signalCount');
  if (out) {
    const type = selectedRecordType();
    const unit = type === 'comment' ? '条评论' : type === 'signal' || !DATA.comment_coverage ? '条信号' : '行';
    const library = DATA.comment_coverage ? '' : `库内 ${(DATA.signals || []).length.toLocaleString('zh-CN')} 条信号 · `;
    out.textContent = `${library}当前匹配 ${total.toLocaleString('zh-CN')} ${unit} · 第 ${SIG_PAGE}/${totalPages} 页`;
  }
  const pager = document.getElementById('sigPager');
  if (pager) {
    pager.innerHTML = `
      <span style="font-size:12px;color:var(--text-muted);">每页显示 ${SIG_PAGE_SIZE} 条（当前显示第 ${total ? start+1 : 0} ~ ${Math.min(start+SIG_PAGE_SIZE, total)} 条，共 ${total} 条）</span>
      <div style="display:flex;gap:8px;">
        <button class="btn" ${SIG_PAGE<=1 ? 'disabled' : ''} onclick="changeSigPage(-1)">← 上一页</button>
        <button class="btn" ${SIG_PAGE>=totalPages ? 'disabled' : ''} onclick="changeSigPage(1)">下一页 →</button>
      </div>
    `;
  }
}

function renderSubmitTab() {
  document.getElementById('tab-submit').innerHTML = `
    <div class="inspector">
      <div class="ins-head">
        <div>
          <span class="sec-label">内部人脉与新商机提报通道</span>
          <h2 class="ins-title">录入新方向并生成初步评估</h2>
        </div>
      </div>
      <div class="grid-2">
        <div><label class="field-lbl">1. 新项目方向名称 *</label><input id="fTitle" placeholder="例如：跨境独立站 TikTok 达人寄样自动催片工具"></div>
        <div><label class="field-lbl">2. 提报人 / 人脉来源 *</label><input id="fProposer" placeholder="例如：王总（深圳跨境卖家圈人脉）"></div>
        <div style="grid-column:span 2;"><label class="field-lbl">3. 产品一句话定义（输入什么 → 处理什么 → 产出什么）*</label><input id="fWhat" placeholder="例如：输入达人寄样单号，签收满3天自动发多语种消息催达人交挂车视频"></div>
        <div><label class="field-lbl">4. 目标客户与收费模式 *</label><input id="fBuyer" placeholder="例如：日寄样20+单的TK中小卖家，199元/月"></div>
        <div><label class="field-lbl">5. 首批客户获客渠道 *</label><input id="fChannel" placeholder="例如：深圳卖家微信群 + 小红书评论区截流"></div>
        <div><label class="field-lbl">6. 真实痛点与付费证据 *</label><input id="fEvidence" placeholder="例如：3家熟人卖家每月被白嫖样品亏上万，愿预付定金"></div>
        <div style="display:flex;gap:10px;">
          <div style="flex:1;"><label class="field-lbl">预计 MVP 工期</label><select id="fDays"><option value="5">3~7 天内</option><option value="12">1~2 周</option><option value="25">2 周以上</option></select></div>
          <div style="flex:1;"><label class="field-lbl">付费确定性</label><select id="fPaid"><option value="0">尚未确认付费</option><option value="1">已确认愿付定金或已付费</option></select></div>
        </div>
      </div>
      <div style="display:flex;gap:12px;align-items:center;">
        <button class="btn btn-primary" onclick="submitNewIdea()">计算评分并加入立项矩阵</button>
        <span id="submitMsg" style="color:var(--pos);font-size:13px;"></span>
      </div>
      <div id="cliBox" style="display:none;margin-top:16px;" class="card-cell">
        <span class="cell-k">永久同步至团队 GitHub 仓库的终端命令：</span>
        <code id="cliCmd" style="display:block;padding:10px;white-space:pre-wrap;word-break:break-all;"></code>
      </div>
    </div>
  `;
}

function submitNewIdea() {
  const title = document.getElementById('fTitle').value.trim();
  const proposer = document.getElementById('fProposer').value.trim() || '团队成员';
  const what = document.getElementById('fWhat').value.trim();
  const buyer = document.getElementById('fBuyer').value.trim() || '待定定价';
  const channel = document.getElementById('fChannel').value.trim() || '人脉私域';
  const evidence = document.getElementById('fEvidence').value.trim() || '人脉一线反馈';
  const days = parseInt(document.getElementById('fDays').value, 10);
  const paid = document.getElementById('fPaid').value === '1';
  if (!title || !what) { alert('请填写方向名称与产品定义'); return; }

  const sPay = paid ? 36 : 24;
  const sAcq = /(群|人脉|老客|小红书|闲鱼|评论)/.test(channel) ? 22 : 16;
  const sDel = days <= 7 ? 14 : (days <= 14 ? 11 : 7);
  const sComp = 8;
  const sVal = paid ? 9 : 6;
  const total = sPay + sAcq + sDel + sComp + sVal;

  const newObj = {
    code: 'TEAM-' + Date.now().toString().slice(-4),
    category_tag: `团队人脉提报 · ${proposer}`,
    title: `【人脉提报】${title}`,
    score: total,
    score_detail: `付费意愿 ${sPay}/40 · 获客截流 ${sAcq}/25 · 研发交付 ${sDel}/15 · 竞争缝隙 ${sComp}/10 · 48h测款 ${sVal}/10`,
    plain_what_to_do: what,
    workflow_steps: [`输入与痛点：${evidence}`, `处理逻辑：${days}天内基于现有脚本搭建最小闭环`, `交付变现：通过 ${channel} 按 ${buyer} 收款`],
    who_pays_and_price: buyer,
    ai_sharp_review: paid ? '人脉痛点明确且有付费意愿，重点验证能否从单点熟人复制至公域标准品。' : '当前仅口头意向，必须先收定金验证真伪。',
    plan_48h: `48小时内由 ${proposer} 向客户发去半自动样品 Demo 并收取 99~299 元测试定金。`,
    compounding: { tier: "垂直工具沉淀", snowball: "从熟人定制切入，提炼通用行业规则后转为按月订阅制工具。", skill_gain: "沉淀垂直行业工作流与自动化交付能力。" },
    biz_eval: { cost: "初期成本 <100元", profit: `按 ${buyer} 测算，毛利率 90%+`, time: `MVP ${days} 天`, team: "1.5人", landing: "熟人首单验证 -> 半自动脚本 -> 标准化SaaS", compliance: "注意数据脱敏与平台合规" },
    evidence_ids: []
  };

  let local = [];
  try { local = JSON.parse(localStorage.getItem('mr_custom_ideas') || '[]'); } catch(e) {}
  if (!Array.isArray(local)) local = [];
  local.unshift(newObj);
  try {
    localStorage.setItem('mr_custom_ideas', JSON.stringify(local));
  } catch {
    document.getElementById('submitMsg').textContent = '当前浏览器无法保存，请保留填写内容。';
    return;
  }
  selectedCode = newObj.code;
  workMode = 'focus';
  renderProjects();
  renderPersonaAndFreshness();
  document.getElementById('submitMsg').innerText = `已生成规则评分（${total}/100），方向已加到本机工作台。`;
  document.getElementById('cliBox').style.display = 'block';
  document.getElementById('cliCmd').innerText =
    `python3 scripts/radar_cli.py submit-idea --title "${title}" --proposer "${proposer}" --what "${what}" --buyer "${buyer}" --evidence "${evidence}" --channel "${channel}" --mvp-days ${days}` + (paid ? '' : ' --unpaid') + ` && python3 scripts/sync_github.py`;
}

function renderWhitepaper() {
  const wp = DATA.whitepaper || {};
  const chHtml = (wp.channels || []).map(c => `
    <div class="card-cell" style="margin-bottom:12px;">
      <div style="display:flex;justify-content:space-between;margin-bottom:6px;">
        <strong style="color:var(--text);">${esc(c.name)}</strong>
        <span class="pill">${esc(c.type)}</span>
      </div>
      <div class="cell-v" style="margin-bottom:4px;"><strong style="color:var(--text-secondary);">采集量：</strong>${esc(c.count_info)}</div>
      <div class="cell-v" style="margin-bottom:4px;"><strong style="color:var(--text-secondary);">实现机制：</strong>${esc(c.how_it_works)}</div>
      <div class="cell-v" style="margin-bottom:4px;"><strong style="color:var(--text-secondary);">边界限制：</strong>${esc(c.limitations)}</div>
      <div class="cell-v"><strong style="color:var(--text-secondary);">扩展方式：</strong><code>${esc(c.how_to_extend)}</code></div>
    </div>
  `).join('');

  const guideHtml = (wp.csv_guides || []).map(g => `
    <div class="card-cell" style="margin-bottom:12px;">
      <span class="cell-k" style="color:var(--text);">${esc(g.platform)}</span>
      ${(g.steps || []).map(st => `<div class="cell-v" style="margin-bottom:4px;">${esc(st)}</div>`).join('')}
    </div>
  `).join('');

  document.getElementById('tab-whitepaper').innerHTML = `
    <div class="inspector" style="margin-bottom:18px;">
      <div class="ins-head" style="margin-bottom:14px;padding-bottom:12px;">
        <div>
          <span class="sec-label">团队成员通用采集入口（兼容 macOS / Windows / Linux）</span>
          <h2 class="ins-title">其他成员如何在自己电脑上抓数据并安全合入团队总库</h2>
        </div>
        <span class="pill pill-s">自动去重合并 · 互不覆盖</span>
      </div>
      <div class="grid-3" style="margin-bottom:16px;">
        <div class="card-cell">
          <span class="cell-k">方式一：零命令双击启动（推荐运营/市场同事）</span>
          <div class="cell-v">克隆仓库后，Mac 用户直接双击根目录 <code>Mac一键采集向导.command</code>，Windows 用户双击 <code>Windows一键采集向导.bat</code>，按数字菜单 [1]~[5] 输入关键词即可完成扫码、抓包与合并上传。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">方式二：修改共享词库 (config/watch_keywords.json)</span>
          <div class="cell-v">无需改 Python 代码，任何成员直接在 <code>config/watch_keywords.json</code> 中添加要长期监控的赛道词，所有采集脚本自动读取。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">多人数据防覆盖保障</span>
          <div class="cell-v">各自扫码的 Cookie 仅保存在本机 <code>.browser_profile/</code>（不上传 Git）。执行 <code>sync_github.py</code> 时会先自动拉取远端最新信号做无损并集合并，不会冲掉队友抓的数据。</div>
        </div>
      </div>
      <div class="card-cell">
        <span class="cell-k" style="color:var(--text);">交互式采集命令生成器（勾选平台并输入你想调研的词，复制到仓库终端运行即可抓取并同步全队）</span>
        <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:10px 0;">
          <input id="cgKw" style="max-width:380px;" value="microduck,桌面宠物,装修报价单审核" oninput="buildCollectCmd()" placeholder="多个关键词用逗号隔开">
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:12.5px;width:auto;"><input type="checkbox" id="cgXy" checked onchange="buildCollectCmd()" style="width:auto;"> 闲鱼在售价格与想要数</label>
          <span style="font-size:11.5px;color:#fca5a5;">(注：小红书反AI浏览风控极严，已默认熔断登录态自动抓取以保护个人账号)</span>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:12.5px;width:auto;"><input type="checkbox" id="cgCm" onchange="buildCollectCmd()" style="width:auto;"> 蝉妈妈抖音榜</label>
        </div>
        <div style="font-size:11.5px;color:var(--text-muted);margin-bottom:6px;">首次运行前先执行一次 <code>python3 scripts/auto_browser_collector.py --login</code> 扫码保存你自己的登录态：</div>
        <code id="cgOut" style="display:block;padding:10px;white-space:pre-wrap;word-break:break-all;">python3 scripts/auto_browser_collector.py --collect --targets xianyu --keywords "microduck,桌面宠物,装修报价单审核" && python3 scripts/sync_github.py</code>
      </div>
    </div>
    <div class="inspector">
      <span class="sec-label">数据采集透明说明</span>
      ${chHtml}
      <span class="sec-label" style="margin-top:24px;">外部平台自动化抓包与导表操作指南</span>
      ${guideHtml}
    </div>
  `;
}

function renderRoadmapAndArchive() {
  const wp = DATA.whitepaper || {};
  const archives = DATA.archives || [];
  const archiveRows = archives.map(a => `
    <tr><td class="mono">${esc(a.date)}</td><td class="mono">${esc(String(a.total_signals ?? '—'))}</td><td class="mono">${esc(String(a.valid_signals ?? '—'))}</td><td class="mono">${esc(String(a.noise_signals ?? '—'))}</td></tr>
  `).join('');
  const rmHtml = (wp.roadmap || []).map(r => `
    <div class="card-cell" style="margin-bottom:12px;">
      <div style="display:flex;justify-content:space-between;margin-bottom:6px;">
        <strong style="color:var(--text);">${esc(r.phase)} — ${esc(r.title)}</strong>
        <span class="pill">${esc(r.owner)}</span>
      </div>
      <div class="cell-v" style="white-space:pre-line;">${esc(r.details)}</div>
    </div>
  `).join('');

  const oldHtml = (DATA.existing_ideas || []).map(o => `
    <div class="card-cell" style="margin-bottom:12px;">
      <strong style="color:var(--text);display:block;margin-bottom:6px;">${esc(o.name)}</strong>
      <div class="cell-v" style="margin-bottom:4px;"><strong>原设想：</strong>${esc(o.original_plan)}</div>
      <div class="cell-v" style="margin-bottom:4px;"><strong>受阻原因：</strong>${esc(o.blocker)}</div>
      <div class="cell-v" style="margin-bottom:4px;"><strong>AI 锐评：</strong>${esc(o.ai_review)}</div>
      <div class="cell-v"><strong>改造方向：</strong>${esc(o.pivot_to)}</div>
    </div>
  `).join('');


  const strategyBlueprint = `
    <div class="blueprint-hero">
      <div class="research-kicker"><span></span> 团队战略共识 · 基于 1,300+ 条真实市场交易与痛点信号</div>
      <h2>轻资产跑通自动化现金流，集中技术火力打穿「AI 灵魂宠物」软硬一体主线</h2>
      <p>没有外部资金与资源背书的技术团队，最忌讳走两个极端：一是长期接零散低价定制沦为外包作坊，没有复用资产；二是一上来重投入开模或做超长周期大项目，未见营收先耗尽心气。我们的路径非常清晰——<strong>短期用 1~2 周能闭环的自动化工具跑通正向现金流，覆盖算力与硬件研发开销；中长期将团队最擅长的 AI Agent、强化学习与多模态能力沉淀进同一套「灵魂大脑」，从 Steam 桌面陪伴游戏一路打通到具身桌面机器人。</strong></p>
    </div>

    <div class="inspector" style="margin-bottom:18px;">
      <span class="sec-label">第一条线 · 短期现金流抓手（第 1 ~ 4 周：先收款、自动化交付、零账期）</span>
      <div class="summary-lead" style="margin-bottom:14px;">
        目标：不做需要求着客户付尾款的重度定制，从已验证有高频付费意愿的切口里选 1~2 把快刀，两周内跑通首笔公域陌生人订单，建立稳定的日常现金流。
      </div>
      <div class="grid-3" style="margin-bottom:0;">
        <div class="card-cell">
          <span class="cell-k" style="color:var(--text);">候选抓手 A · 免 Claude 知识动画生成工坊</span>
          <div class="cell-v">B 站相关教程近万收藏（收藏率超 11%），大量老师与创作者卡在海外账号封禁与环境报错。用预置 Remotion 组件模板 + DeepSeek-V4.1-Flash（单条成本不到 1 分钱），从闲鱼 49 元代做平滑演进至 69 元/月在线工具。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k" style="color:var(--text);">候选抓手 B · 2 张图带货裂变与违禁词清洗台</span>
          <div class="cell-v">切入抖音/小红书图文带货日销破十万但美工软件频繁扣费报错、达人极怕违禁词封号的刚需。导入 1 张原图 10 秒生成 20 套过审痛点主图，按 39.9 元/月或 168 元/年订阅变现。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k" style="color:var(--text);">候选抓手 C · 现有代码直接变现（LawFlow / 规划表）</span>
          <div class="cell-v">将现有 LawFlow 接上动态人物关系图，向急需案源的青年律师提供判决书转 60 秒图解获客视频（99元体验/299元包月）；将教材规划代码转为闲鱼 19.9 元考研精确到页打卡 PDF 自动发货（闲鱼同类链接超 700~5000 人想要）。</div>
        </div>
      </div>
    </div>

    <div class="inspector" style="margin-bottom:18px;">
      <span class="sec-label">第二条线 · 长期高壁垒主线（「AI 灵魂宠物」软硬一体三阶跃迁）</span>
      <div class="summary-lead" style="margin-bottom:14px;">
        为什么这是能做出长期复利与高天花板的主战场？数据同时指明了两个信号：软件侧，Steam 桌面底部挂机桌宠免国内版号、全球美金结算，同类桌宠插件近 30 天下载达 47 万次；硬件侧，开源双足小鸭子 Microduck 闲鱼代购标价 ¥2,888 且缺货仍有 576 人想要，国内 DIY 成本虽降至 1,500 元内，但全网复刻者普遍卡在「仿真迁真机步态崩坏（486赞痛点）+ 没有交互灵魂」。<strong>纯游戏小团队造不出强化学习双足真机，华强北硬件厂写不出有记忆温度的 AI 灵魂大脑——把这两端打通，就是别人抄不走的壁垒。</strong>
      </div>
      <div class="stage-track">
        <div class="stage-card blue">
          <span class="stage-kicker">STAGE 01 · 第 1 ~ 2 个月（纯软破局与攒粉）</span>
          <h4>Steam 桌面挂机游戏《AI 灵魂桌宠》</h4>
          <p>零硬件库存起步。复用大肥鱼设定与 DeepSeek-V4.1-Flash 状态机，用 Godot 做驻留屏幕底部的透明陪伴小鸭子（感知工作状态暖心护短与蠢萌互动、换装养成）。交 100 美元押金免版号上架 Steam 全球收买断美金（$3.99 + 外观 DLC），快速跑通收入并沉淀数万名喜欢这只小鸭子的核心玩家社群。</p>
        </div>
        <div class="stage-card">
          <span class="stage-kicker">STAGE 02 · 第 2 ~ 5 个月（高毛利固件与高校采购）</span>
          <h4>Microduck「灵魂大脑」固件与高校实训箱</h4>
          <p>不开重资产模具，采购 1,500 元散件攻克「廉价舵机 Sim2Real 一键校准 + 多模态语音情绪动作联动」。向全网上万名手搓复刻玩家售卖 199~399 元免配置烧录镜像与中控台；同时对接全国高职与高校新建具身智能实训室需求，售卖 3,980~6,800 元/套的图形化 RL 训练与交互教学箱。</p>
        </div>
        <div class="stage-card gold">
          <span class="stage-kicker">STAGE 03 · 半年以上（软硬记忆互通与系统授权）</span>
          <h4>屏幕宠物一键同步实体躯壳 · 具身伴侣 OS</h4>
          <p>打通杀手级体验：玩家在电脑 Steam 桌面上养熟、拥有专属记忆和口头禅的那只电子小鸭子，可一键导出记忆档案灌入桌上的实体双足小鸭子中走到现实陪伴。最终沉淀跨构型的《桌面具身伴侣 SDK》，向 AI 玩具与硬件厂商按台收取软件 License 授权费或开启融资。</p>
        </div>
      </div>

      <span class="sec-label">团队协同与执行原则</span>
      <div class="grid-3" style="margin-bottom:0;">
        <div class="card-cell"><span class="cell-k">1. 工具链拉齐（10倍研发效率）</span><div class="cell-v">全员统一使用 <code>Codex CLI + DeepSeek Harness</code>（主力模型 <code>DeepSeek-V4.1-Flash</code>），共享仓库 Skill 与规则模板，把精力聚焦在核心体验而非重复脚手架上。</div></div>
        <div class="card-cell"><span class="cell-k">2. 真实信号与 48h 付款验证</span><div class="cell-v">拒绝闭门争论。新想法先通过 Market Radar 核查真实差评与闲鱼想要数，再用 48 小时样片/商品卡测试陌生买家是否真掏定金，成则扩投，不成则果断止损。</div></div>
        <div class="card-cell"><span class="cell-k">3. 代码与数据资产处处复用</span><div class="cell-v">无论是知识动画的分镜引擎，还是桌面挂机游戏与实体机器人的宠物性格记忆引擎，每一行代码都围绕长期可复用的核心资产构建，让团队成员与产品壁垒同步成长。</div></div>
      </div>
    </div>
  `;

  document.getElementById('tab-roadmap').innerHTML = strategyBlueprint + `
    <section class="desk-panel matrix-panel archive-panel">
      <div class="panel-head"><h3>数据批次归档</h3><span class="panel-count">${archives.length} 期</span></div>
      ${archives.length ? `<div class="table-wrap" role="region" aria-label="历史批次明细" tabindex="0">
        <table><thead><tr><th>日期</th><th>采集总数</th><th>有效信号</th><th>已过滤</th></tr></thead><tbody>${archiveRows}</tbody></table>
      </div>` : '<p class="panel-empty">暂无采集批次归档。</p>'}
    </section>
    <div class="inspector">
      <div class="roadmap-title"><span class="sec-label">团队发展规划与迭代 Roadmap</span><a href="https://github.com/donghyq/market-radar/issues/2" target="_blank" rel="noopener noreferrer" class="btn">查看 GitHub Issue #2 ↗</a></div>
      ${rmHtml}
      <span class="sec-label" style="margin-top:24px;">团队早期 4 个既有想法的复盘归档</span>
      ${oldHtml}
    </div>
  `;
}

function sourceLink(value) {
  try {
    const url = new URL(value);
    if (!['http:', 'https:'].includes(url.protocol)) return null;
    const home = url.pathname === '/' && !url.search && !url.hash;
    const listing = url.hostname === 'apps.apple.com';
    return {url: url.href, label: home ? '平台首页' : listing ? '应用商店页面' : '来源链接',
      hint: ''};
  } catch { return null; }
}

function postKey(value) {
  const source = sourceLink(value);
  if (!source) return '';
  const url = new URL(source.url);
  if (/^(?:(?:www|m)\.)?bilibili\.com$/.test(url.hostname)) {
    const video = url.pathname.match(/^\/video\/(BV[A-Za-z0-9]+|av\d+)\/?$/);
    if (video) return 'bilibili:' + video[1];
  }
  if (/^(?:www\.)?xiaohongshu\.com$/.test(url.hostname)) {
    const note = url.pathname.match(/^\/(?:explore|discovery\/item)\/([\da-f]{24})\/?$/i);
    if (note) return 'xiaohongshu:' + note[1].toLowerCase();
  }
  if (url.hostname === 'apps.apple.com') {
    const app = url.pathname.match(/\/id(\d+)\/?$/);
    if (app) return 'appstore:' + app[1];
  }
  if (/(^|\.)v2ex\.com$/.test(url.hostname)) {
    const topic = url.pathname.match(/^\/t\/(\d+)\/?$/);
    if (topic) return 'v2ex:' + topic[1];
  }
  if (/^(?:www\.)?github\.com$/.test(url.hostname)) {
    const issue = url.pathname.match(/^\/([\w.-]+\/[\w.-]+)\/issues\/([1-9]\d*)\/?$/i);
    if (issue) return 'github-issue:' + issue[1].toLowerCase() + '/' + issue[2];
  }
  return url.pathname === '/' ? '' : url.href;
}

function indexSignalComments(signals) {
  const posts = new Map();
  const commentsByPost = new Map();
  const postByComment = new Map();
  for (const post of signals) {
    if (post.record_type === 'comment' || /^(?:B站评论区痛点|AppStore中国区差评)/.test(post.channel)) continue;
    const key = postKey(post.source_url);
    if (!key) continue;
    const previous = posts.get(key);
    if (previous && /^(bilibili|v2ex|github-issue):/.test(key)) {
      if (post.id < previous.id) posts.set(key, post);
    } else {
      posts.set(key, posts.has(key) ? null : post);
    }
  }
  for (const comment of signals) {
    if (comment.record_type !== 'comment') continue;
    const post = posts.get(postKey(comment.parent_url));
    if (!post) continue;
    postByComment.set(comment, post);
    if (!commentsByPost.has(post)) commentsByPost.set(post, []);
    commentsByPost.get(post).push(comment);
  }
  return {commentsByPost, postByComment};
}

function evidenceLink(source, caption) {
  const link = document.createElement('a');
  link.href = source.url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = caption + ' ↗';
  return link;
}

const COMMENT_LABEL_NAMES = {age: '年龄段', ip_location: 'IP 属地', occupation: '职业', interests: '喜好'};
const EVIDENCE_STATUS_NAMES = {eligible: '可计入独立需求证据', context: '背景线索',
  promotional: '推广线索', unverified: '待核实', noise: '噪音'};
const MARKET_SEGMENTS = {virtual_product: '虚拟产品', virtual_service: '虚拟服务', geek: '极客品类'};
const MARKET_ROLES = {listing: '平台目录', seller: '商家发布', buyer_request: '买家求助', buyer_feedback: '买家反馈'};
const MARKET_FACTS = {asking_price: '公开标价', budget: '买家预算', paid_price: '买家自述实付', paid_report: '买家自述付费',
  delivery: '交付物', turnaround: '交付时间', revisions: '修改次数', refund: '退款原因'};

function marketLabelLines(market) {
  if (!market?.segment) return [];
  return [MARKET_ROLES[market.role], ...Object.entries(market.facts || {}).map(
    ([key, value]) => MARKET_FACTS[key] + ' ' + value)].filter(Boolean);
}

function evidenceAssessment(s) {
  const status = EVIDENCE_STATUS_NAMES[s.evidence_status];
  const reasons = (s.matches || []).map(({rule_id, quote}) => rule_id + '「' + quote + '」');
  return [status && `证据判定：${status}（规则 ${s.rule_version}）`, ...marketLabelLines(s.market), ...reasons]
    .filter(Boolean).join('\n');
}

function commentTagLines(s, includeSource = false) {
  if (!s.profile_tags) return [];
  return Object.entries(COMMENT_LABEL_NAMES).map(([key, name]) => {
    const tag = s.profile_tags[key];
    const evidence = includeSource && tag.source ? `（${tag.source}${tag.quote ? ' · ' + tag.quote : ''}）` : '';
    return `${name}：${tag.value}${evidence}`;
  });
}

function commentLabelLines(s) {
  const lines = [];
  if (s.intents?.length) lines.push('意图：' + s.intents.join('、'));
  if (s.topic_tags?.length) lines.push('主题：' + s.topic_tags.join('、'));
  return lines;
}

function renderSnapshotComments(list, comments, mode) {
  const now = Date.now();
  const ordered = comments.map(comment => ({
    comment,
    time: signalTiming(comment, now).order,
    labels: Number(Boolean(comment.intents?.length)) + Number(Boolean(comment.topic_tags?.length)),
    length: mode === 'length' ? [...(comment.content || '').replace(/\s/g, '')].length : 0,
  }));
  ordered.sort((a, b) => (mode === 'labels' ? b.labels - a.labels : b.length - a.length)
    || b.time - a.time || recordIdOrder.compare(b.comment.id, a.comment.id));
  const rows = document.createDocumentFragment();
  for (const {comment} of ordered) {
    const article = document.createElement('article');
    const meta = document.createElement('strong');
    meta.textContent = [recordIdLabel(comment), signalPublishedText(comment), comment.author_or_app,
      comment.metric_primary].filter(Boolean).join(' · ');
    const content = document.createElement('div');
    content.textContent = [comment.content, evidenceAssessment(comment), `态度：${comment.stance}`,
      ...commentLabelLines(comment), ...commentTagLines(comment, true)].filter(Boolean).join('\n');
    article.append(meta, content);
    const source = sourceLink(comment.source_url);
    if (source && source.url !== sourceLink(comment.parent_url)?.url) {
      article.append(evidenceLink(source, '查看原评论'));
    }
    const profile = sourceLink(comment.author_profile_url);
    if (profile) {
      if (article.lastElementChild?.tagName === 'A') article.append(' · ');
      article.append(evidenceLink(profile, '用户主页'));
    }
    rows.append(article);
  }
  list.replaceChildren(rows);
  list.scrollTop = 0;
}

function openSnap(key) {
  const s = SIG_MAP[key];
  if (!s) return;
  const isComment = s.record_type === 'comment';
  const label = isComment ? recordIdLabel(s) : `证据 ${recordIdLabel(s)}`;
  document.getElementById('mTitle').textContent = `${label} — ${cleanText(s.title)}`;
  const timeLabel = isComment ? '评论时间' : s.published_time_source === 'legacy_archive_date' ? '发帖日期' : '源站时间';
  const audience = isComment ? '' : ` | 人群画像：${cleanText(s.audience_tag || '通用')}`;
  document.getElementById('mMeta').textContent = `${timeLabel}：${signalPublishedText(s)} | 采集入库：${s.observed_at || cleanText(s.collected_at)}${audience} | 渠道：${cleanText(s.channel)}`;
  const body = document.getElementById('mBody');
  const classification = s.classification;
  const groupLine = classification ? '用途分类 · ' + [classification.category,
    classification.topic !== classification.category && classification.topic, classification.product_name,
    classification.inherited_from && '关联信号 ' + classification.inherited_from].filter(Boolean).join(' · ') : '';
  body.textContent = [
    evidenceAssessment(s) || (s.is_noise ? `已过滤：${cleanText(s.noise_reason) || '未记录原因'}` : ''),
    ...(groupLine ? [groupLine] : []),
    '[采集时保存的内容]',
    String(s.content || '').trim(),
    '',
    isComment ? '[用户标签]' : '[指标与分类]',
    [s.metric_primary, s.metric_secondary, s.rating_or_price].filter(Boolean).map(cleanText).join(' · '),
    [s.category, s.audience_tag, s.persona_note].filter(Boolean).map(cleanText).join(' · '),
    ...(isComment ? [...commentLabelLines(s), ...commentTagLines(s, true), `态度：${s.stance}`] : []),
  ].filter((line, i) => i !== 0 || line).join('\n');
  const comments = commentsByPost.get(s) || [];
  const commentPanel = document.getElementById('mCommentPanel');
  const commentList = document.getElementById('mCommentList');
  const commentSort = document.getElementById('mCommentSort');
  commentPanel.hidden = !comments.length;
  body.classList.toggle('with-comments', comments.length > 0);
  document.getElementById('mCommentHeading').textContent = `评论（${comments.length}）`;
  commentSort.value = 'time';
  commentSort.onchange = () => renderSnapshotComments(commentList, comments, commentSort.value);
  renderSnapshotComments(commentList, comments, commentSort.value);
  const source = sourceLink(s.source_url);
  const parent = isComment ? sourceLink(s.parent_url) : null;
  const link = document.getElementById('mLink');
  link.hidden = !source;
  if (source) {
    link.href = source.url;
    link.textContent = (isComment ? (parent?.url === source.url ? '原帖' : '查看原评论') : source.label) + ' ↗';
  } else link.removeAttribute('href');
  const hint = document.getElementById('mHint');
  hint.replaceChildren();
  if (!isComment && !comments.length && (s.metric_secondary === '评论未获取'
    || /^(闲鱼|小红书|蝉妈妈|抖音|淘宝)/.test(s.channel || ''))) {
    hint.append('评论未获取');
  }
  if (parent && parent.url !== source?.url) {
    hint.append(evidenceLink(parent, '原帖'));
  }
  if (!isComment && s.verified_wechat === false) {
    hint.append(s.content ? '未通过公众号正文或去重规则' : '仅有标题，待补充正文');
  }
  const related = !isComment && s.channel === '微信公众号' && sourceLink(s.related_article?.url);
  if (related) {
    if (hint.hasChildNodes()) hint.append(' · ');
    hint.append(evidenceLink(related, s.related_article.publisher + ' 同日同题文章（独立来源）'));
  }
  const reprint = !isComment && s.channel === '微信公众号' && sourceLink(s.reprint_url);
  if (reprint) {
    if (hint.hasChildNodes()) hint.append(' · ');
    hint.append(evidenceLink(reprint, '冷月清谈转载（含原文链接）'));
  }
  const profile = isComment && sourceLink(s.author_profile_url);
  if (profile) {
    if (hint.hasChildNodes()) hint.append(' · ');
    hint.append(evidenceLink(profile, '用户主页'));
  }
  const dialog = document.getElementById('snapModal');
  dialog.showModal();
  dialog.scrollTop = 0;
  body.scrollTop = 0;
  commentList.scrollTop = 0;
}

let TECH_TRACK_FILTER = "active";

function promoteTechToMain(idx) {
  const item = (DATA.tech_radar || [])[idx];
  if (!item) return;
  const intel = item.intel || {};
  const rs = item.rule_score || {};
  const code = item.code || ("PROMO-" + Date.now().toString().slice(-4));
  const promoted = {
    code: code,
    pool_stage: "promoted_main",
    category_tag: "从技术原料池人工晋级 · " + (intel.positioning || rs.track_label || "技术候选"),
    title: intel.plain_title || item.name,
    score: rs.total || 65,
    score_detail: rs.score_detail || "规则算分",
    plain_what_to_do: intel.what_it_does || item.description || "",
    ai_sharp_review: [intel.cost_reduction, intel.landing_gap, intel.disposal_advice].filter(Boolean).join(" "),
    who_pays_and_price: "目标人群：" + (intel.target_audience || "待验证") + " · 形态：" + (intel.delivery_form || "待定"),
    plan_48h: intel.disposal_advice || "先在社区或目标用户群发布演示案例验证付费意愿。",
    evidence_ids: (item.cross_signals || []).map(x => x.id).filter(Boolean),
    biz_eval: {
      cost: "初期基于开源仓库打包验证，开发成本极低",
      profit: "待 48h 测款验证后核算",
      time: "1~3 天出验证原型",
      team: "1 人即可测款",
      landing: "原料池晋级 -> 48h 测款 -> 达标立项",
      compliance: "风险评级：" + (intel.compliance_risk || "无"),
    }
  };
  let local = [];
  try { local = JSON.parse(localStorage.getItem("mr_custom_ideas") || "[]"); } catch {}
  if (!Array.isArray(local)) local = [];
  if (!local.some(x => x.code === code)) local.unshift(promoted);
  try { localStorage.setItem("mr_custom_ideas", JSON.stringify(local)); } catch {}
  selectedCode = code;
  workMode = "focus";
  renderProjects();
  switchTab("tab-projects");
}

function setTechTrackFilter(track) {
  TECH_TRACK_FILTER = track;
  renderTechRadar();
}

function renderFrontierEventsPanel() {
  const box = DATA.frontier_events || {};
  const items = Array.isArray(box.items) ? box.items : [];
  if (!items.length) {
    return `
      <div class="inspector frontier-panel">
        <div class="panel-head" style="padding:0 0 8px;border-bottom:1px solid var(--border);margin-bottom:8px;">
          <h3>AI 前沿大事件预警（闭源发布 &amp; HN 高赞）</h3>
          <span class="panel-count">待首次采集</span>
        </div>
        <div style="color:var(--text-secondary);font-size:12.5px;">尚未拉取官方博客 RSS 与 HN 高赞主贴；每日定时任务运行时会自动更新。</div>
      </div>`;
  }
  const tagClass = (tag) => {
    if (tag === "卖水机会") return "fe-tag fe-water";
    if (tag === "利好主线") return "fe-tag fe-tailwind";
    if (tag === "正面冲击") return "fe-tag fe-shock";
    return "fe-tag";
  };
  const renderCard = (ev) => {
    const an = ev.analysis || {};
    const title = an.zh_title || ev.title || "";
    const tag = an.impact_tag || "行业风向";
    const metaParts = [ev.source || "", ev.published_at || ""];
    if (ev.points > 0) metaParts.push(`HN ${ev.points} 赞 / ${ev.comments || 0} 评`);
    return `
      <article class="fe-card">
        <div class="fe-head">
          <span class="${tagClass(tag)}">${esc(tag)}</span>
          <a class="dd-link fe-title" href="${esc(ev.url || "#")}" target="_blank" rel="noopener noreferrer">${esc(title)}</a>
        </div>
        <div class="fe-meta">${esc(metaParts.filter(Boolean).join(" · "))}${ev.hn_url ? ` · <a class="dd-link" href="${esc(ev.hn_url)}" target="_blank" rel="noopener noreferrer">讨论</a>` : ""}</div>
        <div class="fe-summary">${esc(an.summary || ev.summary_raw || "")}</div>
        ${an.team_note ? `<div class="fe-note"><strong>对团队：</strong>${esc(an.team_note)}</div>` : ""}
      </article>`;
  };
  const topCards = items.slice(0, 6).map(renderCard).join("");
  const moreCards = items.slice(6).map(renderCard).join("");
  return `
    <div class="inspector frontier-panel">
      <div class="panel-head" style="padding:0 0 8px;border-bottom:1px solid var(--border);margin-bottom:10px;">
        <h3>AI 前沿大事件预警（闭源发布 &amp; HN 高赞）</h3>
        <span class="panel-count">${items.length} 条 · 更新于 ${esc(box.generated_at || "最近")}</span>
      </div>
      <div class="fe-grid">${topCards}</div>
      ${moreCards ? `<details class="fe-more"><summary>展开其余 ${items.length - 6} 条动态</summary><div class="fe-grid" style="margin-top:8px;">${moreCards}</div></details>` : ""}
    </div>`;
}

function renderTechRadar() {
  const items = DATA.tech_radar || [];
  const isDiscard = (it) => ((it.rule_score || {}).track === "discard_toy") || ((it.intel || {}).positioning === "底层玩具（丢弃）");
  const activeCount = items.filter(it => !isDiscard(it)).length;
  const cntEl = document.getElementById("lblTechCnt");
  if (cntEl) cntEl.innerText = activeCount;

  const filtered = items.map((it, origIdx) => ({it, origIdx})).filter(({it}) => {
    const tr = (it.rule_score || {}).track || "raw_watch";
    const ch = it.radar_channel || (it.intel || {}).radar_channel || "internal_eff";
    if (TECH_TRACK_FILTER === "active") return !isDiscard(it);
    if (TECH_TRACK_FILTER === "cross") return (it.cross_signals || []).length > 0 && !isDiscard(it);
    if (TECH_TRACK_FILTER === "capability_parts") return ch === "capability_parts" && !isDiscard(it);
    if (TECH_TRACK_FILTER === "wrapper_biz") return ch === "wrapper_biz" && !isDiscard(it);
    if (TECH_TRACK_FILTER === "internal_eff") return (ch === "internal_eff" || tr === "internal_dev") && !isDiscard(it);
    if (TECH_TRACK_FILTER === "risk_watch") return tr === "risk_watch";
    if (TECH_TRACK_FILTER === "discard_toy") return isDiscard(it);
    return true;
  });

  const rows = filtered.map(({it, origIdx}, i) => {
    const intel = it.intel || {};
    const rs = it.rule_score || {};
    const cross = it.cross_signals || [];
    const blocked = Boolean(rs.blocked);
    const forkPct = it.fork_rate != null ? it.fork_rate : (it.stars > 0 ? Math.round((it.forks || 0) / it.stars * 1000) / 10 : 0);
    const ageLabel = (it.age_days != null && it.age_days >= 0) ? `建仓 ${it.age_days} 天` : "";
    const crossHtml = cross.length
      ? cross.slice(0, 2).map(c => `<div style="font-size:11.5px;color:var(--accent);margin-top:4px;">需求印证：命中 ${esc(c.display_id)} (${esc(c.channel)}) — ${esc(c.title.slice(0, 26))}</div>`).join("")
      : `<div style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">暂无需求端信号印证${rs.capped ? "（规则封顶 65 分）" : ""}</div>`;

    return `
      <tr>
        <td width="42" class="mono" style="color:var(--text-muted);">${String(i+1).padStart(2,"0")}</td>
        <td width="240">
          <div style="font-weight:600;color:var(--text);margin-bottom:3px;">${esc(intel.plain_title || it.name)}</div>
          <a href="${esc(sourceLink(it.url)?.url || "")}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);font-size:12px;text-decoration:none;">${esc(it.name)} ↗</a>
          <div style="margin-top:6px;display:flex;gap:4px;flex-wrap:wrap;">
            <span class="pill ${blocked ? "" : "pill-s"}" style="${blocked ? "color:#fca5a5;border-color:rgba(239,68,68,0.4);" : ""}">${esc(intel.positioning || rs.track_label || it.category)}</span>
            <span class="pill">${esc(it.radar_channel_label || intel.radar_channel_label || it.category || "技术原料")}</span>
            ${ageLabel ? `<span class="pill">${esc(ageLabel)}</span>` : ""}
          </div>
        </td>
        <td width="122" class="mono">
          <strong style="color:${blocked ? "#fca5a5" : "var(--accent)"};font-size:15px;">${rs.total ?? "—"} 分</strong>
          <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${esc(String(it.stars ?? "—"))} ★ · ${esc(String(it.forks ?? 0))} fork</div>
          <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">Fork 率 ${esc(String(forkPct))}%</div>
          <div style="font-size:11px;color:${blocked ? "#fca5a5" : "var(--text-muted)"};margin-top:2px;">风险：${esc(intel.compliance_risk || "无")}</div>
        </td>
        <td style="color:var(--text-secondary);">
          <div><strong style="color:var(--text);">在干嘛：</strong>${esc(intel.what_it_does || it.description)}</div>
          ${intel.cost_reduction ? `<div style="margin-top:5px;font-size:12.5px;"><strong style="color:var(--text);">降了什么成本：</strong>${esc(intel.cost_reduction)}</div>` : ""}
          ${intel.fork_issue_signal ? `<div style="margin-top:4px;font-size:12px;color:var(--text-muted);"><strong>Fork 与折腾信号：</strong>${esc(intel.fork_issue_signal)}</div>` : ""}
          ${crossHtml}
        </td>
        <td width="265" style="color:var(--text-secondary);">
          ${intel.landing_gap ? `<div style="font-size:12.5px;margin-bottom:6px;"><strong style="color:var(--text);">普通人差哪一步（溢价点）：</strong>${esc(intel.landing_gap)}</div>` : ""}
          <div style="font-size:12.5px;"><strong style="color:var(--text);">处置建议：</strong>${esc(intel.disposal_advice || it.commercial_idea || "")}</div>
          ${rs.block_reason ? `<div style="margin-top:4px;font-size:11.5px;color:#fca5a5;">${esc(rs.block_reason)}</div>` : ""}
          <div style="margin-top:8px;">
            <button type="button" class="btn" onclick="promoteTechToMain(${origIdx})">晋级到主候选榜 →</button>
          </div>
        </td>
      </tr>
    `;
  }).join("");

  const tabs = [
    ["active", `有效原料 (${activeCount})`],
    ["cross", `需求×技术碰撞 (${items.filter(x => (x.cross_signals||[]).length > 0 && !isDiscard(x)).length})`],
    ["capability_parts", `能力零件池 (${items.filter(x => (x.radar_channel || (x.intel||{}).radar_channel) === "capability_parts" && !isDiscard(x)).length})`],
    ["wrapper_biz", `封装变现池 (${items.filter(x => (x.radar_channel || (x.intel||{}).radar_channel) === "wrapper_biz" && !isDiscard(x)).length})`],
    ["internal_eff", `内部提效池 (${items.filter(x => ((x.radar_channel || (x.intel||{}).radar_channel) === "internal_eff" || (x.rule_score||{}).track === "internal_dev") && !isDiscard(x)).length})`],
    ["risk_watch", `高风险观察 (${items.filter(x => (x.rule_score||{}).track === "risk_watch").length})`],
    ["discard_toy", `底层玩具·已折叠 (${items.filter(isDiscard).length})`],
  ];

  document.getElementById("tab-tech").innerHTML = `
    ${renderFrontierEventsPanel()}
    <div class="inspector" style="margin-bottom:14px;padding:16px 20px;">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:10px;">
        <div>
          <span class="sec-label" style="margin-bottom:4px;">技术原料池 · 3 频道定向追踪与 4 问硬分析（默认折叠底层玩具与老牌存量）</span>
          <div style="color:var(--text-secondary);font-size:13px;">只盯近 90 天新锐开源项目与近 30 天 Show HN，按「降了什么成本 / Fork 与折腾门槛 / 四选一定位 / 普通人还差哪一步」拆解；无社媒需求印证封顶 65 分，确认值得测款的项目可点「晋级到主候选榜」。配置 <code>DEEPSEEK_API_KEY</code> 可自动深读 README 生成中文判断。</div>
        </div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">
        ${tabs.map(([k, lbl]) => `<button type="button" class="btn ${TECH_TRACK_FILTER===k ? "btn-primary" : ""}" onclick="setTechTrackFilter('${k}')">${lbl}</button>`).join("")}
      </div>
    </div>
    <div class="table-wrap tech-table" role="region" aria-label="技术原料池" tabindex="0">
      <table>
        <thead>
          <tr>
            <th>序号</th>
            <th>人话标题与四选一定位</th>
            <th>规则分与 Fork 率</th>
            <th>4 问硬分析（降本 · Fork 信号 · 需求碰撞）</th>
            <th>收费溢价点与处置建议</th>
          </tr>
        </thead>
        <tbody>${rows || '<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:24px;">该频道下暂无项目</td></tr>'}</tbody>
      </table>
    </div>
  `;
}

function renderToolkit() {
  document.getElementById("tab-toolkit").innerHTML = `
    <div class="inspector">
      <div class="ins-head">
        <div>
          <span class="sec-label">专项 3 · 团队统一开发与协作工具栈</span>
          <h2 class="ins-title">标准工具栈：Codex CLI + DeepSeek Harness（基于 DeepSeek-V4.1-Flash）</h2>
        </div>
        <span class="pill pill-s">已内置 team-toolkit/ 一键初始化包</span>
      </div>

      <div class="summary-lead">
        团队不再耗费精力横向对比多款 IDE 与插件，直接统一锁定 <strong>Codex CLI + DeepSeek Harness</strong> 作为标准研发与自动化底座。仓库已内置 <code>team-toolkit/</code> 目录，任何成员拉取仓库后执行一行命令即可在 3 分钟内对齐全部配置与共享 Skill。
      </div>

      <span class="sec-label">01 / 新成员 3 分钟一键对齐环境</span>
      <div class="card-cell" style="margin-bottom:20px;">
        <div class="cell-v" style="margin-bottom:8px;">在终端克隆本仓库后直接运行初始化脚本（自动检查环境、安装共享 <code>market-radar</code> Skill 到 <code>~/.codex/skills/</code> 并生成模型配置模板）：</div>
        <code style="display:block;padding:12px;">git clone https://github.com/donghyq/market-radar.git && cd market-radar && bash team-toolkit/init_team_env.sh</code>
      </div>

      <span class="sec-label">02 / 团队统一配置与协作约定（位于 team-toolkit/ 目录）</span>
      <div class="grid-3">
        <div class="card-cell">
          <span class="cell-k">1. 统一项目规则文件 (team-toolkit/AGENTS.md)</span>
          <div class="cell-v">开启任何新项目时，将 <code>team-toolkit/AGENTS.md</code> 复制到新仓库根目录，自动约束 Codex 与 DeepSeek Harness 遵循“先读后写、小步验证、JSONL 无冲突存储、平实中文文档”规范。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">2. 主力模型与 Prefix Caching 降本约定</span>
          <div class="cell-v">日常高频任务（文本清洗、结构化 JSON 提取、Remotion 动画分镜生成、代码辅助）统一调用 <code>deepseek-v4.1-flash</code>；固定系统提示词与背景置于最前以命中前缀缓存，成本降低 80%。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">3. 共享 Skill 与自动化脚本接力</span>
          <div class="cell-v">团队沉淀的通用能力统一封装为标准 Skill（含 <code>SKILL.md</code> 与无外部依赖的 <code>scripts/*.py</code>），通过 <code>init_team_env.sh</code> 一键分发至全员本地。</div>
        </div>
      </div>

      <span class="sec-label" style="margin-top:22px;">03 / 闲时额度协作（Spare Shift：共享算力产出，不共享账号）</span>
      <div class="summary-lead" style="margin-bottom:14px;">
        个人订阅套餐（Codex / Claude Code 等）常有 5 小时或每周重置额度，用不完就清零。为避免共享账号封号，团队采用 <strong>GitHub <code>agent-ready</code> 任务池 + 本机独立 worktree 领单</strong>：账号永远留在各自电脑，只共享跑通测试后的 PR 产出（完整图文见仓库 <code>team-toolkit/SPARE_SHIFT.md</code>）。
      </div>
      <div class="grid-3">
        <div class="card-cell">
          <span class="cell-k">第一步 · 发可验收小任务</span>
          <div class="cell-v">在 GitHub 点 New Issue 选 <code>agent-ready</code> 模板，写清修改范围与自动验收命令（Checks），不要放模糊主观需求。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">第二步 · 额度快过期时领单开干</span>
          <div class="cell-v">在本地运行 <code>python3 team-toolkit/spare_shift.py claim</code>（自动加锁防撞单、建独立隔离目录不弄乱当前分支，生成 <code>SHIFT_BRIEF.md</code>）。</div>
        </div>
        <div class="card-cell">
          <span class="cell-k">第三步 · 验收提 PR 或留痕交棒</span>
          <div class="cell-v">跑通测试后运行 <code>finish &lt;编号&gt;</code> 自动提 PR；若额度耗尽或卡住，运行 <code>handoff &lt;编号&gt; --push-wip --note "..."</code> 留路线笔记并解锁，下位队友接着跑。</div>
        </div>
      </div>
    </div>
  `;
}

const dashboardNav = document.getElementById('dashboardNav');
const sectionNavs = dashboardNav.querySelectorAll('.nav-secondary');
const pageButtons = [...dashboardNav.querySelectorAll('[data-panel]')];
const activeSectionPages = new Map();

function switchTab(id) {
  const current = pageButtons.find(button => button.dataset.panel === id);
  if (!current) return;
  const section = current.closest('[data-section]').dataset.section;
  activeSectionPages.set(section, id);
  for (const nav of sectionNavs) nav.hidden = nav.dataset.section !== section;
  for (const button of pageButtons) {
    document.getElementById(button.dataset.panel).hidden = button !== current;
  }
  for (const button of dashboardNav.querySelectorAll('.nav-btn')) {
    const active = button.hasAttribute('data-default-panel') ? button.dataset.section === section : button === current;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', button === current ? 'page' : 'true');
    else button.removeAttribute('aria-current');
  }
  const needMarket = (id === 'tab-heat' || id === 'tab-product-aggregation' || id === 'tab-signals');
  if (needMarket && !window.__MARKET_LOADED__) {
    const target = document.getElementById(id);
    if (target && !target.querySelector(".loading-payload-tip")) {
      target.innerHTML = '<div class="inspector loading-payload-tip" style="text-align:center;padding:36px;color:var(--text-secondary);">正在按需加载市场信号与热度数据...</div>';
    }
    ensureMarketLoaded().then(() => {
      if (target && target.querySelector(".loading-payload-tip")) target.innerHTML = "";
      if (id === 'tab-heat') renderMarketHeat();
      if (id === 'tab-product-aggregation') renderProductAggregation();
      if (id === 'tab-signals') renderSignals();
    });
    return;
  }
  const needInst = (id === 'tab-directions' || id === 'tab-finance' || id === 'tab-products' || Object.hasOwn(INSTITUTION_PAGES, id));
  if (needInst && !window.__INST_LOADED__) {
    const target = document.getElementById(id);
    const tip = document.createElement('div');
    tip.className = 'inspector loading-payload-tip';
    tip.setAttribute('role', 'status');
    tip.textContent = '正在加载企业与政策数据…';
    target.replaceChildren(tip);
    if (location.protocol === 'file:') {
      tip.innerHTML = '托管版需要通过网站加载数据。离线查看请打开<a href="../index.html">项目根目录的 index.html</a>。';
      return;
    }
    ensureInstitutionsLoaded().then(() => {
      if (!tip.isConnected) return;
      tip.remove();
      if (!target.hidden) switchTab(id);
    }, error => {
      if (!tip.isConnected) return;
      console.warn('企业与政策数据加载失败', error);
      if (target.hidden) return tip.remove();
      tip.setAttribute('role', 'alert');
      tip.textContent = '企业与政策数据未完整加载。请重试，若仍失败请刷新页面。 ';
      const retry = document.createElement('button');
      retry.className = 'btn';
      retry.textContent = '重新加载';
      retry.onclick = () => switchTab(id);
      tip.append(retry);
    });
    return;
  }
  if (id === 'tab-heat') renderMarketHeat();
  if (id === 'tab-product-aggregation') renderProductAggregation();
  if (id === 'tab-deep-dive' && typeof renderDeepDive === 'function') renderDeepDive();
  if (id === 'tab-directions') renderEnterpriseDirectory();
  if (id === 'tab-finance') renderEnterpriseFinance();
  if (id === 'tab-products') renderEnterpriseProducts();
  if (Object.hasOwn(INSTITUTION_PAGES, id)) renderInstitutionPage(id);
}

function signalMatches(s, terms) {
  const tags = s.profile_tags ? commentTagLines(s).join(' ') : '';
  const wechat = s.channel === '微信公众号' && /^https:\/\/mp\.weixin\.qq\.com\/s[/?]/.test(s.source_url)
    ? ['公众号原文', 'mp.weixin.qq.com', s.source_tier, s.metric_secondary,
      s.verified_wechat === true ? '有效公众号' : s.verified_wechat === false ? '公众号待核实' : '',
      s.reprint_url ? '冷月清谈 转载' : '',
      s.related_article ? '同日同题文章 ' + s.related_article.publisher : ''].join(' ') : '';
  const text = [displayedId(s), channelLabel(s.channel), s.title, s.content, s.author_or_app, s.audience_tag, tags, wechat,
    s.classification?.category, s.classification?.topic, s.classification?.product_name,
    MARKET_SEGMENTS[s.market?.segment], ...marketLabelLines(s.market), ...commentLabelLines(s)].join(' ').normalize('NFKC').toLowerCase();
  return terms.every(term => text.includes(term));
}

function capGeekRows(rows) {
  const consumer = {signal: 0, comment: 0};
  for (const {signal} of rows) {
    if (signal.market?.segment !== 'geek') consumer[signal.record_type || 'signal']++;
  }
  const remaining = {signal: Math.floor(consumer.signal / 9), comment: Math.floor(consumer.comment / 9)};
  return rows.filter(({signal}) => signal.market?.segment !== 'geek' || remaining[signal.record_type || 'signal']-- > 0);
}

function filterRows() {
  const sigs = DATA.signals || [];
  const q = (document.getElementById('qInput')?.value || '').normalize('NFKC').trim().toLowerCase();
  const terms = q.split(/\s+/);
  const id = q.match(/^#?([sc]\d+)$/)?.[1] || (q.startsWith('#') ? q.slice(1) : '');
  const ch = document.getElementById('chSelect')?.value || '';
  const tMode = document.getElementById('timeSelect')?.value || '7d';
  const sortMode = document.getElementById('sortSelect')?.value || 'post';
  const marketMode = document.getElementById('marketSelect')?.value || 'all';
  const classification = document.getElementById('classificationSelect')?.value || '';
  const marketFilter = marketMode === 'consumer' && (q || classification) ? 'all' : marketMode;
  const noise = document.getElementById('noiseSelect')?.value || 'valid';
  const recordType = selectedRecordType();
  const audienceControl = document.getElementById('audSelect');
  const intentControl = document.getElementById('commentIntentSelect');
  const topicControl = document.getElementById('commentTopicSelect');
  const commentsOnly = recordType === 'comment';
  const signalsOnly = recordType === 'signal';
  if (audienceControl) audienceControl.disabled = commentsOnly;
  if (intentControl) intentControl.disabled = signalsOnly;
  if (topicControl) topicControl.disabled = signalsOnly;
  const aud = commentsOnly ? '' : audienceControl?.value || '';
  const intent = signalsOnly ? '' : intentControl?.value || '';
  const topic = signalsOnly ? '' : topicControl?.value || '';
  const now = Date.now();
  const timing = new Map(sigs.map(s => [s, signalTiming(s, now)]));
  const noiseMatches = s => {
    if (noise === 'wechat_pending') return s.verified_wechat === false;
    if (noise === 'valid' && s.verified_wechat === false) return false;
    if (noise === 'demand') return s.counts_as_demand === true;
    if (noise === 'review') return s.evidence_status === 'unverified';
    if (noise === 'promotion') return s.evidence_status === 'promotional';
    return noise === 'all' || Boolean(s.is_noise) === (noise === 'noise');
  };
  const displayRow = s => {
    const post = !recordType && !id && !intent && !topic && ['all', 'valid', 'noise'].includes(noise) ? postByComment.get(s) : null;
    const sameClassification = !classification || post?.classification?.category_id === s.classification?.category_id;
    return post && noiseMatches(post) && sameClassification
      && (marketFilter === 'all' || post.market?.segment === s.market?.segment) ? post : s;
  };

  const matches = sigs.filter(s => {
    const {tier: f, hour24} = timing.get(s);
    let timeOk = true;
    if (tMode === 'active180') timeOk = !['stale_archive', 'recent_unverified'].includes(f);
    else if (tMode === '24h') timeOk = hour24;
    else if (tMode === '7d') timeOk = (f === '7d_hot');
    else if (tMode === '30d') timeOk = (f === '7d_hot' || f === '30d_active');
    else if (tMode === 'stale_only') timeOk = (f === 'stale_archive');
    else if (tMode === 'unknown') timeOk = (f === 'recent_unverified');
    if (!timeOk && !id) return false;
    if (!noiseMatches(s)) return false;
    if (!id && classification && classification !== s.classification?.category_id) return false;
    const segment = s.market?.segment;
    if (!id && marketFilter !== 'all' && (marketFilter === 'consumer' ? !segment : marketFilter !== segment)) return false;
    const post = displayRow(s);
    if (ch && channelLabel(s.channel) !== ch && channelLabel(post.channel) !== ch) return false;
    if (recordType && (s.record_type || 'signal') !== recordType) return false;
    if ((intent || topic) && s.record_type !== 'comment') return false;
    if (intent && !s.intents?.includes(intent)) return false;
    if (topic && !s.topic_tags?.includes(topic)) return false;
    if (aud && cleanText(s.audience_tag) !== aud && cleanText(post.audience_tag) !== aud) return false;
    if (q) {
      if (id) return String(displayedId(s)).toLowerCase() === id;
      return signalMatches(s, terms) || (post !== s && signalMatches(post, terms));
    }
    return true;
  });
  const rows = new Map();
  for (const match of matches) {
    const signal = displayRow(match);
    if (!rows.has(signal)) rows.set(signal, {signal, matchedComment: null, priority: signal.market?.priority || 0});
    const row = rows.get(signal);
    row.priority = Math.max(row.priority, match.market?.priority || 0);
    if (match !== signal && (!row.matchedComment || timing.get(match).order > timing.get(row.matchedComment).order)) {
      row.matchedComment = match;
    }
  }
  const sortTime = ({signal, matchedComment}) => {
    const commentTime = timing.get(matchedComment)?.order;
    return sortMode !== 'post' && Number.isFinite(commentTime) ? commentTime : timing.get(signal).order;
  };
  const sorted = [...rows.values()].sort((a, b) => (sortMode === 'market' ? b.priority - a.priority : 0)
    || sortTime(b) - sortTime(a)
    || recordIdOrder.compare(a.signal.id, b.signal.id));
  const ordered = sortMode === 'balanced' ? rotatePlatforms(sorted) : sorted;
  FILTERED_SIGS = marketFilter === 'consumer' ? capGeekRows(ordered) : ordered;
  renderSigPage();
}

document.addEventListener('DOMContentLoaded', () => {
  dashboardNav.addEventListener('click', event => {
    const button = event.target.closest('.nav-btn');
    if (!button) return;
    const {section, defaultPanel, panel} = button.dataset;
    switchTab(defaultPanel ? activeSectionPages.get(section) || defaultPanel : panel);
  });
  document.getElementById('lblUpdated').textContent = DATA.updated_at || '未记录';
  document.getElementById('lblBatches').textContent = DATA.archives?.[0]?.date || '暂无';
  renderProjects();
  renderPersonaAndFreshness();
  renderSignals();
  renderTechRadar();
  renderToolkit();
  renderSubmitTab();
  renderWhitepaper();
  renderRoadmapAndArchive();
});
