const ENTERPRISE_TABLES = ['research_directions','job_postings','financial_reports'];
const ENTERPRISE_PARTITIONS = {domestic:'国内企业',international:'国外企业',unresolved:'归属待核验'};
const ENTERPRISE_CURRENCIES = {domestic:'CNY',international:'USD'};
const UNKNOWN_INDUSTRY = {id:'unclassified',name:'行业待核验',sector:'unclassified'};
const enterpriseScope = {partition:'',sector:'',industry:'',company:'',year:null};
let enterpriseDirectoryCache;
const enterpriseJobFacetCache = new WeakMap();

function enterpriseNameKey(name) {
  return name?.normalize('NFKC').replace(/\s+/g,' ').trim().toLowerCase() || '';
}

function buildEnterpriseDirectory(data, rules) {
  const sectors = new Map(Object.entries(rules.sectors || {}).map(([id, sector])=>[id,{id,name:sector.name}]));
  sectors.set(UNKNOWN_INDUSTRY.id, UNKNOWN_INDUSTRY);
  const industries = new Map([[UNKNOWN_INDUSTRY.id,UNKNOWN_INDUSTRY]]);
  const aliases = new Map(Object.entries(rules.industry_aliases || {}));
  for (const [sector, {industries: children}] of Object.entries(rules.sectors || {})) {
    for (const [id,name] of Object.entries(children)) {
      industries.set(id,{id,name,sector});
      aliases.set(name,id);
    }
  }
  const firms = new Map(), names = new Map();
  for (const [name,profile] of Object.entries(rules.profiles || {})) {
    const id = enterpriseNameKey(name);
    firms.set(id,{id,name,profile,records:[]});
    for (const alias of [name,...(profile.aliases || [])]) names.set(enterpriseNameKey(alias),id);
  }
  for (const {company, aliases, country, industry} of rules.employment?.targets || []) {
    const key = enterpriseNameKey(company);
    const id = names.get(key) || key;
    if (!firms.has(id)) firms.set(id,{id,name:company,profile:{country,industry},records:[]});
    for (const name of [company,...aliases]) names.set(enterpriseNameKey(name),id);
  }
  const firmId = name => names.get(enterpriseNameKey(name)) || enterpriseNameKey(name);
  for (const table of ENTERPRISE_TABLES) {
    for (const row of data[table] || []) {
      const id = firmId(row.entity);
      if (!id) continue;
      if (!firms.has(id)) firms.set(id,{id,name:row.entity.trim(),records:[]});
      firms.get(id).records.push({table,row});
    }
  }
  for (const firm of firms.values()) {
    const industriesSeen = new Set(firm.records.map(({row})=>aliases.get(row.industry)).filter(Boolean));
    firm.industry = industries.get(firm.profile?.industry || (industriesSeen.size===1 ? [...industriesSeen][0] : '')) || UNKNOWN_INDUSTRY;
    const companyRecords = firm.records.filter(({table})=>table!=='job_postings');
    const partitions = new Set((companyRecords.length?companyRecords:firm.records)
      .map(({row})=>row.classification.partition).filter(part=>part==='domestic'||part==='international'));
    const origin = firm.profile?.country;
    firm.partition = origin ? (INSTITUTION_ATLAS.domestic.includes(origin)?'domestic':'international')
      : partitions.size===1 ? [...partitions][0] : 'unresolved';
    firm.annual = new Map();
    const seeded = firm.profile?.annual;
    if (seeded) firm.annual.set(seeded.currency+':'+seeded.year, seeded);
    for (const {table,row} of firm.records.filter(({table})=>table==='financial_reports')
      .sort((a,b)=>institutionDate(a.row).localeCompare(institutionDate(b.row)))) {
      if (row.valuation_kind && Number(row.equity_value)>0 &&
          (row.valuation_kind==='market_cap' || firm.valuation?.valuation_kind!=='market_cap')) {
        firm.valuation=row;
      }
      if (row.period_kind!=='annual' || !row.currency || !row.period_end || !(Number(row.revenue)>0)) continue;
      const year = Number(row.period_end.slice(0,4));
      firm.annual.set(row.currency+':'+year,{year,currency:row.currency,revenue:Number(row.revenue),
        source:row.source_url,evidence:row.revenue_evidence});
    }
  }
  return {firms,firmId,sectors,industries,rules};
}

function enterpriseDirectory() {
  return enterpriseDirectoryCache ||= buildEnterpriseDirectory(DATA.institutions || {}, DATA.enterprise_directory || {});
}

function scopedEnterpriseFirms(directory, scope) {
  return [...directory.firms.values()].filter(firm=>firm.partition===scope.partition &&
    (!scope.sector || firm.industry.sector===scope.sector) &&
    (!scope.industry || firm.industry.id===scope.industry) &&
    (!scope.company || firm.id===scope.company));
}

function enterpriseScopeName(directory, scope) {
  return directory.firms.get(scope.company)?.name || directory.industries.get(scope.industry)?.name ||
    directory.sectors.get(scope.sector)?.name || ENTERPRISE_PARTITIONS[scope.partition] || '全部产业';
}

function enterpriseChildren(directory, scope) {
  const level = scope.industry ? 'company' : scope.sector ? 'industry' : 'sector';
  const groups = new Map();
  for (const firm of scopedEnterpriseFirms(directory,{...scope,company:''})) {
    const group = level==='company' ? firm : level==='industry' ? firm.industry : directory.sectors.get(firm.industry.sector);
    if (!groups.has(group.id)) groups.set(group.id,{id:group.id,name:group.name,level,firms:[],weighted:0,value:0});
    const child = groups.get(group.id);
    child.firms.push(firm);
    const report = firm.annual.get(ENTERPRISE_CURRENCIES[scope.partition]+':'+scope.year);
    if (report?.revenue>0) {
      child.value += report.revenue;
      child.weighted++;
      if (level==='company') child.report=report;
    } else if (level==='company') {
      child.localReport=[...firm.annual.values()].find(report=>report.year===scope.year);
    }
  }
  return [...groups.values()].sort((a,b)=>b.value-a.value || b.firms.length-a.firms.length || a.name.localeCompare(b.name,'zh-CN'));
}

function enterpriseOutputCells(directory, groups, output) {
  const ids = new Set([...Object.keys(output.amounts),...groups.map(cell=>cell.id)]);
  const observed = new Map(groups.map(cell=>[cell.id,cell]));
  return [...ids].map(id=>({
    ...(observed.get(id) || {id,name:directory.sectors.get(id).name,level:'sector',firms:[]}),
    value: Math.round((output.amounts[id] || 0)*output.unit),
  })).sort((a,b)=>b.value-a.value || b.firms.length-a.firms.length || a.name.localeCompare(b.name,'zh-CN'));
}

