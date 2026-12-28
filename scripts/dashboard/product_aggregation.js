const PRODUCT_FLOW_MODES = {
  feedback: {label: '用户反馈', empty: '当前数据没有可用的用户反馈。'},
  profile: {label: '用户画像', empty: '当前数据没有用户评论。含评论的本地工作台可以查看画像覆盖。'},
  competitors: {label: '竞品线索', empty: '当前数据没有可关联的产品目录。'},
};
const PRODUCT_FLOW_CATALOGS = {
  'App Store': {host: 'apps.apple.com', path: /\/id(\d+)\/?$/, kind: '同类应用', id: 'App ID'},
  'Google Play': {host: 'play.google.com', kind: '同类应用', id: '应用包名'},
  'Steam': {host: 'store.steampowered.com', path: /^\/app\/(\d+)(?:\/|$)/, kind: '同类游戏', id: 'Steam App ID'},
  'TapTap': {host: 'www.taptap.cn', path: /^\/app\/(\d+)(?:\/|$)/, kind: '同类游戏', id: 'TapTap ID'},
  'Notion 模板': {host: 'www.notion.com', path: /^\/templates\/([\w-]+)\/?$/, kind: '同类模板', id: '模板'},
  '京东服务': {host: 'item.jd.com', path: /^\/(\d+)\.html$/, kind: '同类服务', id: '商品 ID'},
  '闲鱼': {host: 'www.goofish.com', kind: '同类服务', id: '商品 ID'},
};
const PRODUCT_FLOW_PAGE_SIZE = 18;
const PRODUCT_DETAIL_PAGE_SIZE = 8;

function productFlowCatalog(row) {
  if (row.record_type === 'comment' || /^(AppStore中国区差评|B站评论区痛点)/.test(row.channel)) return null;
  const channel = channelLabel(row.channel);
  const definition = PRODUCT_FLOW_CATALOGS[channel];
  if (!definition || !sourceLink(row.source_url)) return null;
  if (channel === '闲鱼' && row.market?.segment !== 'virtual_service') return null;
  const url = new URL(row.source_url);
  if (url.hostname !== definition.host) return null;
  if (channel === 'Google Play' && url.pathname !== '/store/apps/details') return null;
  if (channel === '闲鱼' && url.pathname !== '/item') return null;
  const id = definition.path ? url.pathname.match(definition.path)?.[1] : url.searchParams.get('id');
  return id ? {channel, kind: definition.kind, id, idLabel: definition.id, key: `${channel}:${id}`} : null;
}

function productFlowFeedback(row) {
  const legacy = /^(AppStore中国区差评|B站评论区痛点)/.test(row.channel);
  if (row.record_type !== 'comment' && !legacy && row.market?.role !== 'buyer_feedback') return '';
  if (row.market?.paid_evidence) return '付费反馈';
  if (row.intents?.length) return row.intents[0];
  if (row.counts_as_demand) return '独立需求反馈';
  const rating = (row.metric_primary || '').match(/(?:^|\s)([1-5])\s*星/);
  if (rating) return Number(rating[1]) <= 2 ? '负面评价' : Number(rating[1]) >= 4 ? '正面评价' : '中间评分';
  if (row.metric_primary === '推荐') return '正面评价';
  if (row.metric_primary === '不推荐') return '负面评价';
  return ['正面', '负面', '褒贬并存'].includes(row.stance) ? row.stance : '未标注意图';
}

function productFlowProfile(row, field) {
  const tag = row.profile_tags?.[field];
  return tag?.source && cleanText(tag.value) ? cleanText(tag.value) : '未知';
}

function indexProductAggregation(records) {
  const entries = new Map();
  const products = new Map();
  for (const row of records) {
    if (row.is_noise || row.verified_wechat === false || ['noise', 'promotional', 'unverified'].includes(row.evidence_status)) continue;
    const key = recordKey(row);
    if (entries.has(key)) continue;
    const group = row.classification || {};
    const catalog = productFlowCatalog(row);
    const entry = {
      key, row, catalog, product: group.product_id || '',
      source: channelLabel(row.channel) || '未知渠道',
      form: group.topic || group.category || '待分类',
      time: Date.parse(row.source_published_at) || 0,
    };
    entries.set(key, entry);
    if (catalog && entry.product && !products.has(entry.product)) products.set(entry.product, entry);
  }
  for (const entry of entries.values()) {
    entry.related = entry.catalog ? entry : products.get(entry.product);
  }
  return [...entries.values()];
}

