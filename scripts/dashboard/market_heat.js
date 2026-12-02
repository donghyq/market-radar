const HEAT_DAY_MS = 86400000;
const HEAT_HOUR_MS = 3600000;
const HEAT_METRICS = {
  discussion: {name: '讨论热度', countLabel: '讨论记录', color: '#75c6f2', dash: []},
  demand: {name: '需求热度', countLabel: '需求证据', color: '#81d1bd', dash: [6, 3]},
  production: {name: '生产热度', countLabel: '发布记录', color: '#efc285', dash: [2, 4]},
};
const HEAT_KEYS = Object.keys(HEAT_METRICS);
const HEAT_CATEGORY_COLORS = [
  '#75c6f2', '#efb06e', '#7bd6ab', '#ee82a2', '#b7a1fa',
  '#f2d77e', '#79d9dd', '#ff937e', '#8baaf4', '#b9db81',
  '#f097ea', '#53cba2', '#d9aa91', '#89caf8', '#d7d8e8',
];

function heatDate(ms) {
  return new Date(ms).toISOString().slice(0, 10);
}

function heatHour(ms) {
  return new Date(ms + MARKET_OFFSET_MS).toISOString().slice(0, 16).replace('T', ' ');
}

function heatPeriodLabel(period) {
  return period.first === period.last ? period.first : period.first + ' 至 ' + period.last;
}

function heatSlot(time, size) {
  return Math.floor(time / size) * size;
}

function heatBucket(slot, grain) {
  if (grain !== 'week') return slot;
  const weekday = (new Date(slot).getUTCDay() + 6) % 7;
  return slot - weekday * HEAT_DAY_MS;
}

function heatSamples(start, end, grain, events, records) {
  const hourly = grain === 'hour';
  const size = hourly ? HEAT_HOUR_MS : HEAT_DAY_MS;
  const days = grain === 'week' ? 7 : 1;
  const first = Date.parse(start), last = Date.parse(end);
  const groupsByPeriod = new Map(), groupByEvent = new Map();
  for (const event of events) {
    const time = Date.parse(hourly ? event.timestamp : event.day);
    const period = heatBucket(heatSlot(time, size), grain);
    // Compare complete periods. Incomplete periods can still display raw evidence.
    if (!Number.isFinite(time) || period < first || period + size * days > last) continue;
    const row = records.get(event.id);
    if (!row) continue;
    const comment = row.record_type === 'comment' || /^(AppStore中国区差评|B站评论区痛点)/.test(row.channel);
    const group = JSON.stringify([channelLabel(row.channel), comment]);
    if (!groupsByPeriod.has(period)) groupsByPeriod.set(period, new Map());
    const groups = groupsByPeriod.get(period);
    const quota = comment ? (hourly ? 2 : 12) : (hourly ? 1 : 3);
    if (!groups.has(group)) groups.set(group, {total: 0, quota, comment});
    groups.get(group).total++;
    groupByEvent.set(event.id, group);
  }
  for (const groups of groupsByPeriod.values()) {
    for (const [key, group] of groups) if (group.total < group.quota * days) groups.delete(key);
  }
  return {groupsByPeriod, groupByEvent};
}

function heatPeriods(start, end, grain, events, coverage, comparison = null) {
  const keys = comparison ? comparison.categories : HEAT_KEYS;
  const periods = new Map();
  const slotIndex = new Map();
  const verified = new Map();
  const hourly = grain === 'hour';
  const size = hourly ? HEAT_HOUR_MS : HEAT_DAY_MS;
  const first = Date.parse(start), last = Date.parse(end);
  for (const [day, metric] of coverage) {
    if (!verified.has(day)) verified.set(day, new Set());
    verified.get(day).add(metric);
  }
  for (let time = heatSlot(first, size); time <= last; time += size) {
    const day = heatDate(time + (hourly ? MARKET_OFFSET_MS : 0));
    const key = heatBucket(time, grain);
    if (!periods.has(key)) {
      periods.set(key, {
        bucket: key,
        first: hourly ? heatHour(Math.max(time, first)) : day,
        tick: hourly ? heatHour(time).slice(5) : day,
        slots: 0,
        series: Object.fromEntries(keys.map(key => [key, {refs: [], covered: 0}])),
      });
    }
    const period = periods.get(key);
    period.last = hourly ? heatHour(Math.min(time + size, last)) : day;
    period.slots++;
    for (const key of verified.get(day) || []) {
      if (period.series[key]) period.series[key].covered++;
    }
    slotIndex.set(time, period);
  }
  for (const event of events) {
    const time = Date.parse(hourly ? event.timestamp : event.day);
    if (time < first || time > last) continue;
    const period = slotIndex.get(heatSlot(time, size));
    if (!period) continue;
    if (comparison) {
      if (event.metrics.includes(comparison.metric)) period.series[event.category]?.refs.push(event);
    } else {
      for (const metric of event.metrics) period.series[metric].refs.push(event);
    }
  }
  for (const period of periods.values()) {
    for (const series of Object.values(period.series)) {
      series.count = series.refs.length || (series.covered === period.slots ? 0 : null);
    }
  }
  return [...periods.values()];
}