function enterpriseTreemap(cells, rect = {x:0,y:0,w:100,h:100}, aspect = 2, minimum) {
  const {x,y,w,h}=rect;
  const sum=cells.reduce((n,cell)=>n+cell.value,0);
  if (minimum && (w+1e-8<minimum.w || h+1e-8<minimum.h ||
      w*h*cells.at(-1).value/sum+1e-8<minimum.w*minimum.h)) return null;
  if (cells.length<2) return cells.map(cell=>({...cell,...rect}));
  let split=1, first=cells[0].value;
  while (split<cells.length-1 && first+cells[split].value/2<sum/2) first += cells[split++].value;
  const fraction=first/sum;
  const preferHorizontal=w*aspect>=h;
  for (const horizontal of minimum?[preferHorizontal,!preferHorizontal]:[preferHorizontal]) {
    const a=horizontal?{x,y,w:w*fraction,h}:{x,y,w,h:h*fraction};
    const b=horizontal?{x:x+a.w,y,w:w-a.w,h}:{x,y:y+a.h,w,h:h-a.h};
    const firstTiles=enterpriseTreemap(cells.slice(0,split),a,aspect,minimum);
    if (!firstTiles) continue;
    const lastTiles=enterpriseTreemap(cells.slice(split),b,aspect,minimum);
    if (lastTiles) return [...firstTiles,...lastTiles];
  }
  return null;
}

function readableEnterpriseTiles(cells, width, height) {
  let shown=cells;
  const small=[];
  const columns=Math.max(1,Math.floor(width/138));
  let compactHeight=0;
  const largerPlotHeight=()=>Math.max(Math.ceil(height*.45),height-compactHeight);
  let layout=enterpriseTreemap(shown,undefined,width/height);
  while (layout.length>1) {
    const plotHeight=largerPlotHeight();
    const last=layout.findLastIndex(cell=>cell.w/100*width<110 || cell.h/100*plotHeight<62);
    if (last<0) break;
    small.push(shown[last]);
    shown=shown.filter((_,i)=>i!==last);
    compactHeight=Math.ceil(small.length/columns)*64;
    layout=enterpriseTreemap(shown,undefined,width/largerPlotHeight());
  }
  return {layout,small:small.reverse(),extraHeight:largerPlotHeight()+compactHeight-height,columns};
}

function fixedEnterpriseTiles(cells, width, height, useRevenue) {
  const sorted=cells.slice().sort((a,b)=>b.value-a.value);
  const largest=sorted[0].value, smallest=sorted.at(-1).value;
  const power=useRevenue?Math.min(.5,Math.log(12)/Math.log(largest/smallest)):1;
  const aspect=width/height*.78;
  const minWidth=width<250?64:width<420?67:95;
  const minHeight=width<250?29:width<420?30:40;
  const minimum={w:Math.min(100,minWidth*100/width),h:minHeight*100/height};
  let plot, tiles;
  // Keep the chart at its CSS height. Compress the weights only as much as the viewport needs.
  for (const scale of (useRevenue?[1,.85,.7,.55]:[1])) {
    tiles=sorted.map(cell=>({cell,value:(cell.value/largest)**(power*scale)}));
    plot=enterpriseTreemap(tiles,undefined,aspect,minimum);
    if (plot) break;
  }
  plot ||= enterpriseTreemap(tiles,undefined,aspect);
  const layout=plot.map(({cell,x,y,w,h})=>({...cell,x,y,w,h,pixelWidth:w*width/100,pixelHeight:h*height/100}));
  return {layout,small:[],extraHeight:0};
}

function drawEnterpriseTreemap(tree,cells,button,emptyText, layoutTiles=readableEnterpriseTiles) {
  const workspace=tree.closest('.enterprise-workspace');
  if (!cells.length) {
    workspace.style.removeProperty('--enterprise-plot-growth');
    delete tree.dataset.plotGrowth;
    tree.classList.add('enterprise-tree-empty');
    tree.innerHTML='<p>'+esc(emptyText)+'</p>';
    return false;
  }
  tree.classList.remove('enterprise-tree-empty');
  const width=tree.clientWidth, height=tree.clientHeight;
  const baseHeight=height?height-Number(tree.dataset.plotGrowth||0):350;
  const {layout,small,extraHeight,columns}=layoutTiles(cells,width||500,baseHeight);
  tree.dataset.plotGrowth=extraHeight;
  workspace.style.setProperty('--enterprise-plot-growth',extraHeight+'px');
  const colors=new Map(cells.map((cell,i)=>[cell.name,POLICY_THEME_COLORS[i%POLICY_THEME_COLORS.length]]));
  const block=(cell,compact)=>{
    const position=compact?'':'left:'+cell.x+'%;top:'+cell.y+'%;width:'+cell.w+'%;height:'+cell.h+'%;';
    return button(cell,compact || cell.titleOnly,position+'--tile-color:'+colors.get(cell.name));
  };
  tree.innerHTML='<div class="enterprise-tree-area">'+layout.map(cell=>block(cell,false)).join('')+'</div>'+
    (small.length?'<div class="enterprise-tree-compact" style="--compact-columns:'+columns+'">'+
      small.map(cell=>block(cell,true)).join('')+'</div>':'');
  return Boolean(small.length);
}

function enterpriseOfficeFacts(firm, jobAreas) {
  const profile = firm.profile;
  const knownOffice = INSTITUTION_ATLAS.offices[firm.name];
  const fallback = knownOffice && CITY_BY_KEY.get('city:'+knownOffice.city);
  const sites = profile?.sites?.length ? profile.sites : fallback ? [{...knownOffice,country:fallback.country}] : [];
  return sites.map(site=>({...site,kind:site.kind || '公开办公地',
    area:site.area || jobAreas[site.city]}));
}

function employmentDate(row, year) {
  if (row.cohort) return '';
  const dated = [row.updated_on,row.published_at].find(value=>value?.startsWith(year+'-'));
  if (dated) return dated;
  if (row.source_topic?.startsWith(year+' 就业调研') || ['在招','公开职位快照'].includes(row.status)) {
    return row.observed_at?.startsWith(year+'-') ? row.observed_at.slice(0,10) : '';
  }
  return '';
}

function enterpriseJobFacets(row) {
  if (!enterpriseJobFacetCache.has(row)) enterpriseJobFacetCache.set(row,institutionFacets(row,'job_postings'));
  return enterpriseJobFacetCache.get(row);
}

function enterpriseGeography(firms, jobAreas, employmentYear) {
  const locations = [];
  for (const firm of firms) {
    const observed = new Map();
    function add({country, city, area, source, label, kind}) {
      if (!country) return;
      const key = city ? 'city:'+city : area || country;
      if (!observed.has(key)) observed.set(key,{key,country,places:new Set(),firm,sources:new Map(),kinds:new Set()});
      const place = observed.get(key);
      if (city || area) place.places.add(key);
      if (area) place.places.add(area);
      place.kinds.add(kind);
      if (!place.sources.has(kind)) place.sources.set(kind,{url:source,label});
    }
    for (const site of enterpriseOfficeFacts(firm,jobAreas)) add({...site,label:site.city || site.area});
    for (const {table,row} of firm.records) {
      if (table!=='job_postings' || !row.location || ['已下架','地点移出采集范围'].includes(row.status) ||
          (employmentYear && !employmentDate(row,employmentYear))) continue;
      const facets = enterpriseJobFacets(row);
      const kind = row.cohort ? '历史岗位地点' : '公开岗位地点';
      const source = row.source_url;
      const label = row.location;
      if (!facets.places.length) {
        for (const country of facets.countries) add({country,source,label,kind});
        continue;
      }
      for (const key of facets.places) {
        const city = CITY_BY_KEY.get(key);
        const cityName=city?.name || (key.startsWith('city:')?key.slice(5):'');
        const area=cityName?jobAreas[cityName]:key;
        const country=city?.country || area?.slice(0,2) || (facets.countries.length===1?facets.countries[0]:'');
        add({country,city:cityName,area,source,label,kind});
      }
    }
    locations.push(...observed.values());
  }
  return locations;
}