function productFlowView(entries, mode, field) {
  const view = [];
  for (const entry of entries) {
    const {row} = entry;
    const right = mode === 'profile' ? (row.record_type === 'comment' ? productFlowProfile(row, field) : '')
      : mode === 'feedback' ? productFlowFeedback(row) : entry.related?.catalog.kind;
    if (right) view.push({entry, path: [entry.source, entry.form, right]});
  }
  return view;
}

function productFlowCounts(labels) {
  const totals = new Map();
  for (const label of labels) totals.set(label, (totals.get(label) || 0) + 1);
  return [...totals].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh-CN'));
}

function summarizeProductShape(entries) {
  const groups = new Map();
  for (const entry of entries) {
    const key = entry.product || entry.related?.catalog.key || '';
    if (!groups.has(key)) groups.set(key, {key, name: cleanText(entry.row.classification?.product_name), entries: [], catalog: null, comments: 0});
    const group = groups.get(key);
    group.entries.push(entry);
    group.comments += Number(entry.row.record_type === 'comment');
    if (!group.catalog && entry.related) group.catalog = entry.related;
  }
  for (const group of groups.values()) {
    if (group.catalog) group.name = cleanText(group.catalog.row.title) || group.name;
    group.name ||= group.key ? group.key : '尚未关联具体产品';
  }
  return [...groups.values()].sort((a, b) => Number(Boolean(b.key)) - Number(Boolean(a.key)) ||
    b.entries.length - a.entries.length || a.name.localeCompare(b.name, 'zh-CN'));
}

function buildProductFlow(view) {
  const counts = [12, 9, 9].map((limit, column) => new Set(productFlowCounts(view.map(item => item.path[column]))
    .slice(0, limit).map(([label]) => label)));
  const other = ['其余渠道', '其余产品形态', '其余分类'];
  const routed = view.map(item => ({...item, path: item.path.map((label, column) => counts[column].has(label) ? label : other[column])}));
  const columns = counts.map((_, column) => productFlowCounts(routed.map(item => item.path[column]))
    .map(([name, total], index) => ({name, total, column, index})));
  const maps = columns.map(nodes => new Map(nodes.map(node => [node.name, node])));
  const links = [0, 1].map(column => {
    const pairs = new Map();
    for (const {path} of routed) {
      const from = maps[column].get(path[column]), to = maps[column + 1].get(path[column + 1]);
      const key = `${from.index}/${to.index}`;
      if (!pairs.has(key)) pairs.set(key, {from, to, total: 0});
      pairs.get(key).total++;
    }
    return [...pairs.values()].sort((a, b) => a.from.index - b.from.index || a.to.index - b.to.index);
  });
  return {columns, links, rows: routed};
}

function productFlowPositions(graph) {
  const scale = 255 / graph.rows.length;
  const gap = 29;
  const height = 280 + Math.max(...graph.columns.map(column => column.length)) * gap;
  for (const column of graph.columns) {
    let y = (height - (255 + (column.length - 1) * gap)) / 2;
    for (const node of column) {
      node.y = y;
      node.height = node.total * scale;
      y += node.height + gap;
    }
  }
  for (const links of graph.links) {
    const fromOffsets = new Map(), toOffsets = new Map();
    for (const link of links) {
      link.height = link.total * scale;
      link.start = fromOffsets.get(link.from) || link.from.y;
      link.end = toOffsets.get(link.to) || link.to.y;
      fromOffsets.set(link.from, link.start + link.height);
      toOffsets.set(link.to, link.end + link.height);
    }
  }
  return height;
}