function heatLogOdds(groups, hits, keys) {
  let count = 0, weight = 0;
  for (const key of keys) {
    const {total, quota} = groups.get(key);
    count += (hits.get(key) || 0) * quota / total;
    weight += quota;
  }
  // Smooth both endpoints so a matched sample with no hits still has a defined link.
  const share = 0.01 + 0.98 * (count / weight);
  return Math.log(share / (1 - share));
}

function heatTrendPeriods(periods, sample, comparisonMetric = '') {
  const previous = new Map(), levels = new Map();
  return periods.map(period => {
    const available = sample.groupsByPeriod.get(period.bucket) || new Map();
    const signalGroups = new Map([...available].filter(([, group]) => !group.comment));
    const series = {};
    for (const [key, raw] of Object.entries(period.series)) {
      const production = (comparisonMetric || key) === 'production';
      const groups = production ? signalGroups : available;
      const hits = new Map();
      const refs = raw.refs.filter(event => {
        const group = sample.groupByEvent.get(event.id);
        if (!groups.has(group)) return false;
        hits.set(group, (hits.get(group) || 0) + 1);
        return true;
      });
      const prior = previous.get(key);
      const matched = [...groups.keys()].filter(group => {
        const before = prior?.groups.get(group)?.total;
        const after = groups.get(group).total;
        return before && Math.min(before, after) >= Math.max(before, after) / 2;
      });
      let level = levels.get(key);
      const linked = level != null && matched.some(group => hits.has(group) || prior.hits.has(group));
      if (linked) level += heatLogOdds(groups, hits, matched) - heatLogOdds(prior.groups, prior.hits, matched);
      const started = level == null && hits.size > 0;
      if (started) level = heatLogOdds(groups, hits, groups.keys());
      if (level != null) levels.set(key, level);
      if (groups.size) previous.set(key, {groups, hits});
      series[key] = {
        count: level == null ? null : 100 / (1 + Math.exp(-level)),
        carried: level != null && !linked && !started,
        hasEvidence: raw.refs.length > 0,
        refs: linked ? refs.filter(event => matched.includes(sample.groupByEvent.get(event.id))) : started ? refs : [],
      };
    }
    return {...period, series};
  });
}

