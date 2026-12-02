function financialQuarter(date) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !Number.isFinite(Date.parse(date))) return null;
  return Number(date.slice(0,4))*4+Math.floor((Number(date.slice(5,7))-1)/3);
}

function quarterlyDisclosures(firms) {
  const result=[];
  for (const firm of firms) {
    const reports=new Map();
    for (const {table,row} of firm.records) {
      if (table!=='financial_reports' || row.period_kind!=='quarter' || row.valuation_kind ||
          !row.currency || row.revenue==='' || row.revenue==null || !Number.isFinite(Number(row.revenue)) || Number(row.revenue)<0) continue;
      const quarter=financialQuarter(row.period_end);
      if (quarter===null) continue;
      const key=row.currency+':'+quarter;
      if (!reports.has(key) || (row.published_at || '')>(reports.get(key).published_at || '')) reports.set(key,row);
    }
    for (const row of reports.values()) result.push({firm,row,quarter:financialQuarter(row.period_end)});
  }
  return result;
}

function financialSeries(disclosures, currency, first, last, fixed) {
  const points=Array.from({length:last-first+1},(_,i)=>({quarter:first+i,items:[],value:null}));
  const items=disclosures.filter(item=>item.row.currency===currency && item.quarter>=first && item.quarter<=last);
  const coverage=new Map();
  for (const {firm} of items) coverage.set(firm.id,(coverage.get(firm.id)||0)+1);
  for (const item of items) {
    if (fixed && coverage.get(item.firm.id)!==points.length) continue;
    const point=points[item.quarter-first];
    point.items.push(item);
    point.value=(point.value ?? 0)+Number(item.row.revenue);
  }
  return points;
}

function financialQuarterLabel(quarter) {
  return Math.floor(quarter/4)+' Q'+(quarter%4+1);
}

function financialChart(points, currency) {
  const width=720, height=270, left=88, top=20, right=26, bottom=44;
  const max=Math.max(1,...points.map(point=>point.value || 0));
  const x=i=>left+i*(width-left-right)/Math.max(1,points.length-1)+(points.length===1?(width-left-right)/2:0);
  const y=amount=>height-bottom-amount/max*(height-top-bottom);
  const money=revenue=>institutionRevenue({currency,revenue});
  let pen=false;
  const path=points.map((point,i)=>{
    if (point.value===null) { pen=false; return ''; }
    const command=pen?'L':'M';
    pen=true;
    return command+x(i)+','+y(point.value);
  }).join(' ');
  return '<svg viewBox="0 0 '+width+' '+height+'" role="group" aria-label="季度营收曲线">'+
    [0,.25,.5,.75,1].map(tick=>'<line x1="'+left+'" x2="'+(width-right)+'" y1="'+y(tick*max)+'" y2="'+y(tick*max)+'"/>'+
      '<text x="'+(left-6)+'" y="'+(y(tick*max)+4)+'" text-anchor="end">'+esc(money(tick*max))+'</text>').join('')+
    '<path d="'+path+'"/>'+points.map((point,i)=>{
      const quarter=financialQuarterLabel(point.quarter);
      const label=quarter+' · '+(point.value===null?'无披露':money(point.value)+' · '+point.items.length+' 家');
      return '<text x="'+x(i)+'" y="'+(height-bottom+22)+'" text-anchor="middle">'+quarter+'</text>'+
        (point.value===null?'':'<g role="button" tabindex="0" data-finance-quarter="'+point.quarter+'" aria-label="'+esc(label)+'">'+
          '<title>'+esc(label)+'</title><circle class="finance-hit" cx="'+x(i)+'" cy="'+y(point.value)+'" r="14"/>'+
          '<circle class="finance-dot" cx="'+x(i)+'" cy="'+y(point.value)+'" r="5"/></g>');
    }).join('')+'</svg>';
}

