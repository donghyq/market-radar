const INSTITUTION_PAGES = {
  'tab-economic': ['economic_policies', '经济政策', []],
  'tab-events': ['political_events', '政治事件', []],
};

function institutionPageRows(id) {
  const [table] = INSTITUTION_PAGES[id];
  const rows = DATA.institutions?.[table] || [];
  return rows;
}

function showDashboardNavCounts() {
  const number = new Intl.NumberFormat('zh-CN');
  const sources = {policy:new Set(), enterprise:new Set(ENTERPRISE_TABLES)};
  function addCount(button, total, breakdown = '') {
    const badge = document.createElement('span');
    badge.className = 'nav-record-count';
    badge.textContent = number.format(total);
    if (breakdown) {
      button.title = breakdown;
      button.setAttribute('aria-label',button.textContent.trim()+' '+badge.textContent+'，'+breakdown);
    }
    button.append(' ',badge);
  }
  const nc = DATA.nav_counts || null;
  const records = DATA.signals || [];
  const loadedComments = records.reduce((count,row)=>count+Number(row.record_type==='comment'),0);
  const sigCount = (nc && !window.__MARKET_LOADED__) ? nc.market_signals : (records.length - loadedComments);
  const commentCount = (nc && !window.__COMMENTS_LOADED__) ? nc.market_comments : loadedComments;
  const marketTotal = sigCount + commentCount;
  const marketBreakdown = '信号 '+number.format(sigCount)+
    (DATA.comment_coverage || commentCount ? ' · 评论 '+number.format(commentCount) : '');
  addCount(dashboardNav.querySelector('.nav-primary [data-section="market"]'),marketTotal,marketBreakdown);
  addCount(document.getElementById('navRecords'),marketTotal,marketBreakdown);
  const useInstSummary = Boolean(nc && !window.__INST_LOADED__);
  const jobs=(DATA.institutions?.job_postings || []);
  const surveyYear=DATA.enterprise_directory?.employment?.year;
  const developmentCount=useInstSummary ? nc.directions : (jobs.filter(row=>!surveyYear||employmentDate(row,surveyYear)).length+
    (DATA.institutions?.research_directions || []).filter(row=>row.classification.category!=='产品发布').length);
  addCount(dashboardNav.querySelector('[data-panel="tab-directions"]'),developmentCount);
  addCount(dashboardNav.querySelector('[data-panel="tab-products"]'),useInstSummary ? nc.products : (DATA.enterprise_directory?.products?.length || 0));
  addCount(dashboardNav.querySelector('[data-panel="tab-finance"]'),useInstSummary ? nc.finance : (DATA.institutions?.financial_reports?.length || 0));
  for (const [id,[table]] of Object.entries(INSTITUTION_PAGES)) {
    const button = dashboardNav.querySelector('[data-panel="'+id+'"]');
    sources[button.closest('nav').dataset.section].add(table);
    const tabCnt = useInstSummary ? (id === 'tab-economic' ? nc.economic : id === 'tab-events' ? nc.events : 0) : institutionPageRows(id).length;
    addCount(button,tabCnt);
  }
  for (const [section,tables] of Object.entries(sources)) {
    const total = useInstSummary ? (section === 'policy' ? nc.policy_total : section === 'enterprise' ? nc.enterprise_total : 0) : [...tables].reduce((count,table)=>count+(DATA.institutions?.[table]?.length || 0),0);
    addCount(dashboardNav.querySelector('.nav-primary [data-section="'+section+'"]'),total);
  }
}

function institutionDate(row) {
  return row.occurred_on || row.reference_date || row.published_at || row.updated_on || '';
}

function institutionDateLabel(row) {
  return row.occurred_on ? '发生' : row.reference_date ? '档案所属' : row.published_at ? '发布' : row.updated_on ? '更新' : '';
}

function compactInstitutionRecord(row) {
  const item = document.createElement('li');
  const date = institutionDate(row);
  item.innerHTML = '<div class="inst-event-date"><time datetime="'+esc(date)+'">'+esc(date)+'</time><small>'+
    esc(institutionDateLabel(row))+'</small></div><span>'+esc(row.title)+'</span>';
  const source = sourceLink(row.source_url);
  if (source) item.append(evidenceLink(source, '原文'));
  return item;
}