function heatDampenSpikes(trend, rawPeriods, records) {
  return trend.map((period, index) => {
    const before = trend[index - 1], after = trend[index + 1];
    if (!before || !after) return period;
    const series = {...period.series};
    for (const [key, point] of Object.entries(series)) {
      const left = before.series[key], right = after.series[key];
      if (left.count === null || point.count === null || right.count === null || point.carried || right.carried) continue;
      const shoulder = Math.max(left.count, right.count);
      if (point.count - shoulder < 5 || point.count < shoulder * 1.35) continue;
      const evidence = rawPeriods[index].series[key].refs;
      const sources = new Set(), entities = new Map();
      for (const event of evidence) {
        const row = records.get(event.id);
        if (!row) continue;
        sources.add(channelLabel(row.channel));
        const url = row.parent_url || row.source_url || '';
        const entity = event.product || url.split(/[?#]/)[0] || event.id;
        entities.set(entity, (entities.get(entity) || 0) + 1);
      }
      if (sources.size === 1 && [...entities.values()].some(count => count >= 0.8 * evidence.length)) {
        series[key] = {...point, count: shoulder, peak: point.count};
      }
    }
    return {...period, series};
  });
}

function recordedHeatPeriods(periods) {
  return periods.map(period => ({
    ...period,
    series: Object.fromEntries(Object.entries(period.series).map(([key, {refs}]) =>
      [key, {count: refs.length, hasEvidence: refs.length > 0}]))
  }));
}

// Index providers return the same period order and series keys as the evidence counts.
function calculateHeatIndex(periods, {start, end, grain, events, records, comparisonMetric, product}) {
  const sample = heatSamples(start, end, grain, events, records);
  const trend = heatTrendPeriods(periods, sample, comparisonMetric);
  return product ? trend : heatDampenSpikes(trend, periods, records);
}

function drawHeatChart(canvas, periods, selected, cursor, styles = HEAT_METRICS, focus = '', integerTicks = false) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height || !periods.length) return null;
  const ratio = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * ratio);
  const pixelHeight = Math.round(height * ratio);
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
  const ctx = canvas.getContext('2d');
  const plotBackground = window.getComputedStyle(canvas.parentElement).backgroundColor;
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const left = 48, right = width - 18, top = 18, bottom = height - 34;
  const span = right - left;
  const last = periods.length - 1;
  const x = index => last ? left + index * span / last : left + span / 2;
  const lines = Object.entries(styles);
  let max = 0;
  for (const point of periods) for (const [key] of lines) max = Math.max(max, point.series[key].count || 0);
  const estimate = Math.max(1, max / 4);
  const unit = 10 ** Math.floor(Math.log10(estimate));
  const tickStep = unit * [1, 2, 2.5, 5, 10].find(multiplier => unit * multiplier >= estimate);
  const step = integerTicks ? Math.ceil(tickStep) : tickStep;
  const y = count => bottom - count * (bottom - top) / (4 * step);
  ctx.font = '11px ui-monospace, monospace';
  ctx.lineWidth = 1;
  ctx.setLineDash([]);
  ctx.strokeStyle = '#2b3b4c';
  ctx.fillStyle = '#a5b6c9';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const value = i * step;
    ctx.beginPath();
    ctx.moveTo(left, y(value));
    ctx.lineTo(right, y(value));
    ctx.stroke();
    ctx.fillText(String(value), left - 9, y(value));
  }
  const tickCount = Math.max(2, Math.min(8, Math.floor(span / 100)));
  const ticks = new Set(Array.from({length: tickCount}, (_, i) => Math.round(last * i / (tickCount - 1))));
  ctx.textBaseline = 'top';
  for (const i of ticks) {
    ctx.textAlign = i === 0 ? 'left' : i === last ? 'right' : 'center';
    ctx.fillText(periods[i].tick, x(i), bottom + 10);
  }
  const marker = cursor ?? selected;
  if (marker >= 0) {
    ctx.strokeStyle = '#546b82';
    ctx.setLineDash([3, 4]);
    ctx.beginPath();
    ctx.moveTo(x(marker), top);
    ctx.lineTo(x(marker), bottom);
    ctx.stroke();
  }
  for (const [key, {color, dash}] of lines) {
    ctx.globalAlpha = focus && key !== focus ? 0.26 : 1;
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = key === focus ? 2.8 : 1.85;
    ctx.setLineDash(dash);
    let connected = false;
    periods.forEach((period, i) => {
      const series = period.series[key];
      const count = series.count;
      if (count === null) return;
      if (connected) ctx.lineTo(x(i), y(count));
      else ctx.moveTo(x(i), y(count));
      connected = true;
    });
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.lineWidth = 1.25;
    periods.forEach((period, i) => {
      const {count, hasEvidence} = period.series[key];
      if (count === null) return;
      const highlighted = i === marker && (!focus || key === focus);
      ctx.beginPath();
      ctx.arc(x(i), y(count), highlighted ? 4.2 : 2.7, 0, Math.PI * 2);
      ctx.fillStyle = hasEvidence ? color : plotBackground;
      ctx.fill();
      if (!hasEvidence) ctx.stroke();
    });
  }
  ctx.globalAlpha = 1;
  return {left, right, top, bottom, x, y};
}

function chartSegmentDistance(x, y, startX, startY, endX, endY) {
  const dx = endX - startX, dy = endY - startY;
  const square = dx * dx + dy * dy;
  const along = square ? ((x - startX) * dx + (y - startY) * dy) / square : 0;
  const fraction = Math.max(0, Math.min(1, along));
  return Math.hypot(x - startX - fraction * dx, y - startY - fraction * dy);
}

function heatCurveAt(periods, axes, styles, x, y, preferred) {
  const radius = 8;
  const step = periods.length > 1 ? axes.x(1) - axes.x(0) : 0;
  const first = step > 0 ? Math.max(0, Math.floor((x - radius - axes.x(0)) / step)) : 0;
  const last = step > 0 ? Math.min(periods.length - 1, Math.ceil((x + radius - axes.x(0)) / step)) : 0;
  let nearest = '', bestDistance = radius;
  for (const key of Object.keys(styles)) {
    for (let index = first; index <= last; index++) {
      const count = periods[index].series[key].count;
      if (count === null) continue;
      const startX = axes.x(index), startY = axes.y(count);
      const end = periods[index + 1]?.series[key].count;
      let distance = Math.hypot(x - startX, y - startY);
      if (end != null) {
        distance = chartSegmentDistance(x, y, startX, startY, axes.x(index + 1), axes.y(end));
      }
      if (distance < bestDistance || (distance === bestDistance && key === preferred)) {
        nearest = key;
        bestDistance = distance;
      }
    }
  }
  return nearest;
}