function enterprisePlaceMatches(place, filter) {
  if (!filter) return true;
  if (filter.axis==='places') return place.places.has(filter.value);
  return place.country===filter.value && (filter.axis!=='countryOnly' || !place.places.size);
}

function linkedEnterpriseView(firms, locations, research, jobs, {themes, place, status, theme, byCompany, jobAreas}) {
  const located=place?new Set(locations.filter(item=>enterprisePlaceMatches(item,place)).map(item=>item.firm.id)):null;
  const localJobs=place?jobs.filter(({row})=>{
    const {countries,places}=enterpriseJobFacets(row);
    if (place.axis==='places') return places.some(key=>key===place.value ||
      (key.startsWith('city:') && jobAreas[key.slice(5)]===place.value));
    return countries.includes(place.value) && (place.axis!=='countryOnly' || !places.length);
  }):jobs;
  const statusJobs=localJobs.filter(({row})=>!status || row.status===status);
  const employers=status?new Set(statusJobs.map(({firm})=>firm.id)):null;
  const eligible=firms.filter(firm=>(!located || located.has(firm.id)) && (!employers || employers.has(firm.id)));
  const ids=new Set(eligible.map(firm=>firm.id));
  const scopedResearch=research.filter(({firm})=>ids.has(firm.id));
  const scopedJobs=statusJobs.filter(({firm})=>ids.has(firm.id));
  const stats=enterpriseDirectionStats(themes,scopedResearch,scopedJobs,byCompany);
  const matches=entry=>theme===null || stats.matches.get(entry)?.has(theme);
  const matchingResearch=scopedResearch.filter(matches), matchingJobs=scopedJobs.filter(matches);
  const themeHits=theme===null?null:new Set([...matchingResearch,...matchingJobs].map(({firm})=>firm.id));
  return {firms:themeHits?eligible.filter(firm=>themeHits.has(firm.id)):eligible,stats,
    research:matchingResearch,jobs:matchingJobs,statuses:[...new Set(localJobs.map(({row})=>row.status).filter(Boolean))]};
}

function enterpriseMapEntries(locations, company) {
  const groups = new Map();
  for (const place of locations) {
    const id = company ? place.key : place.firm.id;
    if (!groups.has(id)) groups.set(id,{country:new Set(),places:new Set()});
    const group = groups.get(id);
    group.country.add(place.country);
    for (const key of place.places) group.places.add(key);
  }
  return [...groups.values()].map(group=>({facets:{countries:[...group.country],places:[...group.places]}}));
}

function enterpriseScale(staff) {
  if (!staff) return '规模待核验';
  if (staff.bound==='over') return staff.count>=1000?'大厂':'规模待核验';
  if (staff.count>1000) return '大厂';
  return staff.count===1000 || staff.near_thousand ? '中厂' : '千人以下';
}