function renderInstitutionPage(id, requestedPartition) {
  const panel = document.getElementById(id);
  const [table, heading, keys] = INSTITUTION_PAGES[id];
  const policy = ['economic_policies','political_events'].includes(table);
  const directory = policy ? null : enterpriseDirectory();
  const scoped = !policy && enterpriseScope.partition && (!requestedPartition || requestedPartition===enterpriseScope.partition);
  const scopeKey = JSON.stringify(scoped ? [enterpriseScope.partition,enterpriseScope.sector,enterpriseScope.industry,enterpriseScope.company] : []);
  if (panel.childElementCount && (policy || panel.dataset.scope===scopeKey)) return;
  panel.dataset.scope=scopeKey;
  const all = institutionPageRows(id);
  const partitions = {domestic:'国内',international:'国外',unresolved:'待核验'};
  const firmFor = row => directory?.firms.get(directory.firmId(row.entity));
  const partFor = row => firmFor(row)?.partition || row.classification.partition;
  const sizes = Object.fromEntries(Object.keys(partitions).map(k=>[k,all.filter(r=>partFor(r)===k).length]));
  const partition = requestedPartition || (scoped && enterpriseScope.partition) || Object.keys(partitions).find(k=>sizes[k]) || 'domestic';
  const firms = scoped ? new Set(scopedEnterpriseFirms(directory,enterpriseScope).map(firm=>firm.id)) : null;
  const rows = all.filter(r=>partFor(r)===partition && (!firms || firms.has(firmFor(r)?.id)));
  const labels = {region:'地区',entity:'企业',industry:'产业',status:'岗位状态',publisher:'来源'};
  panel.innerHTML = '<section class="inspector institution-page"><div class="inst-heading"><h2>' + heading +
    '</h2><span class="inst-head-count"></span></div><nav class="inst-partitions" aria-label="资料地域">'+
    Object.entries(partitions).filter(([k])=>k!=='unresolved'||sizes[k]).map(([k,v])=>
      '<button type="button" class="btn" data-part="'+k+'" aria-pressed="'+(partition===k)+'">'+v+' '+sizes[k]+'</button>').join('')+
    '</nav>'+(table==='political_events'?
      '<section class="inst-latest-events"><h3>最新 10 条事件</h3><ol class="inst-compact-records"></ol><p hidden>当前范围暂无有日期的事件。</p></section>':'')+
    (table==='economic_policies' && partition==='domestic'?
      '<section class="inst-local-subsidies"><header><h3>小微企业补贴</h3><span class="inst-subsidy-count"></span></header>'+
      '<div class="inst-local-subsidy-list" tabindex="0" role="region" aria-label="小微企业补贴记录">'+
      '<ol class="inst-compact-records"></ol></div><p hidden>当前筛选下没有小微企业补贴记录。</p></section>':'')+
    '<div class="institution-filters"></div>'+
    (['economic_policies','political_events'].includes(table)?'<div class="inst-policy-trends"></div>':'')+
    (['economic_policies','political_events'].includes(table)?'<details class="inst-geo-secondary" open><summary>地图与地域、产业分布</summary><div class="institution-overview"></div></details>':'<div class="institution-overview"></div>')+
    '<div class="inst-list-head"><h3>记录明细</h3><p class="institution-count" aria-live="polite"></p><button type="button" class="btn inst-reset" hidden></button></div>' +
    '<div class="institution-results"></div><button type="button" class="btn">显示更多</button></section>';
  const controls = panel.querySelector('.institution-filters');
  const count = panel.querySelector('.institution-count');
  const results = panel.querySelector('.institution-results');
  const latest = panel.querySelector('.inst-latest-events');
  const subsidies = panel.querySelector('.inst-local-subsidies');
  const more = panel.querySelector('.institution-results + .btn');
  const overview = panel.querySelector('.institution-overview'), reset = panel.querySelector('.inst-reset');
  let selection = null;
  let sector = '';
  let entries = [];
  let stopTimelineResize;
  const facetMap = new Map(rows.map(row=>{
    const facets=institutionFacets(row,table), industry=firmFor(row)?.industry;
    if (industry && industry!==UNKNOWN_INDUSTRY) {
      facets.industry=[industry.name];
      facets.sector=[directory.sectors.get(industry.sector).name];
    }
    return [row,facets];
  }));
  const orientationGroups = table==='economic_policies' ? policyTopicGroupIndex('orientation') : null;
  const orientationFocus = orientationGroups ? Object.values(INSTITUTION_ATLAS.policyFocus) : [];
  const selects = {};
  let limit = 25;
  panel.querySelector('.inst-partitions').onclick = event => {
    const button=event.target.closest('[data-part]');
    if (button && button.dataset.part!==partition) {
      stopTimelineResize?.();
      panel.replaceChildren();
      renderInstitutionPage(id,button.dataset.part);
    }
  };
  const choices = (row, key) => key === 'region' ? row.classification.countries.map(code=>COUNTRY_NAMES[code]) :
    key==='industry' ? facetMap.get(row).industry : key==='entity' ? [firmFor(row)?.name || row.entity] : [row[key]];
  function control(label, node) {
    const wrapper = document.createElement('label');
    wrapper.append(label, node);
    controls.append(wrapper);
    return node;
  }
  for (const key of keys) {
    const select = control(labels[key], document.createElement('select'));
    select.add(new Option('全部', ''));
    const observed = [...new Set(rows.flatMap(row => choices(row,key)).filter(Boolean))];
    for (const value of observed.sort((a,b) => a.localeCompare(b,'zh-CN'))) {
      select.add(new Option(value, value));
    }
    selects[key] = select;
  }
  const dateInput = caption => {
    const node = control(caption, document.createElement('input'));
    node.type = 'date';
    return node;
  };
  const from = dateInput('起始日期'), to = dateInput('截止日期');
  const query = control('搜索', document.createElement('input'));
  query.type = 'search';
  query.placeholder = table === 'economic_policies' ? '标题、地区、专题或文号' : '标题、主体或文号';
  function detail(caption, value) {
    return value ? '<div><dt>' + caption + '</dt><dd>' + esc(value) + '</dd></div>' : '';
  }
  function record(row) {
    const item = document.createElement('details');
    const source = sourceLink(row.source_url);
    const meta = [row.entity || row.publisher, row.region, row.status, row.cohort].filter(Boolean).join(' · ');
    const valuation = row.equity_value ? institutionValuation(row).join(' · ') : '';
    const preview = valuation || (row.revenue ? (row.period_kind==='annual'?'年度营收 ':'季度营收 ')+institutionRevenue(row)+(row.gross_margin?' · 毛利率 '+row.gross_margin+'%':'')
      : table==='public_discussions' ? row.publisher+' · '+(row.replies ? row.replies+' 条回复' : row.classification.category)
      : table==='political_events' ? [...row.classification.event_types,...row.classification.case_stages].join(' · ')
      : row.scope || row.summary);
    item.innerHTML = '<summary><span>' + esc(row.title) + '<small>' + esc(meta) + '</small>'+
      (preview?'<small class="inst-preview">'+esc(preview.slice(0,110))+'</small>':'')+'</span><time>' +
      esc(institutionDateLabel(row) + ' ' + institutionDate(row)) + '</time></summary><dl>' +
      detail('来源', row.publisher) + detail('分类', row.classification.category) + detail('文号', row.document_no) +
      detail('原始主题',row.source_topic) +
      detail('事件类型',row.classification.event_types.join('、')) + detail('案件进展',row.classification.case_stages.join('、')) +
      detail('政策主题',row.classification.orientation.join('、')) + detail('措施取向',row.classification.policy_actions.join('、')) +
      detail('决策原句',row.decision_excerpt) +
      detail('档案所属日期',row.reference_date) +
      detail('匹配规则',row.classification.rule_version+' · '+row.classification.matches.map(m=>m.rule+'「'+m.evidence+'」').join(' / ')) +
      detail('发布主体', row.entity) + detail('产业大类', facetMap.get(row).sector[0]) +
      detail('细分产业', facetMap.get(row).industry[0]) + detail('适用范围', row.scope) +
      detail('地域层级',facetMap.get(row).level.join('、')) +
      detail('地域依据',row.geo_basis) + detail('报告期',row.period_label) + detail('期末日期',row.period_end) +
      detail('营收原文',row.revenue_evidence) + detail('市值与融资估值',valuation) + detail('计价币种',row.currency) + detail('讨论回复数',row.replies) +
      detail('应收账款',row.accounts_receivable ? institutionRevenue({...row,revenue:row.accounts_receivable}) : '') +
      detail('发布日', row.published_at) + detail('发生日', row.occurred_on) + detail('生效日', row.effective_on) +
      detail('内容摘要', row.summary) +
      detail('采集或导入时间', row.observed_at) + detail('文件出处', row.source_refs) + '</dl>';
    if (source) item.append(evidenceLink(source, row.cohort ? '表内来源' : '查看原文'));
    if (valuation) for (const [url,label] of institutionValuationLinks(row)) item.append(evidenceLink(url,label));
    const office = !policy && (firmFor(row)?.profile?.sites?.[0] || INSTITUTION_ATLAS.offices[row.entity]);
    const officeSource=sourceLink(office?.source);
    if (officeSource) item.append(evidenceLink(officeSource, '企业办公地 · '+office.city));
    const article=sourceLink(row.article_url);
    if (article) item.append(evidenceLink(article,'讨论引用文章'));
    return item;
  }
  const sorted = rows.slice().sort((a,b) => institutionDate(b).localeCompare(institutionDate(a)) || a.title.localeCompare(b.title,'zh-CN'));
  function draw() {
    const q = query.value.trim().toLowerCase();
    const filtered = sorted.filter(row => {
      const date = institutionDate(row);
      return (!sector || facetMap.get(row).sector.includes(sector)) &&
        keys.every(k => !selects[k].value || choices(row,k).includes(selects[k].value)) &&
        (!from.value || (date && (date.length===4 ? date+'-12-31' : date) >= from.value)) && (!to.value || (date && date <= to.value)) &&
        (!q || [row.title,row.entity,row.publisher,row.skills,row.document_no,row.summary,row.scope,
          row.classification.orientation.join('、'), ...row.classification.orientation.map(topic=>orientationGroups?.get(topic)),
          ...orientationFocus.filter(item=>row.classification.orientation.some(topic=>item.topics.includes(topic))).map(item=>item.label),
          ...row.classification.matches.filter(item=>item.rule.startsWith('orientation.')).map(item=>item.rule.split('.').at(-1)),
          ...facetMap.get(row).places.map(place=>AREA_BY_KEY.get(place)?.name || place.replace(/^city:/,''))].join(' ').toLowerCase().includes(q));
    });
    entries = filtered.map(row=>({row,facets:facetMap.get(row)}));
    if (subsidies) {
      const records = filtered.filter(row=>row.classification.matches.some(item=>item.rule==='orientation.小微企业补贴'));
      const list = subsidies.querySelector('.inst-local-subsidy-list');
      subsidies.querySelector('.inst-subsidy-count').textContent = records.length+' 条';
      list.hidden = !records.length;
      subsidies.querySelector('p').hidden = !!records.length;
      const offset = list.scrollTop;
      list.querySelector('ol').replaceChildren(...records.map(row=>{
        const item = compactInstitutionRecord(row);
        const context = document.createElement('small');
        context.textContent = [row.scope,row.status].filter(Boolean).join(' · ');
        if (context.textContent) item.querySelector(':scope > span').append(context);
        return item;
      }));
      list.scrollTop = offset;
    }
    const scrolledCards = new Map(Array.from(overview.querySelectorAll('.inst-axis'), card=>
      [card.querySelector('h4').textContent,card.querySelector('.inst-axis-items').scrollTop]));
    const openDetails = ['.inst-us-detail','.inst-method'].filter(selector=>overview.querySelector(selector)?.open);
    drawInstitutionOverview(overview,entries,table,partition,selection,sector);
    for (const selector of openDetails) {
      const details = overview.querySelector(selector);
      if (details) details.open = true;
    }
    for (const card of overview.querySelectorAll('.inst-axis')) {
      card.querySelector('.inst-axis-items').scrollTop = scrolledCards.get(card.querySelector('h4').textContent) || 0;
    }
    if (trendKey) {
      stopTimelineResize?.();
      stopTimelineResize = drawPolicyTimeline(trendPanel,filtered,trendKey,granularity,asOf,selection,institutionDate,policyFocus,
        {from:from.value,to:to.value},expandedGroups[trendKey]);
    }
    drawResults();
  }
  function drawResults() {
    const matches = (!selection ? entries : entries.filter(({row,facets}) => selection.axis==='period' ?
      policyPeriodMatch(row,selection,trendKey,institutionDate) : selection.axis==='countryOnly' ?
      !facets.places.length && facets.countries.includes(selection.value) : facets[selection.axis]?.includes(selection.value))).map(e=>e.row);
    if (latest) {
      const items = matches.filter(row=>institutionDate(row)).slice(0,10).map(compactInstitutionRecord);
      latest.querySelector('ol').replaceChildren(...items);
      latest.querySelector('p').hidden = items.length > 0;
    }
    const scope = [sector, selection?.label].filter(Boolean).join(' · ');
    reset.hidden = !scope;
    if (scope) reset.textContent = '清除 · '+scope+' ×';
    count.textContent = matches.length + ' / ' + rows.length + ' 条';
    panel.querySelector('.inst-head-count').textContent = (firms ? enterpriseScopeName(directory,enterpriseScope)+' · ' : '')+
      (selection ? selection.label+' · '+matches.length+' 条 / ' : '')+
      '当前范围 '+entries.length+' 条';
    results.replaceChildren(...matches.slice(0,limit).map(record));
    if (!matches.length) results.textContent = '当前筛选下没有记录';
    more.hidden = limit >= matches.length;
  }
  controls.addEventListener('input', () => {
    selection=null;
    limit=25;
    draw();
  });
  function paintChartSelection() {
    for (const mark of overview.querySelectorAll('[data-axis]:not([data-axis="sector"])')) {
      const active = selection?.axis===mark.dataset.axis && selection.value===mark.dataset.value;
      mark.setAttribute('aria-pressed', String(active));
      mark.classList.toggle('selected', active);
    }
    if (trendPanel) {
      for (const mark of trendPanel.querySelectorAll('[data-topic][aria-pressed="true"]')) mark.setAttribute('aria-pressed','false');
    }
    drawResults();
  }
  function selectFromChart(target) {
    const mark=target.closest('[data-axis]');
    if (!mark || mark.disabled) return;
    const {axis,value}=mark.dataset;
    const offset = overview.getBoundingClientRect().top;
    if (axis==='sector') {
      sector = sector===value ? '' : value;
      selection=null;
      limit=25;
      draw();
      window.scrollBy(0,overview.getBoundingClientRect().top-offset);
      overview.querySelector('[data-axis="sector"][data-value="'+CSS.escape(value)+'"]')?.focus({preventScroll:true});
      return;
    }
    const label = AREA_BY_KEY.get(value)?.name || COUNTRY_NAMES[value] || value.replace(/^city:/,'');
    selection = selection?.axis===axis && selection.value===value ? null : {axis,value,label};
    limit=25;
    paintChartSelection();
    window.scrollBy(0,overview.getBoundingClientRect().top-offset);
  }
  overview.addEventListener('click',e=>selectFromChart(e.target));
  let trendKey = table==='economic_policies'?'orientation':table==='political_events'?'event_types':null;
  const trendPanel = panel.querySelector('.inst-policy-trends');
  const asOf = DATA.updated_at.slice(0,10);
  let granularity = table==='political_events'?'week':60;
  const policyFocus = new Set(['all']);
  const expandedGroups = {orientation:new Set(), policy_actions:new Set(), event_types:new Set()};
  trendPanel?.addEventListener('click',event => {
    const mark = event.target.closest('button');
    if (!mark || mark.dataset.scroll || mark.hasAttribute('data-group-toggle') || mark.hasAttribute('data-expand-groups')) return;
    if (mark.dataset.trend) { trendKey=mark.dataset.trend; selection=null; }
    if (mark.dataset.step) { granularity=Number(mark.dataset.step) || mark.dataset.step; selection=null; }
    if (mark.dataset.focus) {
      const focus = mark.dataset.focus;
      if (focus === 'all') {
        policyFocus.clear();
        policyFocus.add('all');
      } else {
        policyFocus.delete('all');
        if (!policyFocus.delete(focus)) policyFocus.add(focus);
      }
      selection=null;
    }
    if (mark.dataset.topic) {
      const {topic,start,end}=mark.dataset;
      selection={axis:'period',value:topic,label:start+' 至 '+end+' · '+topic,start,end,
        includeYearOnly:mark.hasAttribute('data-year-only')};
    }
    const group = mark.closest('.inst-matrix') ? '.inst-matrix' : '.inst-recent-topics';
    const focusSelector = mark.dataset.step ? '[data-step="'+granularity+'"]'
      : mark.dataset.trend ? '[data-trend="'+trendKey+'"]'
      : mark.dataset.focus ? '[data-focus="'+mark.dataset.focus+'"]'
      : group+' [data-start="'+selection.start+'"][data-topic="'+CSS.escape(selection.value)+'"]';
    limit=25;
    draw();
    trendPanel.querySelector(focusSelector)?.focus({preventScroll:true});
  });
  overview.addEventListener('keydown',e=>{
    if ((e.key==='Enter' || e.key===' ') && e.target.closest('svg [data-axis]')) {
      e.preventDefault(); selectFromChart(e.target);
    }
  });
  reset.onclick = () => {
    selection=null;
    limit=25;
    if (sector) { sector=''; draw(); }
    else paintChartSelection();
  };
  more.onclick = () => { limit += 25; drawResults(); };
  draw();
}

showDashboardNavCounts();