function paintProductFlow(canvas, graph, focus) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const x = [width * .21, width * .50, width * .79];
  const color = node => HEAT_CATEGORY_COLORS[node.index % HEAT_CATEGORY_COLORS.length];
  for (const links of graph.links) {
    for (const {from, to, start, end, height: size} of links) {
      const left = x[from.column] + 4, right = x[to.column] - 4, mid = (left + right) / 2;
      ctx.globalAlpha = focus ? (focus === from || focus === to ? .7 : .08) : .33;
      ctx.fillStyle = color(from.column === 1 ? from : to);
      ctx.beginPath();
      ctx.moveTo(left, start);
      ctx.bezierCurveTo(mid, start, mid, end, right, end);
      ctx.lineTo(right, end + size);
      ctx.bezierCurveTo(mid, end + size, mid, start + size, left, start + size);
      ctx.closePath();
      ctx.fill();
    }
  }
  ctx.globalAlpha = 1;
  for (const node of graph.columns.flat()) {
    ctx.fillStyle = node.column === 1 ? color(node) : '#87a5b9';
    ctx.fillRect(x[node.column] - 4, node.y, 8, node.height);
  }
}

function locateProductFlowRecord(row) {
  switchTab('tab-signals');
  for (const id of ['chSelect', 'audSelect', 'commentIntentSelect', 'commentTopicSelect']) {
    const control = document.getElementById(id);
    if (control) control.value = '';
  }
  document.getElementById('noiseSelect').value = 'all';
  document.getElementById('qInput').value = displayedId(row);
  const type = row.record_type || 'signal';
  const option = document.querySelector(`#recordViews button[data-record-type="${type}"]`);
  if (option) selectRecordView(option);
  else { SIG_PAGE = 1; filterRows(); }
  document.getElementById('qInput').focus();
}