function heatContributors(refs, products) {
  const counts = new Map();
  for (const event of refs) {
    const name = products[event.product]?.name || event.category;
    counts.set(name, (counts.get(name) || 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh-CN')).slice(0, 3);
}

function renderMarketHeat() {
  const tab = document.getElementById('tab-heat');
  if (tab.childElementCount) return;
  const data = DATA.market_heat;
  if (!data) {
    tab.textContent = '热度数据待生成';
    return;
  }
  tab.innerHTML = [
    '<section class="inspector market-heat"><div class="heat-heading"><h2>市场热度</h2>',
    '<div class="heat-controls"><label>时间 <select id="heatRange"><option value="24h">近 24 小时</option>',
    '<option value="7">近 7 天</option><option value="30" selected>近 30 天</option>',
    '<option value="90">近 90 天</option><option value="180">近 180 天</option><option value="all">全部时间</option></select></label>',
    '<label>周期 <select id="heatGrain"><option value="hour">按小时</option><option value="day" selected>按日</option><option value="week">按周</option></select></label>',
    '<label>品类 <select id="heatCategory"></select></label><label>产品 <select id="heatProduct"></select></label>',
    '<label id="heatCompareControl">对比指标 <select id="heatCompareMetric"></select></label></div></div>',
    '<div id="heatTotals" class="heat-totals"></div>',
    '<div id="heatLegend" class="heat-legend" role="group" aria-label="切换热度曲线">',
    '<button id="heatShowAll" type="button" class="btn heat-legend-all">全部显示</button></div>',
    '<div class="heat-chart-grid"><section><div class="heat-heading"><h3>原始证据条数</h3></div>',
    '<div class="heat-plot"><canvas id="heatChart" tabindex="0" aria-label="已收录证据条数折线图，方向键切换时段，回车查看证据" aria-describedby="heatTimeNote"></canvas>',
    '<div id="heatEmpty" class="heat-empty" hidden></div>',
    '<div id="heatHint" class="heat-hint" role="tooltip" hidden></div></div>',
    '<div class="heat-foot"><span id="heatTimeNote"></span>',
    '<button class="btn" id="heatUndated" type="button"></button></div></section>',
    '<section><div class="heat-heading"><h3>热度指数（实验性）</h3></div>',
    '<div class="heat-plot"><canvas id="heatIndexChart" tabindex="0" aria-label="实验性热度指数折线图，方向键切换时段，回车查看证据" aria-describedby="heatMethodSummary"></canvas>',
    '<div id="heatIndexEmpty" class="heat-empty" hidden></div>',
    '<div id="heatIndexHint" class="heat-hint" role="tooltip" hidden></div></div>',
    '<div class="heat-method">',
    '<p id="heatMethodSummary"><strong>热度指数（0–100 分）</strong> 先按渠道和记录类型计算命中占比，再用采集量相近的共同样本更新指数。共同样本缺少该曲线的证据时沿用上次指数。</p>',
    '<p>● 该曲线在此时段有对应证据　○ 此时段无对应证据　双击曲线可独显</p>',
    '<details><summary>查看计算公式与采样口径</summary>',
    '<p>讨论统计讨论帖和评论，需求统计经规则认定的需求证据，生产统计有源站时间的产品上架、版本发布和服务发布。生产的样本只含信号。</p>',
    '<ol>',
    '<li><strong>选共同样本。</strong> 每个渠道的信号与评论分组。按小时每组至少 1 条信号或 2 条评论，按日至少 3 条信号或 12 条评论，按周门槛为日门槛的 7 倍。两期都达到门槛，且同组样本量相差不超过两倍时，该组参与比较。未结束的时段沿用上次指数。</li>',
    '<li><strong>算加权占比。</strong> 组内占比 = 命中条数 ÷ 组内样本条数。命中指记录符合当前热度指标及品类或产品。各组按最低样本量加权平均（周沿用日权重），得到 <var>S</var>。令 <var>p</var> = 0.01 + 0.98 × <var>S</var>，避免端点除零，再算样本胜算 <var>R</var> = <var>p</var> ÷ (1 − <var>p</var>)。</li>',
    '<li><strong>接续指数。</strong> 所选范围内首次有可用样本且有命中的时段，指数从 100 × <var>p</var> 起算。此后令前次指数为 <var>I</var>，将上一期和本期的共同组各算一次 <var>R</var>。更新后的胜算 = <var>I</var> ÷ (100 − <var>I</var>) × (<var>R</var><sub>本期</sub> ÷ <var>R</var><sub>前期</sub>)。本期指数 = 100 × 更新后的胜算 ÷ (1 + 更新后的胜算)。</li>',
    '</ol><p>品类曲线的一期峰值同时高出相邻两期至少 5 分、至少 35%，且仅有一个渠道、同一产品或帖子占该期证据的至少八成时，峰值降到相邻两期中的较高值。悬停可查看原值和证据。</p></details></div>',
    '</section></div></section>',
    '<section class="inspector heat-evidence"><div class="heat-heading"><h3>对应证据</h3>',
    '<div class="heat-controls"><label>时段 <select id="heatPeriod"></select></label>',
    '<label id="heatEvidenceMetricControl">指标 <select id="heatMetric"></select></label>',
    '<label id="heatEvidenceCategoryControl">品类 <select id="heatEvidenceCategory"></select></label></div></div>',
    '<p id="heatEvidenceSummary" aria-live="polite"></p><ul id="heatEvidenceList"></ul>',
    '<button class="btn" id="heatMore" type="button" hidden>显示更多</button></section>',
  ].join('');
  const el = id => document.getElementById(id);
  const range = el('heatRange'), grain = el('heatGrain'), category = el('heatCategory'), product = el('heatProduct');
  const dateSelect = el('heatPeriod'), metricSelect = el('heatMetric');
  const comparisonMetric = el('heatCompareMetric'), evidenceCategory = el('heatEvidenceCategory');
  const legend = el('heatLegend'), showAll = el('heatShowAll');
  const countPlot = {chart: el('heatChart'), hint: el('heatHint'), empty: el('heatEmpty'), periods: []};
  const indexPlot = {chart: el('heatIndexChart'), hint: el('heatIndexHint'), empty: el('heatIndexEmpty'), periods: []};
  const plots = [countPlot, indexPlot];
  const unknownButton = el('heatUndated'), more = el('heatMore');
  const allRecords = new Map(DATA.signals.map(row => [row.display_id, row]));
  const productChoices = Object.entries(data.products).sort((a, b) => a[1].name.localeCompare(b[1].name, 'zh-CN'));
  const categoryStyles = Object.fromEntries(data.categories.map((name, index) => [name, {
    color: HEAT_CATEGORY_COLORS[index % HEAT_CATEGORY_COLORS.length],
    dash: [[], [6, 3], [2, 3]][index % 3],
  }]));
  const hiddenCategories = new Set();
  let periods = [], rawChartPeriods = [], undated = [], active = -1, hover = null, hoveredLine = '';
  let comparing = false, isolatedMetric = '', showUndated = false, limit = 20;

  const option = (value, label) => new Option(label, value);
  category.replaceChildren(option('', '全部品类同图'), ...data.categories.map(name => option(name, name)));
  for (const select of [metricSelect, comparisonMetric]) {
    select.replaceChildren(...HEAT_KEYS.map(key => option(key, HEAT_METRICS[key].countLabel)));
  }
  evidenceCategory.replaceChildren(option('', '全部品类'), ...data.categories.map(name => option(name, name)));

  const selectedMetric = () => comparing ? comparisonMetric.value : metricSelect.value;

  function visibleStyles() {
    if (comparing) return Object.fromEntries(Object.entries(categoryStyles)
      .filter(([name]) => !hiddenCategories.has(name)));
    return isolatedMetric ? {[isolatedMetric]: HEAT_METRICS[isolatedMetric]} : HEAT_METRICS;
  }

  function draw() {
    const styles = visibleStyles();
    const keys = Object.keys(styles);
    for (const plot of plots) {
      plot.axes = drawHeatChart(plot.chart, plot.periods, showUndated ? -1 : active, hover, styles, hoveredLine, plot === countPlot);
      plot.empty.hidden = plot.periods.some(period => keys.some(key => period.series[key].count !== null));
      if (!plot.empty.hidden) plot.empty.textContent = keys.length ? '当前范围的可比样本不足，可在下方查看原始证据'
        : '请选择要显示的品类';
    }
  }

  function updateLegend() {
    legend.hidden = !comparing && !isolatedMetric;
    showAll.disabled = comparing ? !hiddenCategories.size : !isolatedMetric;
    for (const button of legend.querySelectorAll('[data-category]')) {
      button.setAttribute('aria-pressed', String(!hiddenCategories.has(button.dataset.category)));
    }
  }

  function showOnly(key) {
    if (comparing) {
      hiddenCategories.clear();
      for (const other of data.categories) if (other !== key) hiddenCategories.add(other);
    } else {
      isolatedMetric = key;
    }
    hoveredLine = '';
    for (const plot of plots) plot.hint.hidden = true;
    updateLegend();
  }

  function renderLegend() {
    if (!comparing) {
      legend.replaceChildren(showAll);
      updateLegend();
      return;
    }
    const totals = data.categories.map(name => {
      const total = rawChartPeriods.reduce((sum, period) => sum + period.series[name].refs.length, 0);
      return {name, total};
    }).sort((a, b) => (b.total ?? -1) - (a.total ?? -1));
    const buttons = totals.map(({name, total}) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn heat-legend-item';
      button.title = '单击切换显示，双击仅显示此品类';
      button.dataset.category = name;
      button.style.setProperty('--heat-color', categoryStyles[name].color);
      const label = document.createElement('span');
      label.textContent = name;
      const count = document.createElement('small');
      count.textContent = total?.toLocaleString('zh-CN') ?? '—';
      button.append(label, count);
      button.onclick = event => {
        if (event.detail > 1) return;
        if (hiddenCategories.has(name)) hiddenCategories.delete(name);
        else hiddenCategories.add(name);
        updateLegend();
        draw();
      };
      button.ondblclick = () => {
        showOnly(name);
        draw();
      };
      return button;
    });
    legend.replaceChildren(showAll, ...buttons);
    updateLegend();
  }

  function updateProducts() {
    product.replaceChildren(option('', '全部产品'), ...productChoices
      .filter(([, item]) => !category.value || item.category === category.value)
      .map(([key, item]) => option(key, item.name.length > 55 ? item.name.slice(0, 55) + '…' : item.name)));
  }

  function showEvidence() {
    const period = periods[active];
    const metric = selectedMetric();
    const scopedCategory = comparing ? evidenceCategory.value : '';
    const series = scopedCategory ? rawChartPeriods[active]?.series[scopedCategory] : period?.series[metric];
    const refs = showUndated ? undated.filter(row => row.metrics.includes(metric)
      && (!scopedCategory || row.category === scopedCategory)) : series?.refs || [];
    const caption = showUndated ? '时间待核实' : period ? heatPeriodLabel(period) : '当前范围';
    const status = refs.length + ' 条' + (!showUndated && series?.count === null ? ' · 覆盖待核实' : '');
    el('heatEvidenceSummary').textContent = [caption, scopedCategory, HEAT_METRICS[metric].countLabel, status].filter(Boolean).join(' · ');
    const list = el('heatEvidenceList');
    list.replaceChildren();
    for (const event of refs.slice(0, limit)) {
      const row = allRecords.get(event.id);
      if (!row) continue;
      const item = document.createElement('li');
      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'btn';
      open.textContent = event.id;
      open.onclick = () => openSnap(recordKey(row));
      const excerpt = document.createElement('span');
      const group = data.products[event.product]?.name || event.category;
      const when = grain.value === 'hour' && event.timestamp ? heatHour(Date.parse(event.timestamp)) : event.day;
      excerpt.textContent = [event.release, when, group, signalExcerpt(
        row.record_type === 'comment' ? row.content : row.title, 72)].filter(Boolean).join(' · ');
      item.append(open, excerpt);
      const source = sourceLink(row.source_url) || sourceLink(row.parent_url);
      if (source) item.append(evidenceLink(source, '来源'));
      list.append(item);
    }
    more.hidden = refs.length <= limit;
  }

  function selectPeriod(index, metric, unknown = false) {
    active = index;
    showUndated = unknown;
    limit = 20;
    metricSelect.value = metric;
    const selectedValue = unknown ? 'undated' : String(index);
    if (!Array.from(dateSelect.options).some(item => item.value === selectedValue) && periods[index]) {
      dateSelect.add(option(selectedValue, heatPeriodLabel(periods[index]) + '（覆盖待核实）'));
    }
    dateSelect.value = selectedValue;
    unknownButton.setAttribute('aria-pressed', String(unknown));
    showEvidence();
    draw();
  }

  function refresh() {
    const hourly = range.value === '24h';
    const recentDays = range.value === '7' || range.value === '30';
    grain.querySelector('[value="hour"]').hidden = !hourly;
    grain.disabled = hourly || recentDays;
    if (hourly) grain.value = 'hour';
    else if (recentDays || grain.value === 'hour') grain.value = 'day';
    el('heatTimeNote').textContent = (hourly ? '按源站小时' : '按源站日期') +
      '（UTC+8）统计已收录的去重证据。● 有记录　○ 收录 0 条。双击曲线可独显。';
    const scopeCategory = product.value ? data.products[product.value].category : category.value;
    comparing = !scopeCategory && !product.value;
    el('heatCompareControl').hidden = !comparing;
    el('heatEvidenceCategoryControl').hidden = !comparing;
    el('heatEvidenceMetricControl').hidden = comparing;
    const inScope = data.events.filter(event => (!scopeCategory || event.category === scopeCategory)
      && (!product.value || event.product === product.value));
    const coverage = data.coverage.filter(([, c, p]) => p === product.value
      && (c || data.products[p]?.category || '') === scopeCategory)
      .map(([day, , , metric]) => [day, metric]);
    const compareCoverage = comparing ? data.coverage.filter(([, c, p, metric]) =>
      c && !p && metric === comparisonMetric.value).map(([day, c]) => [day, c]) : [];
    const dates = inScope.map(event => event.day).filter(Boolean)
      .concat(coverage.map(([day]) => day), compareCoverage.map(([day]) => day)).sort();
    const reference = Date.parse(data.as_of_time);
    const exported = Number.isFinite(reference) ? reference : Date.now();
    const end = hourly ? new Date(exported).toISOString() : data.as_of;
    const start = hourly ? new Date(exported - HEAT_DAY_MS).toISOString()
      : range.value === 'all' ? dates[0] || data.as_of
        : heatDate(Date.parse(data.as_of) - (Number(range.value) - 1) * HEAT_DAY_MS);
    const inRange = hourly ? inScope.filter(event => {
      const time = Date.parse(event.timestamp);
      return time >= exported - HEAT_DAY_MS && time <= exported;
    }) : inScope.filter(event => event.day >= start && event.day <= end);
    periods = heatPeriods(start, end, grain.value, inRange, coverage);
    const comparison = comparing ? {categories: data.categories, metric: comparisonMetric.value} : null;
    const chartCoverage = comparing ? compareCoverage : coverage;
    rawChartPeriods = comparing ? heatPeriods(start, end, grain.value, inRange, chartCoverage, comparison) : periods;
    countPlot.periods = recordedHeatPeriods(rawChartPeriods);
    indexPlot.periods = calculateHeatIndex(rawChartPeriods, {
      start, end, grain: grain.value, events: data.events, records: allRecords,
      comparisonMetric: comparison?.metric, product: product.value,
    });
    const firstMarketDay = heatDate(exported - HEAT_DAY_MS + MARKET_OFFSET_MS);
    undated = inScope.filter(event => !event.day || (hourly && !event.timestamp && event.day >= firstMarketDay));
    el('heatTotals').innerHTML = HEAT_KEYS.map(key => {
      const metric = HEAT_METRICS[key];
      const total = inRange.filter(event => event.metrics.includes(key)).length;
      return '<div style="--heat-color:' + metric.color + '"><span>' + metric.countLabel +
        '</span><strong>' + total.toLocaleString('zh-CN') + ' 条</strong></div>';
    }).join('');
    const hasData = period => Object.values(period.series).some(series => series.count !== null);
    const available = rawChartPeriods.flatMap((period, i) => hasData(period) ? [i] : []);
    dateSelect.replaceChildren(...available.map(i => option(String(i), heatPeriodLabel(periods[i]))));
    if (undated.length) dateSelect.add(option('undated', '时间待核实'));
    unknownButton.textContent = '时间待核实 ' + undated.length.toLocaleString('zh-CN') + ' 条';
    unknownButton.disabled = !undated.length;
    hover = null;
    hoveredLine = '';
    for (const plot of plots) plot.hint.hidden = true;
    renderLegend();
    const index = available.at(-1) ?? periods.length - 1;
    const metric = comparing ? comparisonMetric.value
      : isolatedMetric || HEAT_KEYS.find(key => periods[index]?.series[key].refs.length) || 'discussion';
    selectPeriod(index, metric);
  }

  function bindPlot(plot) {
    const {chart, hint} = plot;
    const labelFor = key => plot === countPlot ? HEAT_METRICS[key].countLabel : HEAT_METRICS[key].name;
    function location(event) {
      const axes = plot.axes;
      if (!axes) return null;
      const rect = chart.getBoundingClientRect();
      const x = event.clientX - rect.left, y = event.clientY - rect.top;
      if (x < axes.left - 6 || x > axes.right + 6 || y < axes.top - 8 || y > axes.bottom + 8) return null;
      const index = Math.min(periods.length - 1, Math.max(0,
        Math.round((x - axes.left) * (periods.length - 1) / (axes.right - axes.left))));
      const series = plot.periods[index].series;
      const preferred = comparing ? evidenceCategory.value : metricSelect.value;
      const candidates = Object.keys(visibleStyles()).filter(key => series[key].count !== null);
      candidates.sort((a, b) => Math.abs(axes.y(series[a].count) - y) - Math.abs(axes.y(series[b].count) - y)
        || Number(b === preferred) - Number(a === preferred));
      return {index, key: candidates[0] || preferred, x, y, width: rect.width};
    }

    chart.addEventListener('pointermove', event => {
      const previous = hover;
      const previousLine = hoveredLine;
      const hit = location(event);
      if (!hit) {
        hint.hidden = true;
        hover = null;
        hoveredLine = '';
        if (previous !== null) draw();
        return;
      }
      const period = plot.periods[hit.index];
      hover = hit.index;
      const series = period.series[hit.key];
      hoveredLine = comparing && series && series.count !== null ? hit.key : '';
      const evidence = rawChartPeriods[hit.index].series[hit.key]?.refs || [];
      const contributors = heatContributors(evidence, data.products);
      const fields = comparing
        ? [[hit.key || '品类对比', series, true]]
        : Object.keys(visibleStyles()).map(key => [labelFor(key), period.series[key], key === hit.key]);
      const heading = heatPeriodLabel(period) + (comparing ? ' · ' + labelFor(selectedMetric()) : '');
      const formatValue = count => count.toLocaleString('zh-CN', {maximumFractionDigits: 2}) + (plot === countPlot ? ' 条' : ' 分');
      hint.innerHTML = '<strong>' + esc(heading) + '</strong>' + fields.map(([label, point, focused]) =>
        '<div class="' + (focused ? 'heat-hint-active' : '') + '">' + esc(label) + ' ' +
        (point?.count == null ? '可比样本不足' : formatValue(point.count)) +
        (point?.carried ? '（沿用）' : '') + (point?.peak != null ? '（尖峰原值 ' + formatValue(point.peak) + '）' : '') +
        '</div>').join('') + (hit.key ? '<small>对应证据 ' + evidence.length.toLocaleString('zh-CN') + ' 条</small>' : '') +
        contributors.map(([name, count]) =>
        '<small>' + esc(name) + ' · ' + count + '</small>').join('');
      hint.style.left = Math.max(8, Math.min(hit.x + 12, hit.width - 250)) + 'px';
      hint.style.top = Math.max(5, hit.y - 64) + 'px';
      hint.hidden = false;
      if (previous !== hover || previousLine !== hoveredLine) draw();
    });
    chart.addEventListener('pointerleave', () => {
      hint.hidden = true;
      hover = null;
      hoveredLine = '';
      draw();
    });
    chart.addEventListener('click', event => {
      if (event.detail > 1) return;
      const hit = location(event);
      if (!hit) return;
      if (comparing) evidenceCategory.value = hit.key;
      selectPeriod(hit.index, comparing ? comparisonMetric.value : hit.key);
    });
    chart.addEventListener('dblclick', event => {
      const hit = location(event);
      if (!hit) return;
      const key = heatCurveAt(plot.periods, plot.axes, visibleStyles(), hit.x, hit.y, hit.key);
      if (!key) return;
      showOnly(key);
      if (comparing) evidenceCategory.value = key;
      selectPeriod(hit.index, comparing ? comparisonMetric.value : key);
    });
    chart.addEventListener('keydown', event => {
      const delta = {ArrowLeft: -1, ArrowRight: 1, Enter: 0}[event.key];
      if (delta === undefined) return;
      event.preventDefault();
      selectPeriod(Math.max(0, Math.min(periods.length - 1, (hover ?? active) + delta)), selectedMetric());
    });
  }

  showAll.onclick = () => {
    if (comparing) hiddenCategories.clear();
    else isolatedMetric = '';
    updateLegend();
    draw();
  };
  range.onchange = grain.onchange = refresh;
  comparisonMetric.onchange = refresh;
  product.onchange = () => { isolatedMetric = ''; refresh(); };
  category.onchange = () => { isolatedMetric = ''; updateProducts(); refresh(); };
  metricSelect.onchange = evidenceCategory.onchange = () => { limit = 20; showEvidence(); };
  dateSelect.onchange = () => {
    const unknown = dateSelect.value === 'undated';
    selectPeriod(unknown ? active : Number(dateSelect.value), selectedMetric(), unknown);
  };
  unknownButton.onclick = () => {
    const metric = comparing ? comparisonMetric.value : HEAT_KEYS.find(key => undated.some(event => event.metrics.includes(key)));
    selectPeriod(active, metric || 'discussion', true);
  };
  more.onclick = () => { limit += 20; showEvidence(); };
  updateProducts();
  refresh();
  const resize = new ResizeObserver(draw);
  for (const plot of plots) {
    bindPlot(plot);
    resize.observe(plot.chart);
  }
}