function enterpriseRecordList(records, container, year) {
  const recordDate = year ? row=>employmentDate(row,year) : institutionDate;
  const sorted = records.slice().sort((a,b)=>recordDate(b.row).localeCompare(recordDate(a.row)) ||
    a.row.title.localeCompare(b.row.title,'zh-CN'));
  const results=container.querySelector('.institution-results'), more=container.querySelector('.enterprise-more');
  const head=container.querySelector('.enterprise-count');
  head.textContent=sorted.length+' 条';
  let shown=0;
  function append() {
    const batch=sorted.slice(shown,shown+15);
    for (const {row,firm} of batch) {
      const detail=document.createElement('details');
      const snapshot = year && ![row.updated_on,row.published_at].includes(recordDate(row));
      const preview=[firm.name,row.location,row.classification.category,row.status,snapshot?'采集日期':''].filter(Boolean).join(' · ');
      const fields=[['内容摘要',row.summary],['岗位要求',row.skills],['工作地点',row.location],['学历范围',row.education],
        ['原表招聘数量',row.places],['原表时间及资格',row.eligibility],
        [row.cohort?'文件出处':'官网核对信息',row.source_refs],['资料来源',row.publisher]];
      detail.innerHTML='<summary><span>'+esc(row.title)+'<small>'+esc(preview)+'</small></span><time>'+
        esc(recordDate(row))+'</time></summary><dl>'+fields.filter(([,value])=>value).map(([label,value])=>
        '<div><dt>'+label+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>';
      const source=sourceLink(row.source_url);
      if (source) detail.append(evidenceLink(source,row.cohort?'表内来源':row.source_refs?'查看官网职位列表':'查看原文'));
      results.append(detail);
    }
    shown+=batch.length;
    more.hidden=shown>=sorted.length;
  }
  results.replaceChildren();
  if (!sorted.length) results.textContent='当前范围暂无收录。';
  more.onclick=append;
  append();
}

function enterpriseDirectionStats(themes, research, jobs, byCompany) {
  const matches=new Map();
  const series=[{label:'研发披露',color:'research',records:research},{label:'招聘岗位',color:'jobs',records:jobs}];
  for (const line of series) {
    const observed=new Set(), classified=new Set(), axes=themes.map(()=>new Set());
    for (const [i,entry] of line.records.entries()) {
      const {row,firm}=entry;
      if (row.classification.category==='企业业务沿革') continue;
      const unit=byCompany?firm.id:i;
      observed.add(unit);
      if (row.classification.category==='研发投入') continue;
      const text=[row.title,row.summary].filter(Boolean).join(' ').normalize('NFKC');
      const content=row.entity?text.replaceAll(row.entity.normalize('NFKC'),' '):text;
      for (const [axis,theme] of themes.entries()) {
        if (!theme.pattern.test(content)) continue;
        axes[axis].add(unit);
        classified.add(unit);
        if (!matches.has(entry)) matches.set(entry,new Set());
        matches.get(entry).add(axis);
      }
    }
    Object.assign(line,{total:observed.size,matched:classified.size,counts:axes.map(axis=>axis.size)});
  }
  return {series,matches};
}

function enterpriseDirectionScale(line) {
  const target=Math.max(1,...line.counts)/4;
  const power=10**Math.floor(Math.log10(target));
  return 4*Math.max(1,[1,2,5,10].find(base=>base*power>=target)*power);
}

function drawEnterpriseDirections(container, themes, series, selected, scopeLabel, year) {
  const axes=series.map((line,i)=>({...line,unit:i?'个岗位':'条披露',limit:enterpriseDirectionScale(line)}));
  const legend=axes.map(line=>'<span class="enterprise-direction-'+line.color+'"><i></i>'+line.label+' · 已归类 '+line.matched+' '+line.unit+' · 收录 '+line.total+' '+line.unit+'</span>').join('');
  const ticks=[.25,.5,.75,1];
  const centerX=255, centerY=180, radius=151;
  const chartPoint=(axis,ratio)=>{
    const angle=2*Math.PI*axis/themes.length-Math.PI/2;
    return [centerX+Math.cos(angle)*radius*ratio,centerY+Math.sin(angle)*radius*ratio];
  };
  const polygon=ratios=>ratios.map((ratio,axis)=>chartPoint(axis,ratio).map(v=>v.toFixed(2)).join(',')).join(' ');
  const themeAvailable=i=>selected===i || series.some(line=>line.counts[i]);
  const themeControl=(i,caption)=>themeAvailable(i)?' data-direction-theme="'+i+'" role="button" tabindex="0" aria-label="'+
    esc(caption)+'" aria-pressed="'+(selected===i)+'"':'';
  const svg=axes.some(line=>line.matched)?'<svg viewBox="-6 -6 522 374" role="group" aria-label="按双刻度汇总研发披露条数和招聘岗位数的雷达图">'+
    ticks.map(tick=>'<polygon class="enterprise-direction-grid" points="'+polygon(themes.map(()=>tick))+'"/>').join('')+
    themes.map(({label},i)=>{
      const [x,y]=chartPoint(i,1), [tx,ty]=chartPoint(i,1.09);
      const align=tx<centerX-10?'end':tx>centerX+10?'start':'middle';
      const parts=label.length>=7 && align!=='middle' ? label.split(/(?=与)/) : [label];
      const caption=parts.length===1?esc(label):parts.map((part,index)=>
        '<tspan x="'+tx+'" dy="'+(index?'1.05em':'-.38em')+'">'+esc(part)+'</tspan>').join('');
      return '<line class="enterprise-direction-grid" x1="'+centerX+'" y1="'+centerY+'" x2="'+x+'" y2="'+y+'"/>'+
        '<text class="enterprise-direction-label"'+themeControl(i,label)+' x="'+tx+'" y="'+(ty+4)+'" text-anchor="'+align+'">'+caption+'</text>';
    }).join('')+
    axes.map((line,i)=>'<g class="enterprise-direction-'+line.color+'">'+
      ticks.map(tick=>'<text class="enterprise-direction-scale" x="'+(centerX+(i?8:-8))+'" y="'+(chartPoint(0,tick)[1]-3)+'" text-anchor="'+(i?'start':'end')+'">'+(tick*line.limit).toLocaleString('zh-CN')+'</text>').join('')+'</g>').join('')+
    axes.filter(line=>line.matched).map(line=>{
      const ratios=line.counts.map(count=>count/line.limit);
      return '<g class="enterprise-direction-'+line.color+'"><polygon class="enterprise-direction-series" points="'+polygon(ratios)+'"/>'+
        ratios.map((ratio,i)=>{
          if (!ratio) return '';
          const [x,y]=chartPoint(i,ratio);
          const caption=themes[i].label+' · '+line.counts[i]+' '+line.unit;
          return '<circle data-direction-theme="'+i+'" cx="'+x+'" cy="'+y+'" r="4"><title>'+esc(caption)+'</title></circle>';
        }).join('')+'</g>';
    }).join('')+'</svg>':'<p class="enterprise-direction-empty">当前范围暂无可归类的主题。</p>';
  const number=(line,i)=>line.total?line.counts[i].toLocaleString('zh-CN')+' '+line.unit:'—';
  const breakdown='<table><thead><tr><th scope="col">主题</th><th scope="col">研发披露</th><th scope="col">招聘岗位</th></tr></thead><tbody>'+
    themes.map(({label},i)=>'<tr><th scope="row"><button type="button" class="btn" data-direction-theme="'+i+'" aria-pressed="'+
      (selected===i)+'"'+(themeAvailable(i)?'':' disabled')+'>'+esc(label)+'</button></th>'+
      axes.map(line=>'<td>'+number(line,i)+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
  container.innerHTML='<div class="enterprise-card-head"><h4>发展方向分布</h4><span>'+esc(scopeLabel)+'</span></div>'+
    '<div class="enterprise-direction-legend">'+legend+'</div><div class="enterprise-direction-layout">'+svg+breakdown+'</div>'+
    '<p class="enterprise-note">左侧刻度为研发披露条数，右侧刻度为招聘岗位数。每条记录在同一主题计一次。'+
    '一份资料可命中多个主题。研发按公开技术描述匹配，招聘按'+(year?year+' 年':'当前')+'岗位名称与职责匹配。点击主题可筛选当前范围。</p>';
}

function renderAcademicDirectory(container, {institutions, verified_on}) {
  container.innerHTML='<div class="enterprise-card-head"><h3>高校与科研院所</h3><span class="academic-count" aria-live="polite"></span></div>'+
    '<p class="enterprise-note">学科以教育部公布的建设名单为准。院所依据中国科学院名录。核查于 '+esc(verified_on)+'。</p>'+
    '<div class="academic-filters"><label>搜索 <input type="search" placeholder="名称、学科或主题"></label>'+
    '<label>机构类型 <select><option value="">全部</option></select></label></div>'+
    '<div class="enterprise-workspace academic-workspace"><section class="enterprise-card"><div class="enterprise-card-head">'+
    '<h4>学科与研究主题</h4><button type="button" class="btn" data-academic-topic="">全部主题</button></div>'+
    '<div class="enterprise-tree academic-tree" aria-label="高校院所主题矩形树图"></div>'+
    '<p class="enterprise-note">面积按机构数绘制。同一机构在同一主题计一次，可关联多个主题。</p></section>'+
    '<section class="enterprise-card"><div class="enterprise-card-head"><h4>所在地分布</h4>'+
    '<button type="button" class="btn academic-map-reset" hidden>清除地区选择</button></div>'+
    '<div class="enterprise-maps academic-map"></div><p class="enterprise-note academic-map-note"></p></section></div>'+
    '<div class="institution-results"></div><button type="button" class="btn enterprise-more">显示更多</button>';
  const search=container.querySelector('input'), type=container.querySelector('select');
  const results=container.querySelector('.institution-results'), more=container.querySelector('.enterprise-more');
  const tree=container.querySelector('.academic-tree'), map=container.querySelector('.academic-map');
  const allTopics=container.querySelector('[data-academic-topic=""]');
  const mapReset=container.querySelector('.academic-map-reset');
  const counts=new Map();
  for (const row of institutions) counts.set(row.type,(counts.get(row.type)||0)+1);
  for (const [label,count] of counts) type.add(new Option(label+' '+count,label));
  let visible=[], shown=0, topic='', place=null, topicCells=[];
  function append() {
    for (const row of visible.slice(shown,shown+20)) {
      const detail=document.createElement('details');
      detail.innerHTML='<summary><span>'+esc(row.name)+'<small>'+esc([row.type,...row.topics].join(' · '))+'</small></span></summary>'+
        (row.subjects.length?'<p>建设学科　'+esc(row.subjects.join('、'))+'</p>':'')+
        (row.summary?'<p>'+esc(row.summary)+'</p>':'');
      const source=sourceLink(row.source);
      if (source) detail.append(evidenceLink(source,[row.source_title,row.published_at].filter(Boolean).join(' · ')));
      const site=sourceLink(row.site);
      if (site) detail.append(' ',evidenceLink(site,'院所官网'));
      const location=sourceLink(row.location?.source);
      if (location) {
        const paragraph=document.createElement('p');
        paragraph.append(evidenceLink(location,'所在地 · '+row.location.label));
        detail.append(paragraph);
      }
      for (const record of row.evidence || []) {
        const href=sourceLink(record.source);
        if (!href) continue;
        const paragraph=document.createElement('p');
        paragraph.append(evidenceLink(href,[record.title,record.published_at].filter(Boolean).join(' · ')));
        detail.append(paragraph);
      }
      results.append(detail);
      shown++;
    }
    more.hidden=shown>=visible.length;
  }
  function paintTopics() {
    const hasCompact=drawEnterpriseTreemap(tree,topicCells,(cell,compact,style)=>
      '<button type="button" class="enterprise-tile'+(cell.local?'':' enterprise-outside-filter')+'" data-academic-topic="'+esc(cell.name)+'" aria-pressed="'+(topic===cell.name)+
      '" title="'+esc(cell.name)+' · '+cell.value+' 家" style="'+style+'"><span>'+esc(cell.name)+
      (compact?'':'<small>'+cell.value+' 家</small>')+'</span></button>','当前范围暂无研究主题。');
    tree.nextElementSibling.textContent='面积按机构数绘制。一个机构可关联多个主题。'+
      (hasCompact?'小板块保留标题所需的最小尺寸。':'');
  }
  function filter() {
    const query=enterpriseNameKey(search.value);
    const eligible=institutions.filter(row=>(!type.value || row.type===type.value) &&
      enterpriseNameKey([row.name,...row.subjects,...row.topics].join(' ')).includes(query));
    const topics=new Map();
    for (const row of eligible) for (const label of new Set(row.topics)) topics.set(label,(topics.get(label)||0)+1);
    if (!topics.has(topic)) topic='';
    allTopics.setAttribute('aria-pressed',String(!topic));
    const entries=eligible.map(row=>({row,facets:{countries:['CN'],places:row.location?
      [row.location.area,row.location.city?'city:'+row.location.city:''].filter(Boolean):[]}}));
    const scoped=entries.filter(({row})=>!topic||row.topics.includes(topic));
    const fits=({facets})=>enterprisePlaceMatches({country:'CN',places:new Set(facets.places)},place);
    if (place && !scoped.some(fits)) place=null;
    const localTopics=new Set(entries.filter(fits).flatMap(({row})=>row.topics));
    topicCells=[...topics].map(([name,value])=>({name,value,local:localTopics.has(name)}))
      .sort((a,b)=>b.value-a.value || a.name.localeCompare(b.name,'zh-CN'));
    paintTopics();
    map.innerHTML=chinaMap(scoped,'enterprise',place,'家机构');
    mapReset.hidden=!place;
    const mapped=scoped.filter(entry=>entry.facets.places.length).length;
    container.querySelector('.academic-map-note').textContent='已定位 '+mapped+' / '+scoped.length+' 家。可点击省市筛选名单。';
    visible=scoped.filter(fits).map(entry=>entry.row);
    container.querySelector('.academic-count').textContent='匹配 '+visible.length+' 家';
    results.replaceChildren();
    if (!visible.length) results.textContent='当前筛选下没有机构。';
    shown=0;
    append();
  }
  search.oninput=type.onchange=filter;
  function selectTopic(event) {
    const button=event.target.closest('[data-academic-topic]');
    if (!button) return;
    const requested=button.dataset.academicTopic;
    topic=topic===requested?'':requested;
    filter();
    [...container.querySelectorAll('[data-academic-topic]')].find(control=>control.dataset.academicTopic===requested)?.focus({preventScroll:true});
  }
  tree.onclick=allTopics.onclick=selectTopic;
  function selectPlace(event) {
    const mark=event.target.closest('[data-axis]');
    if (!mark) return;
    const {axis,value}=mark.dataset;
    place=place?.axis===axis&&place.value===value?null:{axis,value};
    filter();
    [...map.querySelectorAll('[data-axis]')].find(control=>control.dataset.axis===axis&&control.dataset.value===value)?.focus({preventScroll:true});
  }
  map.onclick=selectPlace;
  map.onkeydown=event=>{
    if ((event.key==='Enter'||event.key===' ') && event.target.closest('svg [data-axis]')) {
      event.preventDefault();
      selectPlace(event);
    }
  };
  mapReset.onclick=()=>{ place=null; filter(); };
  more.onclick=append;
  filter();
  new ResizeObserver(entries=>{
    if (entries[0].contentRect.width) paintTopics();
  }).observe(tree);
}

function renderEnterpriseDirectory() {
  const panel=document.getElementById('tab-directions');
  if (panel.childElementCount) return;
  const directory=enterpriseDirectory(), scope=enterpriseScope;
  const year=directory.rules.employment?.year;
  const directionThemes=Object.entries(directory.rules.development_topics || {})
    .map(([label,pattern])=>({label,pattern:new RegExp(pattern,'iu')}));
  const jobAreas=directory.rules.job_areas || {};
  const academia=directory.rules.academia;
  const partitions=new Map();
  for (const firm of directory.firms.values()) {
    if (!partitions.has(firm.partition)) partitions.set(firm.partition,{dossiers:0,total:0});
    const count=partitions.get(firm.partition);
    count.total++;
    if (directory.rules.profiles?.[firm.name]) count.dossiers++;
  }
  scope.partition ||= Object.keys(ENTERPRISE_PARTITIONS).find(part=>partitions.has(part)) || 'domestic';
  const partLabels={domestic:ENTERPRISE_PARTITIONS.domestic,academia:'国内高校院所',
    international:ENTERPRISE_PARTITIONS.international,unresolved:ENTERPRISE_PARTITIONS.unresolved};
  const hasAcademia=Boolean(academia?.institutions?.length);
  let showAcademia=false;
  panel.innerHTML='<section class="inspector institution-page enterprise-page"><div class="inst-heading"><h2>企业发展方向</h2>'+
    '<span class="inst-head-count" aria-live="polite"></span></div><nav class="inst-partitions" aria-label="资料主体">'+
    Object.entries(partLabels).filter(([part])=>part==='academia'?hasAcademia:part!=='unresolved'||partitions.has(part)).map(([part,label])=>{
      const count=partitions.get(part);
      const total=part==='academia'?academia.institutions.length:count?.dossiers || count?.total || 0;
      return '<button type="button" class="btn" data-enterprise-part="'+part+'">'+label+' '+total+'</button>';
    }).join('')+'</nav><section class="enterprise-card enterprise-academia" hidden></section>'+
    '<div class="enterprise-company-content"><div class="enterprise-workspace"><section class="enterprise-card"><div class="enterprise-card-head"><h3>产业与公司</h3>'+
    '<label>报告年度 <select class="enterprise-year"></select></label></div><nav class="enterprise-path" aria-label="产业下钻路径"></nav>'+
    '<div class="enterprise-tree"></div><p class="enterprise-note"></p><p class="enterprise-scale-count enterprise-note" hidden></p><div class="enterprise-groups"></div></section>'+
    '<section class="enterprise-card enterprise-geography"><div class="enterprise-card-head"><h3></h3><button type="button" class="btn enterprise-map-reset" hidden>清除地区选择</button></div>'+
    '<p class="enterprise-map-note"></p><div class="enterprise-maps inst-maps"></div><div class="enterprise-map-results"></div></section></div>'+
    '<section class="enterprise-development"><div class="enterprise-card-head"><h3>发展方向</h3>'+
    '<span class="enterprise-staff"></span></div>'+(directionThemes.length?'<section class="enterprise-card enterprise-directions-chart"></section>':'')+
    ['研发方向','招聘岗位'].map((name,i)=>
      '<section class="enterprise-card" data-development="'+i+'"><div class="enterprise-card-head"><h4>'+name+(i===1&&year?' · '+year+' 年':'')+
      '</h4><span class="enterprise-count"></span></div>'+
      (i===1?'<label class="enterprise-job-filter">岗位状态 <select><option value="">全部</option></select></label>':'')+
      '<div class="institution-results"></div><button type="button" class="btn enterprise-more">显示更多</button></section>').join('')+
    '<div class="enterprise-employment"></div></section></div></section>';
  const get = selector=>panel.querySelector(selector);
  const yearInput=get('.enterprise-year'), tree=get('.enterprise-tree'), map=get('.enterprise-maps');
  const jobFilter=get('.enterprise-job-filter select'), groups=get('.enterprise-groups');
  const directionChart=get('.enterprise-directions-chart');
  let geographySelection=null;
  let locations=[], mapLocations=[];
  let selectedFirms=[];
  let research=[], currentJobs=[], selectedTheme=null, selectedStatus='';
  let treeFirms=new Map(), matchingFirms=null;
  const recentJobs = ({table,row})=>table==='job_postings' && (!year || employmentDate(row,year));
  function updateTreeSelection() {
    for (const button of get('.enterprise-company-content').querySelectorAll('[data-enterprise-level]')) {
      const matches=matchingFirms && treeFirms.get(button.dataset.enterpriseId)?.some(firm=>matchingFirms.has(firm.id));
      button.classList.toggle('enterprise-outside-filter',Boolean(matchingFirms && !matches));
    }
  }

  function refreshLinked(repaintMap=true) {
    const label=enterpriseScopeName(directory,scope);
    const settings={themes:directionThemes, status:selectedStatus, theme:selectedTheme, byCompany:false, jobAreas};
    const view=linkedEnterpriseView(selectedFirms,locations,research,currentJobs,{...settings,place:geographySelection});
    if (repaintMap) {
      const mapView=geographySelection?linkedEnterpriseView(selectedFirms,locations,research,currentJobs,settings):view;
      const employers=new Set(mapView.firms.map(firm=>firm.id));
      mapLocations=locations.filter(place=>employers.has(place.firm.id));
      drawMap();
    }
    const filtering=!!(geographySelection || selectedStatus || selectedTheme!==null);
    matchingFirms=filtering?new Set(view.firms.map(firm=>firm.id)):null;
    updateTreeSelection();
    showPlaceSelection();
    const dossiers=view.firms.filter(firm=>Object.hasOwn(directory.rules.profiles || {},firm.name));
    get('.inst-head-count').textContent=label+' · '+(dossiers.length ? dossiers.length+' 家企业档案' : view.firms.length+' 家资料主体');
    const scaleCounts=new Map();
    for (const firm of dossiers) {
      const scale=enterpriseScale(firm.profile?.staff);
      scaleCounts.set(scale,(scaleCounts.get(scale)||0)+1);
    }
    const sizes=get('.enterprise-scale-count');
    sizes.hidden=!dossiers.length;
    sizes.textContent=['大厂','中厂','千人以下','规模待核验'].filter(scale=>scaleCounts.has(scale))
      .map(scale=>scale+' '+scaleCounts.get(scale)+' 家').join(' · ');
    const statuses=selectedStatus?[...new Set([...view.statuses,selectedStatus])]:view.statuses;
    jobFilter.replaceChildren(new Option('全部',''),...statuses.map(status=>new Option(status,status)));
    jobFilter.value=selectedStatus;
    if (directionChart) drawEnterpriseDirections(directionChart,directionThemes,view.stats.series,
      selectedTheme,label,year);
    enterpriseRecordList(view.research,get('[data-development="0"]'));
    enterpriseRecordList(view.jobs,get('[data-development="1"]'),year);
    drawEmploymentCoverage(get('.enterprise-employment'),directory,scope,filtering?view:null);
  }

  jobFilter.onchange=()=>{ selectedStatus=jobFilter.value; refreshLinked(); };
  if (directionChart) {
    function selectTheme(target) {
      const button=target.closest('[data-direction-theme]');
      if (!button || button.disabled) return;
      const theme=Number(button.dataset.directionTheme);
      selectedTheme=selectedTheme===theme?null:theme;
      refreshLinked();
      const kind=button.matches('text')?'text':'button';
      const selector='[data-direction-theme="'+theme+'"]';
      (directionChart.querySelector(kind+selector) || directionChart.querySelector('button'+selector))?.focus({preventScroll:true});
    }
    directionChart.onclick=event=>selectTheme(event.target);
    directionChart.onkeydown=event=>{
      if ((event.key==='Enter'||event.key===' ') && event.target.matches('svg text[data-direction-theme]')) {
        event.preventDefault();
        selectTheme(event.target);
      }
    };
  }
  yearInput.onchange=()=>{ scope.year=Number(yearInput.value) || null; drawTree(); };

  function drawTree() {
    const official = !scope.sector && directory.rules.sector_output?.[scope.partition];
    const observed=enterpriseChildren(directory,scope);
    const output=official?enterpriseOutputCells(directory,observed,official):null;
    const children=output?output.filter(cell=>cell.firms.length):observed;
    treeFirms=new Map(children.map(cell=>[cell.id,cell.firms]));
    const valued=children.filter(cell=>cell.value>0);
    const total=(output || valued).reduce((sum,item)=>sum+item.value,0);
    const measured=valued.reduce((sum,item)=>sum+item.weighted,0);
    const countOnly=!valued.length&&children.length>0;
    const blocks=countOnly?children.filter(cell=>cell.firms.length).map(cell=>({...cell,value:cell.firms.length})):valued;
    const money=value=>institutionRevenue({revenue:value,currency:official?.currency || ENTERPRISE_CURRENCIES[scope.partition]});
    const share=cell=>(cell.value/total*100).toLocaleString('zh-CN',{maximumFractionDigits:2})+'%';
    const label=cell=>cell.value ? money(cell.value)+' · '+share(cell) :
      cell.localReport ? institutionRevenue(cell.localReport)+'（原币）' : '产值待估算';
    const equity=cell=>{
      if (cell.level!=='company') return '';
      const firm=cell.firms[0];
      if (!firm.valuation) return firm.profile?.listing?.status==='private'?'未上市':'市值待补';
      const row=firm.valuation;
      const [label,amount]=institutionValuation(row);
      return (row.valuation_kind==='market_cap'?'市值':label)+' '+amount+' · '+row.period_end;
    };
    const control=(cell,caption=label(cell),countPlot=false)=>' data-enterprise-level="'+cell.level+'" data-enterprise-id="'+esc(cell.id)+'" aria-pressed="'+
      (scope[cell.level]===cell.id)+'" title="'+esc([cell.name,caption,cell.value&&!countPlot?(official?.year || scope.year)+' 年度':'',
        equity(cell),cell.report?.evidence || (cell.value&&!countPlot?(official?.label || '来源为纳入样本的公开财报'):'')].filter(Boolean).join(' · '))+'"';
    const hasCompact=drawEnterpriseTreemap(tree,blocks,(cell,_,style)=>{
      const caption=countOnly?cell.value+' 家':label(cell);
      const narrow=cell.pixelWidth<142;
      const showValues=cell.pixelWidth>=68 && cell.pixelHeight>=(narrow?78:58);
      const showValuation=showValues && cell.level==='company' && cell.pixelHeight>=(narrow?132:103);
      return '<button type="button" class="enterprise-tile'+(!showValues?' enterprise-tile-title':'')+
        (showValues && narrow?' enterprise-tile-narrow':'')+'"'+
        control(cell,caption,countOnly)+' style="'+style+'"><span>'+esc(cell.name)+
        (showValues?'<small>'+(narrow && !countOnly?esc(money(cell.value))+'<br>'+esc(share(cell)):esc(caption))+'</small>':'')+
        (showValuation?'<small>'+esc(equity(cell))+'</small>':'')+'</span></button>';
    },'当前层级暂无企业档案。',(cells,width,height)=>fixedEnterpriseTiles(cells,width,height,!countOnly));
    const note=get('.enterprise-company-content .enterprise-tree + .enterprise-note');
    note.textContent=official ? official.year+' 年'+official.region+'总产出。图中展示已收录企业的产业，份额以全部官方分组合计为分母。'+
      official.note+' 下钻后按所选财年和同币种的公司披露估算。' : countOnly ?
      '当前范围暂无可比较的年度营收。面积按收录企业数绘制。' :
      '采用 '+(scope.year || '所选年度')+' 财年 '+(ENTERPRISE_CURRENCIES[scope.partition] || '')+' 合并营收。占比以当前层可估算样本营收合计为分母。'+
      (measured?' 已纳入 '+measured+' / '+children.reduce((n,cell)=>n+cell.firms.length,0)+' 家，合计 '+money(total)+'。':'');
    if (total) note.append(' 面积采用幂次缩放，金额越大，板块越大。金额和占比按原值显示。');
    const officialSource=sourceLink(official?.source);
    if (officialSource) note.append(' ',evidenceLink(officialSource,official.label));
    if (hasCompact) note.append(' 小板块保留标题所需的最小尺寸，悬停可看原始数值。');
    groups.innerHTML=children.map(cell=>'<button type="button" class="btn"'+control(cell)+'>'+esc(cell.name)+'<small>'+
      esc(cell.level==='company'?enterpriseScale(cell.firms[0].profile?.staff)+' · '+label(cell):
        cell.firms.length+' 家 · '+label(cell))+'</small>'+(cell.level==='company'?'<small>'+esc(equity(cell))+'</small>':'')+'</button>').join('');
    updateTreeSelection();
  }

  function showPlaceSelection() {
    for (const mark of map.querySelectorAll('[data-axis]')) {
      const active=geographySelection?.axis===mark.dataset.axis && geographySelection.value===mark.dataset.value;
      mark.classList.toggle('selected',active);
      mark.setAttribute('aria-pressed',String(active));
    }
    get('.enterprise-map-reset').hidden=!geographySelection;
    const visible=mapLocations.filter(place=>enterprisePlaceMatches(place,geographySelection) &&
      (!matchingFirms || matchingFirms.has(place.firm.id)));
    const total=matchingFirms?.size ?? selectedFirms.length;
    get('.enterprise-map-note').textContent='公开办公地、业务地点及岗位工作地。'+(scope.company?
      '同一地点合并，多地可分别显示。':'按地区统计有地点依据的公司，同一公司在同一地区计一次。')+
      '已定位 '+new Set(visible.map(place=>place.firm.id)).size+' / '+total+' 家。';
    const grouped=new Map();
    for (const place of visible) {
      if (!grouped.has(place.key)) grouped.set(place.key,[]);
      grouped.get(place.key).push(place);
    }
    const name=key=>AREA_BY_KEY.get(key)?.name || COUNTRY_NAMES[key] || key.replace(/^city:/,'');
    get('.enterprise-map-results').innerHTML=grouped.size?'<div class="enterprise-location-list">'+[...grouped].map(([key,places])=>
      '<details><summary>'+esc(name(key))+' <small>'+new Set(places.map(item=>item.firm.id)).size+' 家</small></summary>'+
      places.map(place=>'<div class="enterprise-location"><strong>'+esc(place.firm.name)+'</strong>'+
        [...place.sources].map(([kind,{url,label}])=>{
          const href=sourceLink(url);
          return '<span>'+esc(kind+(label?' · '+label:''))+(href?' <a href="'+esc(href.url)+'" target="_blank" rel="noopener noreferrer">原文 ↗</a>':'')+'</span>';
        }).join('')+'</div>').join('')+'</details>').join('')+'</div>':'<p>当前范围暂无可定位的办公地或岗位地点。</p>';
  }

  function drawMap() {
    const domestic=mapLocations.filter(place=>INSTITUTION_ATLAS.domestic.includes(place.country));
    const abroad=mapLocations.filter(place=>!INSTITUTION_ATLAS.domestic.includes(place.country));
    const unit=scope.company?'个地区':'家公司';
    const us=abroad.filter(place=>place.country==='US');
    const usOpen=map.querySelector('.inst-us-detail')?.open ?? !!scope.company;
    map.innerHTML=(domestic.length || scope.partition==='domestic' ? chinaMap(enterpriseMapEntries(domestic,scope.company),'enterprise',null,unit) : '')+
      (abroad.length || scope.partition==='international' ? worldMap(enterpriseMapEntries(abroad,scope.company),null,unit) : '')+
      (us.length ? '<details class="inst-us-detail"'+(usOpen?' open':'')+'><summary>美国州与城市</summary>'+
        countryMap(enterpriseMapEntries(us,scope.company),'US','enterprise',null,unit)+'</details>' : '');
  }

  function draw() {
    const activePart=showAcademia?'academia':scope.partition;
    for (const button of panel.querySelectorAll('[data-enterprise-part]')) {
      button.setAttribute('aria-pressed',String(button.dataset.enterprisePart===activePart));
    }
    const academicPanel=get('.enterprise-academia');
    academicPanel.hidden=!showAcademia;
    get('.enterprise-company-content').hidden=showAcademia;
    get('.inst-heading h2').textContent=showAcademia?'国内高校院所':'企业发展方向';
    if (showAcademia) {
      get('.inst-head-count').textContent=academia.institutions.length+' 家机构档案';
      if (!academicPanel.childElementCount) renderAcademicDirectory(academicPanel,academia);
      return;
    }
    selectedFirms=scopedEnterpriseFirms(directory,scope);
    const partitionFirms=scopedEnterpriseFirms(directory,{partition:scope.partition});
    const yearCounts=new Map();
    for (const firm of partitionFirms) {
      for (const report of firm.annual.values()) {
        if (report.currency===ENTERPRISE_CURRENCIES[scope.partition]) {
          yearCounts.set(report.year,(yearCounts.get(report.year)||0)+1);
        }
      }
    }
    const years=[...yearCounts.keys()].sort((a,b)=>b-a);
    if (!yearCounts.has(scope.year)) scope.year=years.reduce((best,year)=>
      yearCounts.get(year)>(yearCounts.get(best)||0)?year:best,null);
    yearInput.replaceChildren(...(years.length?years.map(year=>new Option(String(year),String(year))):[new Option('暂无','')]));
    if (scope.year) yearInput.value=String(scope.year);
    yearInput.closest('label').hidden=!scope.sector && !!directory.rules.sector_output?.[scope.partition];
    yearInput.disabled=years.length<2;
    const trail=[['root','全部产业'],...[
      ['sector',directory.sectors.get(scope.sector)?.name],['industry',directory.industries.get(scope.industry)?.name],
      ['company',directory.firms.get(scope.company)?.name]
    ].filter(([,label])=>label)];
    get('.enterprise-path').innerHTML=trail.map(([level,label],i)=>i===trail.length-1?
      '<span aria-current="location" tabindex="-1">'+esc(label)+'</span>':
      '<button type="button" class="btn" data-enterprise-back="'+level+'">'+esc(label)+'</button><span aria-hidden="true">›</span>').join('');
    const label=enterpriseScopeName(directory,scope);
    drawTree();
    locations=enterpriseGeography(selectedFirms,jobAreas,year);
    if (geographySelection && !locations.some(place=>enterprisePlaceMatches(place,geographySelection))) geographySelection=null;
    get('.enterprise-geography h3').textContent=scope.company?label+' · 地区分布':'产业地区分布 · '+label;
    const staff=directory.firms.get(scope.company)?.profile?.staff;
    get('.enterprise-staff').replaceChildren();
    if (scope.company) {
      get('.enterprise-staff').append(enterpriseScale(staff));
      if (staff) {
        get('.enterprise-staff').append(' · '+(staff.bound==='over'?'超过 ':staff.approx?'约 ':'')+
          staff.count.toLocaleString('zh-CN')+' 人 · '+staff.as_of+' · '+staff.scope);
        const href=sourceLink(staff.source);
        if (href) get('.enterprise-staff').append(' ',evidenceLink(href,'员工披露'));
      }
    }
    const records=selectedFirms.flatMap(firm=>firm.records.map(entry=>({...entry,firm})));
    research=records.filter(({table,row})=>table==='research_directions'&&row.classification.category!=='产品发布');
    currentJobs=records.filter(recentJobs);
    refreshLinked();
  }

  panel.addEventListener('click',event=>{
    const target=event.target.closest('[data-enterprise-part],[data-enterprise-level],[data-enterprise-back]');
    if (!target) return;
    const {enterprisePart,enterpriseLevel,enterpriseId,enterpriseBack}=target.dataset;
    if (enterprisePart) {
      showAcademia=enterprisePart==='academia';
      if (!showAcademia) {
        const year=enterprisePart===scope.partition?scope.year:null;
        geographySelection=null;
        selectedTheme=null;
        selectedStatus='';
        Object.assign(scope,{partition:enterprisePart,sector:'',industry:'',company:'',year});
      }
    } else if (enterpriseLevel) {
      scope[enterpriseLevel]=enterpriseId;
    } else {
      const levels=['root','sector','industry','company'];
      for (const child of levels.slice(levels.indexOf(enterpriseBack)+1)) scope[child]='';
    }
    draw();
    if (!enterprisePart) get('.enterprise-path [aria-current]').focus({preventScroll:true});
  });
  function selectPlace(target) {
    const mark=target.closest('[data-axis]');
    if (!mark) return;
    const {axis,value}=mark.dataset;
    geographySelection=geographySelection?.axis===axis && geographySelection.value===value ? null : {axis,value};
    refreshLinked(false);
  }
  map.onclick=event=>selectPlace(event.target);
  map.onkeydown=event=>{
    if ((event.key==='Enter'||event.key===' ')&&event.target.closest('svg [data-axis]')) {
      event.preventDefault();
      selectPlace(event.target);
    }
  };
  get('.enterprise-map-reset').onclick=()=>{
    const previous=geographySelection;
    geographySelection=null;
    refreshLinked(false);
    if (previous) {
      [...map.querySelectorAll('[data-axis]')].find(mark=>
        mark.dataset.axis===previous.axis && mark.dataset.value===previous.value)?.focus({preventScroll:true});
    }
  };
  draw();
  new ResizeObserver(entries=>{
    if (!showAcademia && entries[0].contentRect.width) drawTree();
  }).observe(tree);
}

function drawEmploymentCoverage(container, directory, scope, view) {
  const survey=directory.rules.employment;
  if (!survey) return;
  const firms = new Set((view?.firms || scopedEnterpriseFirms(directory,scope)).map(firm=>firm.id));
  const rows = survey.targets.filter(target=>firms.has(directory.firmId(target.company)));
  const countsByFirm=new Map();
  for (const {firm} of view?.jobs || []) countsByFirm.set(firm.id,(countsByFirm.get(firm.id)||0)+1);
  const jobCount = target => {
    const id=directory.firmId(target.company);
    return view?(countsByFirm.get(id)||0):directory.firms.get(id).records
      .filter(({table,row})=>table==='job_postings' && employmentDate(row,survey.year)).length;
  };
  const wasOpen=container.querySelector('details')?.open;
  container.replaceChildren();
  if (!rows.length) return;
  const counts = new Map(rows.map(target=>[target.company,jobCount(target)]));
  const withRoles=rows.filter(target=>counts.get(target.company)).length;
  const sourceOnly=rows.filter(target=>target.sources.length&&!counts.get(target.company)).length;
  const details=document.createElement('details');
  details.className='enterprise-card institution-survey';
  details.tabIndex=0;
  details.open=Boolean(wasOpen);
  details.innerHTML='<summary>'+survey.year+' 年就业调研 · '+withRoles+' / '+rows.length+' 家有岗位样本'+
    (sourceOnly?' · '+sourceOnly+' 家有招聘线索':'')+'</summary><p>核查日期 '+esc(survey.observed_on)+
    '。岗位来自当年公告或当次公开职位快照，按来源所披露的地点记录。</p><table><thead><tr>'+
    '<th>企业或招聘主体</th><th>核查结果</th><th>来源</th></tr></thead><tbody>'+rows.map(target=>{
      const count=counts.get(target.company);
      const refs=target.sources.map(source=>{
        const link=sourceLink(source.url);
        const label=[source.publisher,source.published_on,source.kind].filter(Boolean).join(' · ');
        return link?'<a href="'+esc(link.url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+'</a>':esc(label);
      }).join('<br>');
      const finding=target.finding || target.sources[0]?.evidence || '公开岗位待补采';
      return '<tr><td>'+esc(target.company)+'</td><td>'+esc(count?count+' 条岗位样本':finding)+
        '</td><td>'+refs+'</td></tr>';
    }).join('')+'</tbody></table>';
  container.append(details);
}