function renderEnterpriseFinance() {
  const panel=document.getElementById('tab-finance');
  const linkKey=JSON.stringify(enterpriseScope);
  if (panel.childElementCount && panel.dataset.linkKey===linkKey) return;
  panel.dataset.linkKey=linkKey;
  const directory=enterpriseDirectory();
  const scope={partition:'domestic',...enterpriseScope};
  const partitions=Object.keys(ENTERPRISE_PARTITIONS).filter(partition=>scopedEnterpriseFirms(directory,{partition}).length);
  scope.partition ||= partitions[0] || 'domestic';
  const quarters=quarterlyDisclosures([...directory.firms.values()]);
  let currency='', windowSize=4, fixed=false, selectedQuarter=null, recordsLimit=20, tiles=[];
  panel.innerHTML='<section class="inspector institution-page enterprise-page"><div class="inst-heading"><h2>财务与营收</h2></div>'+
    '<nav class="inst-partitions" aria-label="企业地域"></nav><nav class="enterprise-path" aria-label="财务产业路径"></nav>'+
    '<div class="enterprise-workspace finance-workspace"><section class="enterprise-card"><h3>产业与公司</h3><div class="enterprise-tree"></div>'+
    '<p class="enterprise-note finance-tree-note"></p><div class="enterprise-groups"></div></section>'+
    '<section class="enterprise-card finance-trends"><div class="enterprise-card-head"><h3>季度营收</h3></div><div class="institution-filters">'+
    '<label>币种 <select class="finance-currency"></select></label><label>季度范围 <select class="finance-window"><option>4</option><option>6</option><option>8</option><option>12</option></select></label>'+
    '<label><input type="checkbox" class="finance-fixed"> 仅比较各季度均有披露的公司</label></div>'+
    '<div class="finance-plot"></div><p class="enterprise-note finance-basis"></p></section></div>'+
    '<section class="enterprise-card finance-evidence"><div class="enterprise-card-head"><h3>季度明细</h3></div><div class="institution-results"></div></section>'+
    '<section class="enterprise-card finance-other"><div class="enterprise-card-head"><h3>年报与估值</h3></div><div class="institution-results inst-valuations"></div>'+
    '<button type="button" class="btn finance-more">显示更多</button></section></section>';
  const get=selector=>panel.querySelector(selector);
  const tree=get('.enterprise-tree');
  const sourceAnchor=(url,label)=>{
    const link=sourceLink(url);
    return link?'<a href="'+esc(link.url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+' ↗</a>':'';
  };
  const trail=()=>[['root','全部产业'],...[
    ['sector',directory.sectors.get(scope.sector)?.name],['industry',directory.industries.get(scope.industry)?.name],
    ['company',directory.firms.get(scope.company)?.name],
  ].filter(([,label])=>label)];

  function drawTree() {
    const plot=tiles.filter(cell=>cell.value>0);
    const render=(cell,style='')=>'<button type="button" class="'+(style?'enterprise-tile':'btn')+'" data-finance-level="'+cell.level+'" data-finance-id="'+esc(cell.id)+
      '" aria-pressed="'+(scope[cell.level]===cell.id)+'" title="'+esc(cell.name+' · '+cell.caption)+'"'+
      (style?' style="'+style+'"><span>'+esc(cell.name)+'</span>': '>'+esc(cell.name)+'<small>'+esc(cell.caption)+'</small>')+'</button>';
    drawEnterpriseTreemap(tree,plot.length?plot:tiles.map(cell=>({...cell,value:cell.firms.length})),
      (cell,_,style)=>render(cell,style),'当前范围暂无企业资料。',(cells,w,h)=>fixedEnterpriseTiles(cells,w,h,!!plot.length));
    get('.finance-tree-note').textContent=plot.length?'面积按所示季度中各公司最近一笔同币种季度营收缩放，用于选择产业或公司。其他公司可在下方选择。':'当前没有可比较的季度营收，面积按企业数显示。';
    get('.enterprise-groups').innerHTML=tiles.map(cell=>render(cell)).join('');
  }

  function draw() {
    const firms=scopedEnterpriseFirms(directory,scope), ids=new Set(firms.map(firm=>firm.id));
    const local=quarters.filter(item=>ids.has(item.firm.id));
    const available=new Map();
    for (const {row} of local) available.set(row.currency,(available.get(row.currency)||0)+1);
    const currencies=[...available.keys()].sort((a,b)=>available.get(b)-available.get(a));
    if (!available.has(currency)) currency=currencies[0] || '';
    const select=get('.finance-currency');
    select.replaceChildren(...(currencies.length?currencies:['']).map(code=>new Option(code || '暂无',code)));
    select.value=currency;
    const span=local.filter(item=>item.row.currency===currency).map(item=>item.quarter);
    const last=span.length?Math.max(...span):null;
    const first=last===null?null:Math.max(Math.min(...span),last-windowSize+1);
    const points=last===null?[]:financialSeries(local,currency,first,last,fixed);
    get('.finance-plot').innerHTML=points.some(p=>p.value!==null)?financialChart(points,currency):'<p class="enterprise-note">'+
      (fixed && span.length?'这段时间没有每季均披露的公司。':'当前范围暂无可比较的季度营收。')+'</p>';
    get('.finance-basis').textContent='横轴按披露的实际期末归入自然季度。'+
      (fixed?'仅合计范围内每季均披露的公司。':'各季度合计当期已披露的公司，每点标明样本数。')+
      '各币种单独显示，缺少披露的季度留空。产业线为收录公司营收合计。';
    get('.inst-partitions').innerHTML=partitions.map(part=>'<button type="button" class="btn" data-finance-part="'+part+
      '" aria-pressed="'+(part===scope.partition)+'">'+esc(ENTERPRISE_PARTITIONS[part])+'</button>').join('');
    const breadcrumb=trail();
    get('.enterprise-path').innerHTML=breadcrumb.map(([level,label],i)=>i===breadcrumb.length-1?'<span aria-current="location" tabindex="-1">'+esc(label)+'</span>':
      '<button type="button" class="btn" data-finance-back="'+level+'">'+esc(label)+'</button><span aria-hidden="true">›</span>').join('');
    const children=enterpriseChildren(directory,scope);
    const latest=new Map();
    const siblingIds=new Set(children.flatMap(cell=>cell.firms.map(firm=>firm.id)));
    for (const item of quarters) {
      if (item.row.currency!==currency || !siblingIds.has(item.firm.id) || item.quarter<first || item.quarter>last) continue;
      if (!latest.has(item.firm.id) || latest.get(item.firm.id).quarter<item.quarter) latest.set(item.firm.id,item);
    }
    tiles=children.map(cell=>{
      const found=cell.firms.map(firm=>latest.get(firm.id)).filter(Boolean);
      const value=found.reduce((sum,item)=>sum+Number(item.row.revenue),0);
      const caption=found.length?institutionRevenue({currency,revenue:value})+' · '+found.length+' 家有披露':cell.firms.length+' 家 · 待补季度营收';
      return {...cell,value,caption};
    }).sort((a,b)=>b.value-a.value || a.name.localeCompare(b.name,'zh-CN'));
    drawTree();
    const selected=points.find(point=>point.quarter===selectedQuarter && point.items.length) || points.findLast(point=>point.items.length);
    get('.finance-evidence .institution-results').innerHTML=points.slice().reverse().filter(point=>point.items.length).map(point=>{
      const items=point.items.slice().sort((a,b)=>Number(b.row.revenue)-Number(a.row.revenue));
      return '<details data-quarter-details="'+point.quarter+'"'+(point===selected?' open':'')+'><summary><span>'+financialQuarterLabel(point.quarter)+
        ' · '+esc(institutionRevenue({currency,revenue:point.value}))+'<small>'+items.length+' 家公司</small></span></summary>'+items.map(({row,firm})=>
          '<p><strong>'+esc(firm.name)+'</strong> · '+esc(row.period_label || row.period_end)+' · '+esc(institutionRevenue(row))+
          (row.accounts_receivable?' · 应收 '+esc(institutionRevenue({...row,revenue:row.accounts_receivable})):'')+
          ' · '+sourceAnchor(row.source_url,'营收来源')+(row.revenue_evidence?'<small>'+esc(row.revenue_evidence)+'</small>':'')+'</p>').join('')+'</details>';
    }).join('') || '<p>当前范围暂无季度明细。</p>';
    const other=firms.flatMap(firm=>firm.records.filter(({table,row})=>table==='financial_reports' && row.period_kind!=='quarter'))
      .map(({row})=>row).sort((a,b)=>institutionDate(b).localeCompare(institutionDate(a)));
    get('.finance-other .institution-results').innerHTML=other.slice(0,recordsLimit).map(row=>{
      const value=row.equity_value?institutionValuation(row).join(' · '):row.revenue?institutionRevenue(row):'';
      return '<details><summary><span>'+esc(row.title)+'<small>'+esc([row.entity,institutionDate(row),value].filter(Boolean).join(' · '))+'</small></span></summary>'+
        (row.revenue_evidence||row.summary?'<p>'+esc(row.revenue_evidence || row.summary)+'</p>':'')+sourceAnchor(row.source_url,'原文')+
        institutionValuationLinks(row).map(([link,label])=>sourceAnchor(link.url,label)).join(' ')+'</details>';
    }).join('') || '<p>当前范围暂无年报或估值。</p>';
    get('.finance-more').hidden=recordsLimit>=other.length;
  }

  const levels=['sector','industry','company'];
  panel.onclick=event=>{
    const button=event.target.closest('[data-finance-part],[data-finance-level],[data-finance-back]');
    if (button) {
      const {financePart,financeLevel,financeId,financeBack}=button.dataset;
      if (financePart) scope.partition=financePart;
      if (financeLevel) scope[financeLevel]=financeId;
      for (const child of levels.slice(levels.indexOf(financeBack || financeLevel)+1)) scope[child]='';
      selectedQuarter=null;
      recordsLimit=20;
      draw();
      get(financePart?'[data-finance-part="'+financePart+'"]':'.enterprise-path [aria-current]')?.focus({preventScroll:true});
    }
  };
  function showQuarter(target) {
    const mark=target.closest('[data-finance-quarter]');
    if (!mark) return;
    selectedQuarter=Number(mark.dataset.financeQuarter);
    const detail=get('[data-quarter-details="'+selectedQuarter+'"]');
    if (detail) {
      detail.open=true;
      detail.querySelector('summary').focus();
    }
  }
  const plot=get('.finance-plot');
  plot.onclick=event=>showQuarter(event.target);
  plot.onkeydown=event=>{
    if (!event.target.closest('[data-finance-quarter]') || !['Enter',' '].includes(event.key)) return;
    event.preventDefault();
    showQuarter(event.target);
  };
  get('.finance-currency').onchange=event=>{currency=event.target.value; draw();};
  get('.finance-window').onchange=event=>{windowSize=Number(event.target.value); draw();};
  get('.finance-fixed').onchange=event=>{fixed=event.target.checked; draw();};
  get('.finance-more').onclick=()=>{recordsLimit+=20; draw();};
  const observer=new ResizeObserver(entries=>{
    if (!tree.isConnected) observer.disconnect();
    else if (entries[0].contentRect.width) drawTree();
  });
  observer.observe(tree);
  draw();
}