function renderProductAggregation() {
  const root = document.getElementById('tab-product-aggregation');
  if (root.firstElementChild) return;
  const entries = indexProductAggregation(DATA.signals || []);
  root.innerHTML = `<section class="desk-panel product-flow-panel">
    <div class="product-flow-heading"><h2>产品聚合图</h2>
      <p>按用途归组。点击中间的产品形态，展开具体产品和反馈。</p></div>
    <div class="heat-controls">
      <label>分析维度 <select id="productFlowMode" aria-label="分析维度">
        ${Object.entries(PRODUCT_FLOW_MODES).map(([key, mode]) => `<option value="${key}">${mode.label}</option>`).join('')}
      </select></label>
      <label id="productFlowProfileControl" hidden>画像字段 <select id="productFlowProfile" aria-label="画像字段">
        ${Object.entries(COMMENT_LABEL_NAMES).map(([key, name]) => `<option value="${key}">${name}</option>`).join('')}
      </select></label>
      <label>产品形态 <select id="productFlowForm" aria-label="产品形态"></select></label>
    </div>
    <p class="product-flow-meta" id="productFlowSummary" aria-live="polite"></p>
    <div class="product-flow-scroll" id="productFlowScroll" tabindex="0" aria-label="桑基图">
      <div class="product-flow-chart">
        <div class="product-flow-columns"><span>市场信息 · 渠道</span><span>产品形态</span><span id="productFlowTerminal"></span></div>
        <div class="product-flow-plot" id="productFlowPlot"><canvas id="productFlowCanvas" aria-hidden="true"></canvas><div id="productFlowNodes"></div></div>
      </div>
    </div>
    <details class="product-shape-detail" id="productShapeDetail" hidden>
      <summary><strong id="productShapeTitle"></strong><span id="productShapeStats"></span></summary>
      <div class="product-shape-body">
        <div>
          <div class="product-shape-controls">
            <input type="search" id="productShapeSearch" aria-label="搜索具体产品" placeholder="搜索产品名、平台或 ID">
            <button type="button" class="btn" id="productShapeReset" hidden>清除产品筛选</button>
          </div>
          <ul class="product-shape-list" id="productShapeList" aria-label="具体产品"></ul>
          <button type="button" class="btn" id="productShapeMore" hidden>查看更多产品</button>
        </div>
        <div class="product-shape-feedback">
          <h4 id="productShapeFocus">形态汇总</h4>
          <p class="product-flow-meta" id="productShapeFocusStats"></p>
          <div id="productShapeLinks"></div>
          <h4>主要反馈</h4>
          <div id="productShapeFeedback" class="product-shape-chips" role="group" aria-label="按反馈筛选证据"></div>
        </div>
      </div>
    </details>
    <section class="product-flow-detail" id="productFlowDetail" aria-labelledby="productFlowDetailHeading">
      <div class="product-flow-detail-heading"><h3 id="productFlowDetailHeading">关联证据</h3>
        <label>查看 <select id="productFlowDetailKind" aria-label="关联记录类型">
          <option value="all">全部关联记录</option><option value="signal">信号</option>
          <option value="comment">评论</option><option value="catalog">同类产品目录</option>
        </select></label></div>
      <p class="product-flow-meta" id="productFlowDetailSummary" aria-live="polite"></p>
      <ul class="product-flow-list" id="productFlowEvidence"></ul>
      <div class="product-flow-pagination" id="productFlowPagination">
        <button type="button" class="btn" id="productFlowPrev">上一页</button>
        <span id="productFlowPage"></span><button type="button" class="btn" id="productFlowNext">下一页</button>
      </div>
    </section>
  </section>`;

  const el = id => document.getElementById(id);
  const mode = el('productFlowMode'), profile = el('productFlowProfile'), form = el('productFlowForm');
  const plot = el('productFlowPlot'), canvas = el('productFlowCanvas'), nodes = el('productFlowNodes');
  const kind = el('productFlowDetailKind'), evidence = el('productFlowEvidence');
  const prev = el('productFlowPrev'), next = el('productFlowNext');
  const shapePanel = el('productShapeDetail'), shapeSearch = el('productShapeSearch');
  const shapeList = el('productShapeList'), shapeMore = el('productShapeMore');
  let graph = null, selection = null, hovered = null, page = 1;
  let shapeRecords = [], products = [], product = null, feedback = '', visibleProducts = PRODUCT_DETAIL_PAGE_SIZE;
  const format = number => number.toLocaleString('zh-CN');
  const draw = () => { if (graph?.rows.length) paintProductFlow(canvas, graph, hovered || selection); };

  function chartRecords() {
    return graph.rows.filter(item => !selection || item.path[selection.column] === selection.name).map(item => item.entry);
  }

  function detailList() {
    const records = chartRecords();
    const scoped = product?.entries || shapeRecords;
    if (kind.value === 'all' && !product && !feedback) return records;
    if (kind.value === 'catalog') {
      const shapes = new Set(records.map(entry => entry.form));
      const candidates = product ? product.entries.map(entry => entry.related).filter(Boolean)
        : entries.filter(entry => entry.catalog && shapes.has(entry.form));
      const products = new Map();
      for (const entry of candidates) products.set(entry.catalog.key, entry);
      return [...products.values()];
    }
    const matches = shapePanel.hidden ? records : scoped;
    return matches.filter(({row}) => (kind.value === 'all' || (row.record_type || 'signal') === kind.value) &&
      (!feedback || productFlowFeedback(row) === feedback));
  }

  function showProductList() {
    const query = cleanText(shapeSearch.value).toLocaleLowerCase();
    const available = products.filter(item => {
      const catalog = item.catalog?.catalog;
      return [item.name, catalog?.id, catalog?.channel].join(' ').toLocaleLowerCase().includes(query);
    });
    const rows = available.slice(0, visibleProducts).map((item, index) => {
      const row = document.createElement('li');
      const catalog = item.catalog?.catalog;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'product-shape-choice';
      button.setAttribute('aria-pressed', String(item === product));
      button.innerHTML = `<strong>${esc(item.name)}</strong><small>${[
        catalog && `${catalog.channel} · ${catalog.idLabel} ${catalog.id}`,
        `${format(item.entries.length - item.comments)} 条信号 · ${format(item.comments)} 条评论`,
      ].filter(Boolean).map(esc).join(' · ')}</small>`;
      button.onclick = () => {
        selectProduct(item === product ? null : item);
        shapeList.querySelectorAll('button')[index]?.focus({preventScroll: true});
      };
      row.append(button);
      return row;
    });
    shapeList.replaceChildren(...rows);
    if (!rows.length) {
      const empty = document.createElement('li');
      empty.textContent = '没有匹配的产品。';
      shapeList.append(empty);
    }
    const remaining = available.length - visibleProducts;
    shapeMore.hidden = remaining <= 0;
    if (remaining > 0) shapeMore.textContent = `查看更多产品（剩余 ${format(remaining)} 项）`;
  }

  function showProductFeedback() {
    const rows = product?.entries || shapeRecords;
    const list = el('productShapeFeedback');
    el('productShapeFocus').textContent = product?.name || '形态汇总';
    const demand = rows.filter(({row}) => row.counts_as_demand === true).length;
    const paid = rows.filter(({row}) => row.market?.paid_evidence === true).length;
    el('productShapeFocusStats').textContent = `${format(demand)} 条独立需求 · ${format(paid)} 条有付费依据`;
    const links = el('productShapeLinks');
    links.replaceChildren();
    const source = sourceLink(product?.catalog?.row.source_url);
    if (source) links.append(evidenceLink(source, `${product.catalog.source} 产品页`));
    const counts = productFlowCounts(rows.map(({row}) => productFlowFeedback(row))
      .filter(value => value && value !== '未标注意图')).slice(0, 8);
    list.replaceChildren(...counts.map(([label, count]) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn';
      button.textContent = `${label} ${format(count)}`;
      button.setAttribute('aria-pressed', String(feedback === label));
      button.onclick = () => {
        feedback = feedback === label ? '' : label;
        kind.value = 'all';
        page = 1;
        for (const choice of list.querySelectorAll('button')) {
          choice.setAttribute('aria-pressed', String(Boolean(feedback) && choice === button));
        }
        showDetails();
      };
      return button;
    }));
    if (!counts.length) list.textContent = '当前没有已识别的反馈。';
  }

  function selectProduct(item) {
    product = item;
    feedback = '';
    page = 1;
    kind.value = 'all';
    el('productShapeReset').hidden = !product;
    showProductList();
    showProductFeedback();
    showDetails();
  }

  function renderShapeDetails() {
    product = null;
    feedback = '';
    const shape = selection?.column === 1 ? selection.name : (!selection && form.value);
    shapePanel.hidden = !shape;
    shapeRecords = [];
    if (!shape) return;
    const forms = new Set(chartRecords().map(entry => entry.form));
    shapeRecords = entries.filter(entry => forms.has(entry.form));
    products = summarizeProductShape(shapeRecords);
    const comments = products.reduce((sum, item) => sum + item.comments, 0);
    const known = products.filter(item => item.key).length;
    el('productShapeTitle').textContent = shape;
    el('productShapeStats').textContent = `${format(known)} 个具体产品 · ${format(shapeRecords.length - comments)} 条信号 · ${format(comments)} 条评论`;
    el('productShapeReset').hidden = true;
    shapeSearch.value = '';
    visibleProducts = PRODUCT_DETAIL_PAGE_SIZE;
    showProductList();
    showProductFeedback();
    shapePanel.open = true;
  }

  function evidenceRow(entry) {
    const {row} = entry;
    const catalog = entry.related?.catalog;
    const heading = row.record_type === 'comment' ? signalExcerpt(row.content, 115) : cleanText(row.title);
    const profileTag = mode.value === 'profile' ? row.profile_tags?.[profile.value] : null;
    const source = sourceLink(row.source_url);
    const item = document.createElement('li');
    item.innerHTML = `<div><strong>${esc(heading || row.title)}</strong>
      <small>${[displayedId(row), entry.source, entry.form, catalog && `${catalog.idLabel} ${catalog.id}`,
        row.source_published_at?.slice(0, 10), profileTag?.source && `${profileTag.value} · ${profileTag.source}`].filter(Boolean).map(esc).join(' · ')}</small></div>
      <div class="product-flow-actions"><button type="button" class="btn">查看证据</button><button type="button" class="btn">定位记录</button></div>`;
    const actions = item.lastElementChild;
    actions.firstElementChild.onclick = () => openSnap(entry.key);
    actions.lastElementChild.onclick = () => locateProductFlowRecord(row);
    if (source) actions.append(evidenceLink(source, '源站'));
    return item;
  }

  function showDetails() {
    const list = detailList().sort((a, b) => b.time - a.time || recordIdOrder.compare(displayedId(a.row), displayedId(b.row)));
    const total = Math.max(1, Math.ceil(list.length / PRODUCT_FLOW_PAGE_SIZE));
    page = Math.max(1, Math.min(page, total));
    el('productFlowDetailSummary').textContent = [selection?.name || form.value || '全部产品形态',
      product?.name, feedback, `${format(list.length)} 条`].filter(Boolean).join(' · ');
    evidence.replaceChildren(...list.slice((page - 1) * PRODUCT_FLOW_PAGE_SIZE, page * PRODUCT_FLOW_PAGE_SIZE).map(evidenceRow));
    if (!list.length) {
      const empty = document.createElement('li');
      empty.textContent = '该范围暂无关联记录。';
      evidence.append(empty);
    }
    prev.disabled = page === 1;
    next.disabled = page >= total;
    el('productFlowPagination').hidden = total <= 1;
    el('productFlowPage').textContent = `第 ${page} / ${total} 页`;
  }

  function setNode(node) {
    selection = selection === node ? null : node;
    page = 1;
    for (const button of nodes.querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(selection?.button === button));
    }
    draw();
    renderShapeDetails();
    showDetails();
  }

  function renderGraph(resetForms) {
    const view = productFlowView(entries, mode.value, profile.value);
    if (resetForms) {
      const previous = form.value;
      form.replaceChildren(new Option('全部产品形态', ''), ...productFlowCounts(view.map(({entry}) => entry.form))
        .map(([label, count]) => new Option(`${label}（${format(count)}）`, label)));
      if ([...form.options].some(option => option.value === previous)) form.value = previous;
    }
    const rows = form.value ? view.filter(({entry}) => entry.form === form.value) : view;
    graph = buildProductFlow(rows);
    selection = hovered = null;
    page = 1;
    const terminal = PRODUCT_FLOW_MODES[mode.value].label;
    el('productFlowTerminal').textContent = mode.value === 'profile' ? `${terminal} · ${COMMENT_LABEL_NAMES[profile.value]}` : terminal;
    el('productFlowProfileControl').hidden = mode.value !== 'profile';
    el('productFlowScroll').hidden = !rows.length;
    el('productFlowDetail').hidden = !rows.length;
    nodes.replaceChildren();
    renderShapeDetails();
    if (!rows.length) {
      el('productFlowSummary').textContent = PRODUCT_FLOW_MODES[mode.value].empty;
      return;
    }
    const summary = [`${format(rows.length)} 条记录`, `${productFlowCounts(rows.map(({entry}) => entry.form)).length} 种产品形态`];
    if (mode.value === 'profile') {
      const known = rows.filter(({path}) => path[2] !== '未知').length;
      summary.push(`${COMMENT_LABEL_NAMES[profile.value]}覆盖 ${format(known)} / ${format(rows.length)}（${(100 * known / rows.length).toFixed(1)}%）`);
    }
    if (mode.value === 'competitors') {
      summary.push(`${format(new Set(rows.map(({entry}) => entry.related.catalog.key)).size)} 个目录产品`);
    }
    el('productFlowSummary').textContent = summary.join(' · ');
    plot.style.height = `${productFlowPositions(graph)}px`;
    for (const node of graph.columns.flat()) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'product-flow-node';
      button.dataset.column = String(node.column);
      button.style.top = `${node.y + node.height / 2}px`;
      button.dataset.label = node.name;
      button.title = `${node.name} · ${format(node.total)} 条`;
      button.setAttribute('aria-pressed', 'false');
      button.innerHTML = `<span>${esc(node.name)}</span><small>${format(node.total)}</small>`;
      node.button = button;
      button.onclick = () => setNode(node);
      button.onpointerenter = button.onfocus = () => { hovered = node; draw(); };
      button.onpointerleave = button.onblur = () => { hovered = null; draw(); };
      nodes.append(button);
    }
    draw();
    showDetails();
  }

  mode.value = DATA.comment_coverage ? 'feedback' : 'competitors';
  mode.onchange = profile.onchange = () => renderGraph(true);
  form.onchange = () => renderGraph(false);
  kind.onchange = () => {
    if (kind.value === 'catalog' && feedback) { feedback = ''; showProductFeedback(); }
    page = 1;
    showDetails();
  };
  shapeSearch.oninput = () => { visibleProducts = PRODUCT_DETAIL_PAGE_SIZE; showProductList(); };
  shapeMore.onclick = () => { visibleProducts += PRODUCT_DETAIL_PAGE_SIZE; showProductList(); };
  el('productShapeReset').onclick = () => { selectProduct(null); shapeSearch.focus(); };
  prev.onclick = () => { page--; showDetails(); };
  next.onclick = () => { page++; showDetails(); };
  new ResizeObserver(draw).observe(plot);
  renderGraph(true);
}
