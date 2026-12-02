const INSTITUTION_ATLAS = __RADAR_INSTITUTION_ATLAS__;
const CITY_TIERS = ['一线城市','二线城市','三线城市'];
const CITY_BY_KEY = new Map(INSTITUTION_ATLAS.cities.map(c => ['city:'+c.name,c]));
const AREA_BY_KEY = new Map(INSTITUTION_ATLAS.regions.map(r => [r.code,r]));
const MUNICIPALITIES = {'CN-BJ':'北京','CN-SH':'上海','CN-TJ':'天津','CN-CQ':'重庆'};
const COUNTRY_NAMES = INSTITUTION_ATLAS.countries;
const POLICY_START_YEAR = 1978;
const PLAN_START_YEAR = 1976;
const PLAN_NAMES = ['五五','六五','七五','八五','九五','十五','十一五','十二五','十三五','十四五','十五五'];
const POLICY_TIME_SCALES = [[60, '五年规划'], [12, '逐年'], [3, '按季度'], [1, '按月']];
const EVENT_TIME_SCALES = [[60, '五年规划'], [12, '逐年'], [1, '按月'], ['week', '按周'], ['day', '按日']];
const EVENT_STEP_DAYS = {week:7, day:1};
const DAY_MS = 86400000;
const POLICY_SHARE_BANDS = [[2, '<2%'], [5, '2–<5%'], [10, '5–<10%'], [20, '10–<20%'], [40, '20–<40%'], [Infinity, '≥40%']];
const POLICY_THEME_COLORS = ['#7be3d2','#87bcff','#c4a8ff','#f7c57e','#f297ac','#a1d77f','#f4a077','#8ad9ef'];

function institutionFacets(row, table) {
  const employer = !['economic_policies','political_events'].includes(table);
  const isJob = table === 'job_postings';
  const places = [...(row.classification.places || (row.geo ? row.geo.split('|') : []))];
  const office = employer && !isJob ? INSTITUTION_ATLAS.offices[row.entity] : null;
  if (office && CITY_BY_KEY.has('city:'+office.city)) places.push('city:'+office.city);
  if (isJob) {
    const location = row.location || '';
    for (const city of INSTITUTION_ATLAS.cities) {
      if (!row.classification.countries.includes(city.country)) continue;
      const zh = city.name === '吉林' ? '吉林市' : city.name;
      const en = city.name === '纽约' ? 'New York' : city.en;
      if (location.includes(zh) || new RegExp('\\b'+en.replace(/[.*+?^$\x7b\x7d()|[\]\\]/g,'\\$&')+'\\b','i').test(location)) {
        places.push('city:'+city.name);
      }
    }
    if (!places.length) {
      for (const area of INSTITUTION_ATLAS.regions) {
        if (row.classification.countries.includes(area.code.slice(0,2)) &&
          (location.includes(area.name) || (area.code.startsWith('US-') && location.includes(area.en)))) places.push(area.code);
      }
    }
  }
  const countries = row.classification.countries;
  const industry = row.classification.industry;
  const sector = row.classification.sector;
  const levels = [], tiers = [];
  for (const place of new Set(places)) {
    const city = CITY_BY_KEY.get(place);
    if (place.startsWith('city:')) levels.push('市级');
    else if (AREA_BY_KEY.has(place)) levels.push('省 / 州级');
    else if (COUNTRY_NAMES[place]) levels.push('国家级');
    const tier = city?.tier || CITY_BY_KEY.get('city:'+MUNICIPALITIES[place])?.tier;
    if (tier) tiers.push(CITY_TIERS[tier-1]);
    else if (city?.country === 'CN' || (!city && place.startsWith('city:') && countries.includes('CN'))) tiers.push('样本外城市');
  }
  if (!levels.length) {
    levels.push(row.classification.jurisdiction || (countries.length ? '仅国家归属' : '地域待核验'));
  }
  return {countries,places:[...new Set(places)],level:[...new Set(levels)],tier:[...new Set(tiers)],
    sector:sector?[sector]:[],industry:[industry],entity:[row.entity || '主体待核验']};
}

function institutionTotals(entries, key) {
  const totals = new Map();
  for (const entry of entries) for (const value of new Set(entry.facets[key])) totals.set(value,(totals.get(value)||0)+1);
  return totals;
}

function policyTopics(row,key) {
  const topics = row.classification[key];
  return topics.length ? topics : [POLICY_UNVERIFIED[key]];
}

const POLICY_UNVERIFIED = {orientation:'主题待核验',policy_actions:'措施待核验',event_types:'类型待核验'};

function policyPeriodMatch(row,selection,key,dated) {
  const date = dated(row);
  const inRange = date.length === 4
    ? selection.includeYearOnly && date >= selection.start.slice(0,4) && date <= selection.end.slice(0,4)
    : date >= selection.start && date <= selection.end;
  return date && inRange && policyTopics(row,key).includes(selection.value);
}

function policyTimelineOffset(date, step) {
  const origin = step === 60 ? PLAN_START_YEAR : POLICY_START_YEAR;
  return (Number(date.slice(0,4)) - origin) * 12 + (Number(date.slice(5,7)) || 1) - 1;
}

function policyTimelinePeriods(step, today) {
  const origin = step === 60 ? PLAN_START_YEAR : POLICY_START_YEAR;
  const lastMonth = policyTimelineOffset(today, step);
  const periods = [];
  for (let offset = 0; offset <= lastMonth; offset += step) {
    const year = origin + Math.floor(offset / 12);
    const month = offset % 12;
    const next = new Date(Date.UTC(year, month + step, 0));
    const end = next.toISOString().slice(0,10);
    let label = String(year);
    let years = '';
    if (step === 60) {
      years = year+'–'+next.getUTCFullYear();
      const name = PLAN_NAMES[offset / 60];
      label = name ? '“'+name+'”' : years;
    } else if (step === 3) {
      label += ' Q' + (month / 3 + 1);
    } else if (step === 1) {
      label += '-' + String(month + 1).padStart(2,'0');
    }
    const start = new Date(Date.UTC(year, month, 1)).toISOString().slice(0,10);
    periods.push({start:year < POLICY_START_YEAR ? POLICY_START_YEAR+'-01-01' : start,
      end:end < today ? end : today, label, years, total:0, available:0, counts:new Map(), groupCounts:new Map()});
  }
  return periods;
}

function eventTimelinePeriods(step, today, {from = '', to = ''} = {}) {
  const days = EVENT_STEP_DAYS[step];
  const width = days * DAY_MS;
  const floor = value => {
    const date = new Date(value);
    return step === 'week' ? value - ((date.getUTCDay() + 6) % 7) * DAY_MS : value;
  };
  const end = Date.parse(to && to < today ? to : today);
  const last = floor(end);
  const limit = from ? (step === 'week' ? 104 : 366) : (step === 'week' ? 26 : 45);
  const lower = Math.max(Date.parse(from || POLICY_START_YEAR+'-01-01'), Date.parse(POLICY_START_YEAR+'-01-01'));
  if (lower > end) return [];
  const first = Math.max(last - (limit-1) * width, floor(lower));
  const format = value => new Date(value).toISOString().slice(0,10);
  const periods = [];
  for (let bucket = first; bucket <= last; bucket += width) {
    const start = format(Math.max(lower, bucket));
    const stop = format(Math.min(end, bucket + width - DAY_MS));
    periods.push({start, end:stop, label:start, years:step==='week'?'至 '+stop:'', bucket,
      total:0, available:0, counts:new Map(), groupCounts:new Map()});
  }
  return periods;
}

function policyTopicGroups(config, topics, unknown) {
  const unused = new Set(topics);
  const groups = [];
  for (const [name, labels] of Object.entries(config)) {
    const matching = labels.filter(label => unused.delete(label));
    if (matching.length) groups.push([name, matching]);
  }
  const unverified = unused.delete(unknown);
  if (unused.size) groups.push(['其他主题', [...unused]]);
  if (unverified) groups.push(['', [unknown]]);
  return groups;
}

function policyTopicGroupIndex(key) {
  return new Map(Object.entries(INSTITUTION_ATLAS.policyTopicGroups[key])
    .flatMap(([name,labels])=>labels.map(label=>[label,name])));
}

function countPolicyRecord(period, topics, focus, groupForTopic, unknown) {
  period.available++;
  const enabled = new Set(focus ? topics.filter(topic => focus.has(topic)) : topics);
  if (!enabled.size) return false;
  period.total++;
  const groups = new Set();
  for (const topic of enabled) {
    period.counts.set(topic, (period.counts.get(topic) || 0) + 1);
    if (topic !== unknown) groups.add(groupForTopic.get(topic) || '其他主题');
  }
  for (const group of groups) {
    period.groupCounts.set(group, (period.groupCounts.get(group) || 0) + 1);
  }
  return true;
}

function policyShareLabel(share) {
  const rounded = Number(share.toFixed(1));
  return share > 0 && !rounded ? '<0.1%' : rounded+'%';
}

function policyThemeShare(period, count) {
  return period.total ? 100 * count / period.total : null;
}

function policyThemeCell(period, names, first) {
  const detail = period.start+' 至 '+period.end+'\n'+(period.total
    ? names.map(name => {
      const count = period.groupCounts.get(name) || 0;
      return name+' · '+count+' / '+period.total+' 条（'+policyShareLabel(policyThemeShare(period,count))+'）';
    }).join('\n')
    : period.available ? '所选主题暂无收录' : '当期暂无收录');
  return '<td title="'+esc(detail)+'"'+(!period.total ? ' class="inst-theme-gap"' : '')+'>'+
    '<div class="inst-theme-plot-cell" aria-hidden="true" title="">'+
    (first ? '<svg class="inst-theme-layer" preserveAspectRatio="none"></svg>' : '')+
    '</div></td>';
}

function policyThemeRuns(periods, name, positions) {
  const runs = [];
  let run = [];
  periods.forEach((period, index) => {
    const share = policyThemeShare(period, period.groupCounts.get(name) || 0);
    if (share !== null) {
      run.push([positions[index], 100 - share]);
    } else if (run.length) {
      runs.push(run);
      run = [];
    }
  });
  if (run.length) runs.push(run);
  return runs;
}

function policyThemeCurveSegments(points) {
  const slopes = points.slice(1).map(([x,y], i) => (y - points[i][1]) / (x - points[i][0]));
  const tangent = i => {
    if (i === 0) return slopes[0];
    if (i === points.length - 1) return slopes.at(-1);
    const left = slopes[i-1], right = slopes[i];
    return left * right > 0 ? 2 * left * right / (left + right) : 0;
  };
  return points.slice(1).map(([x,y], i) => {
    const [startX,startY] = points[i];
    const dx = (x - startX) / 3;
    return [startX + dx, startY + dx * tangent(i), x - dx, y - dx * tangent(i+1), x, y];
  });
}

function policyThemeCurvePath(points, segments) {
  return 'M'+points[0].join(' ')+segments.map(segment=>'C'+segment.join(' ')).join('');
}

function policyThemeAt(series, positions, enabled, x, y, scale, preferred) {
  const radius = 8;
  const first = Math.max(0, positions.findLastIndex(point => point <= x-radius));
  const after = positions.findIndex(point => point > x+radius);
  const last = after < 0 ? positions.length-1 : after;
  let nearest = null, best = radius;
  series.forEach((points, index) => {
    if (!enabled(index)) return;
    for (let i=first; i<=last; i++) {
      const startX = positions[i];
      const point = points.get(startX);
      if (!point) continue;
      const startY = point.y;
      let distance = Math.hypot(x-startX, y-startY*scale);
      if (point.curve) {
        const [,a,,b,endX,endY] = point.curve;
        // Use the painted cubic and compare distances in screen pixels.
        let px = startX, py = startY*scale;
        for (let sample=1; sample<=16; sample++) {
          const t = sample/16, inv = 1-t;
          const nextX = startX+(endX-startX)*t;
          const nextY = (inv**3*startY+3*inv*inv*t*a+3*inv*t*t*b+t**3*endY)*scale;
          distance = Math.min(distance, chartSegmentDistance(x,y,px,py,nextX,nextY));
          px = nextX;
          py = nextY;
        }
      }
      if (distance < best || (distance === best && index === preferred)) {
        nearest = index;
        best = distance;
      }
    }
  });
  return nearest;
}

function bindPolicyThemeCurves(section, periods, names, key) {
  const table = section.querySelector('.inst-theme-chart');
  if (!table) return () => {};
  const headers = Array.from(table.querySelectorAll('thead [data-period-end]'));
  const layer = table.querySelector('.inst-theme-layer');
  const viewport = section.querySelector('.inst-scroll');
  const hint = section.querySelector('.inst-theme-hint');
  const legend = section.querySelector('.inst-theme-legend');
  const showAll = legend.querySelector('[data-series-all]');
  const buttons = Array.from(legend.querySelectorAll('[data-series]'));
  const enabled = index => buttons[index].getAttribute('aria-pressed')==='true';
  let positions = [], hitSeries = [], hovered = null;
  function showHover(index) {
    hovered = index;
    Array.from(layer.children).forEach((trace,i) => {
      trace.toggleAttribute('hidden',!enabled(i));
      trace.classList.toggle('inst-theme-muted',index !== null && index !== i);
      trace.classList.toggle('inst-theme-active',index === i);
    });
    if (index === null) hint.hidden = true;
  }
  function syncLegend() {
    showAll.disabled = buttons.every((_,index)=>enabled(index));
    showHover(null);
  }
  function selectSeries(index) {
    buttons.forEach((button,i)=>button.setAttribute('aria-pressed',String(index === null || index === i)));
    syncLegend();
  }
  function draw() {
    if (!table.clientWidth) return;
    const columns = headers.map(header => header.getBoundingClientRect());
    const left = columns[0].left;
    const width = columns.at(-1).right - left;
    positions = columns.map(column => column.left - left + column.width / 2);
    layer.style.width = width+'px';
    layer.setAttribute('viewBox','0 0 '+width+' 100');
    const markerRadius = 2.5;
    const markerHeight = markerRadius*100/layer.clientHeight;
    hitSeries = [];
    layer.innerHTML = names.map((name, index) => {
      const gradient = 'inst-theme-fill-'+key+'-'+index;
      const runs = policyThemeRuns(periods, name, positions);
      const points = new Map();
      hitSeries.push(points);
      const curves = runs.map(run => {
        const segments = policyThemeCurveSegments(run);
        run.forEach(([x,y], i)=>points.set(x,{y, curve:segments[i]}));
        if (run.length === 1) return '';
        const path = policyThemeCurvePath(run, segments);
        return '<path d="'+path+' L'+run.at(-1)[0]+' 100 H'+run[0][0]+' Z" fill="url(#'+gradient+')"/>'+
          '<path class="inst-theme-halo" d="'+path+'"/><path class="inst-theme-line" d="'+path+'"/>';
      }).join('');
      const dots = runs.flatMap(run => run.map(([x,y]) =>
        '<ellipse cx="'+x+'" cy="'+y+'" rx="'+markerRadius+'" ry="'+markerHeight+'"/>')).join('');
      return '<g style="--theme-line:'+POLICY_THEME_COLORS[index % POLICY_THEME_COLORS.length]+'">'+
        '<defs><linearGradient id="'+gradient+'" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="100">'+
        '<stop offset="0" stop-opacity=".36"/><stop offset="1" stop-opacity=".045"/></linearGradient></defs>'+curves+dots+'</g>';
    }).join('');
    syncLegend();
  }
  function clearHover() {
    if (hovered !== null) showHover(null);
  }
  function locateCurve(event) {
    const plot = event.target.closest('.inst-theme-plot-cell');
    if (!plot || event.pointerType==='touch' || !positions.length) return null;
    const bounds = layer.getBoundingClientRect();
    const x = event.clientX-bounds.left, y = event.clientY-bounds.top;
    const index = policyThemeAt(hitSeries, positions, enabled, x, y, bounds.height/100, hovered);
    return index === null ? null : {index,plot};
  }
  viewport.onpointermove = event => {
    const hit = locateCurve(event);
    const index = hit?.index ?? null;
    if (index !== hovered) showHover(index);
    if (!hit) return;
    const period = periods[hit.plot.parentElement.cellIndex-1];
    const count = period.groupCounts.get(names[index]) || 0;
    const share = policyThemeShare(period,count);
    hint.innerHTML = '<strong>'+esc(names[index])+'</strong><div>'+heatPeriodLabel({first:period.start,last:period.end})+'</div>'+
      (share === null ? '' : '<small>'+count+' / '+period.total+' 条 · '+esc(policyShareLabel(share))+'</small>');
    hint.hidden = false;
    const frame = section.getBoundingClientRect();
    hint.style.left = Math.max(6,Math.min(event.clientX-frame.left+12,frame.width-hint.offsetWidth-6))+'px';
    hint.style.top = Math.max(6,event.clientY-frame.top-hint.offsetHeight-10)+'px';
  };
  viewport.onpointerleave = clearHover;
  viewport.onpointercancel = clearHover;
  viewport.addEventListener('scroll',clearHover,{passive:true});
  viewport.ondblclick = event => {
    const hit = locateCurve(event);
    if (!hit) return;
    event.preventDefault();
    selectSeries(hit.index);
  };
  legend.onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    event.stopPropagation();
    if (event.detail > 1) return;
    if (button === showAll) { selectSeries(null); return; }
    const active = button.getAttribute('aria-pressed')==='true';
    button.setAttribute('aria-pressed', String(!active));
    syncLegend();
  };
  legend.ondblclick = event => {
    const button = event.target.closest('[data-series]');
    if (!button) return;
    event.preventDefault();
    selectSeries(Number(button.dataset.series));
  };
  const observer = new ResizeObserver(draw);
  observer.observe(table);
  draw();
  return () => observer.disconnect();
}

function policyTimelineScrollState(viewport) {
  return viewport && {step:Number(viewport.dataset.step) || viewport.dataset.step,
    left:viewport.scrollLeft, end:viewport.dataset.visibleEnd, atEnd:viewport.dataset.atEnd === 'true'};
}

const POLICY_TIMELINE_SCROLL_CONTROLS = '<div class="inst-time-scroll" hidden><button type="button" class="btn" data-scroll="start">最早</button>'+
  '<input type="range" min="0" step="1" aria-label="横向浏览时间轴">'+
  '<button type="button" class="btn" data-scroll="end">最新</button><span class="inst-visible-period"></span></div>';

function attachPolicyTimelineScroll(container, step, previous) {
  const viewport = container.querySelector('.inst-scroll');
  if (!viewport) return () => {};
  const headers = [...viewport.querySelectorAll('[data-period-end]')];
  const controls = container.querySelector('.inst-time-scroll');
  const slider = controls.querySelector('input');
  const label = controls.querySelector('.inst-visible-period');
  const first = controls.querySelector('[data-scroll="start"]');
  const last = controls.querySelector('[data-scroll="end"]');
  const maxScroll = () => viewport.scrollWidth - viewport.clientWidth;
  let previousMax = maxScroll();
  let atEnd = !previous || previous.atEnd;
  if (atEnd) {
    viewport.scrollLeft = previousMax;
  } else if (previous.step === step) {
    viewport.scrollLeft = previous.left;
  } else {
    const anchor = headers.find(header => header.dataset.periodEnd >= previous.end);
    if (anchor) viewport.scrollLeft = anchor.offsetLeft + anchor.offsetWidth - viewport.clientWidth;
  }
  function sync() {
    if (!viewport.clientWidth) return;
    const maximum = maxScroll();
    if (maximum !== previousMax && atEnd) viewport.scrollLeft = maximum;
    previousMax = maximum;
    controls.hidden = maximum <= 1;
    slider.max = maximum;
    slider.value = viewport.scrollLeft;
    first.disabled = viewport.scrollLeft <= 1;
    atEnd = last.disabled = viewport.scrollLeft >= maximum - 1;
    const visibleStart = viewport.scrollLeft + viewport.querySelector('thead th').offsetWidth;
    const visibleEnd = viewport.scrollLeft + viewport.clientWidth;
    const midpoint = header => header.offsetLeft + header.offsetWidth / 2;
    const start = headers.find(header => midpoint(header) >= visibleStart);
    const end = headers.findLast(header => midpoint(header) <= visibleEnd);
    if (start && end && start.offsetLeft <= end.offsetLeft) {
      const range = start === end ? end.dataset.periodLabel : start.dataset.periodLabel + ' 至 ' + end.dataset.periodLabel;
      label.textContent = range;
      slider.setAttribute('aria-valuetext', range);
      viewport.dataset.visibleEnd = end.dataset.periodEnd;
    }
    viewport.dataset.atEnd = String(atEnd);
  }
  viewport.addEventListener('scroll', sync, {passive:true});
  slider.oninput = () => { viewport.scrollLeft = slider.valueAsNumber; sync(); };
  first.onclick = () => { viewport.scrollLeft = 0; sync(); };
  last.onclick = () => { viewport.scrollLeft = maxScroll(); sync(); };
  const observer = new ResizeObserver(sync);
  observer.observe(viewport);
  sync();
  return () => observer.disconnect();
}

function drawPolicyTimeline(container,rows,key,step,today,selected,dated,policyFocus,dateRange,expandedGroups) {
  const previousChart = policyTimelineScrollState(container.querySelector('.inst-theme-trend .inst-scroll'));
  const previousHeatmap = policyTimelineScrollState(container.querySelector('.inst-topic-heatmap .inst-scroll'));
  const hiddenThemes = new Set(Array.from(container.querySelectorAll('.inst-theme-legend [aria-pressed=false]'), button => button.textContent));
  const rangeEnd = new Date(today+'T12:00:00Z');
  rangeEnd.setUTCDate(rangeEnd.getUTCDate()-29);
  const recentStart = rangeEnd.toISOString().slice(0,10);
  const recent = {start:recentStart,end:today,total:0,available:0,counts:new Map(),groupCounts:new Map()};
  const recentRows = [];
  const eventPage = key === 'event_types';
  const heading = eventPage ? '政治事件类型' : key === 'policy_actions' ? '政策措施取向' : '政策导向';
  const shareHeading = eventPage ? '政治事件类型占比随时间变化' :
    key === 'policy_actions' ? '政策措施占比随时间变化' : '政策主题占比随时间变化';
  const eventDays = EVENT_STEP_DAYS[step];
  const periods = eventDays ? eventTimelinePeriods(step,today,dateRange) : policyTimelinePeriods(step,today);
  const includeYearOnly = step >= 12;
  const focus = key === 'orientation' && !policyFocus.has('all')
    ? new Set([...policyFocus].flatMap(id => INSTITUTION_ATLAS.policyFocus[id].topics)) : null;
  const config = INSTITUTION_ATLAS.policyTopicGroups[key];
  const groupForTopic = policyTopicGroupIndex(key);
  const unknown = POLICY_UNVERIFIED[key];
  const all = new Set();
  for (const row of rows) {
    const date = dated(row);
    if (!date || date < String(POLICY_START_YEAR) || date > today) continue;
    const topics = policyTopics(row,key);
    if (date.length === 10 && date >= recentStart && countPolicyRecord(recent,topics,focus,groupForTopic,unknown)) {
      recentRows.push(row);
    }
    if (date.length < (eventDays ? 10 : includeYearOnly ? 4 : 7)) continue;
    const index = eventDays
      ? Math.floor((Date.parse(date) - periods[0]?.bucket) / (eventDays * DAY_MS))
      : Math.floor(policyTimelineOffset(date, step) / step);
    const period = periods[index];
    if (!period) continue;
    countPolicyRecord(period,topics,focus,groupForTopic,unknown);
    for (const t of topics) all.add(t);
  }
  if (key === 'orientation') {
    for (const item of Object.values(INSTITUTION_ATLAS.policyFocus)) for (const topic of item.topics) all.add(topic);
  }
  const groups = policyTopicGroups(config, all, unknown);
  const enabled = topic => !focus || focus.has(topic);
  const topics = groups.flatMap(([, labels]) => labels).filter(enabled);
  const groupNames = groups.filter(([name, labels])=>name && labels.some(enabled)).map(([name])=>name);
  function cell(period, topic, groupButton = '') {
    const n = (groupButton ? period.groupCounts : period.counts).get(topic) || 0;
    if (!n) {
      const value = period.total ? '0%' : '—';
      const description = topic+' · '+(period.total?'有收录，未命中':period.available?'该期所选主题没有收录':'该期没有收录');
      return '<td class="'+(period.total?'inst-zero':'inst-unsampled')+'">'+(groupButton
        ? '<button type="button"'+groupButton+' title="'+esc(description)+'" aria-label="'+esc(description)+'">'+value+'</button>'
        : '<span title="'+esc(description)+'">'+(period.total?'0':'—')+'</span>')+'</td>';
    }
    const share = Number((100*n/period.total).toFixed(1));
    const formatted = policyShareLabel(100*n/period.total);
    const band = POLICY_SHARE_BANDS.findIndex(([upper]) => share < upper) + 1;
    const description=topic+' · '+n+' / '+period.total+' 条（'+formatted+'）';
    const action = groupButton || (' data-topic="'+esc(topic)+'" data-start="'+period.start+'" data-end="'+period.end+
      '" aria-pressed="'+(selected?.start===period.start && selected.end===period.end && selected.value===topic)+
      '"'+(includeYearOnly?' data-year-only':''));
    return '<td><button type="button"'+action+' title="'+esc(description)+'" aria-label="'+esc(description)+
      '" class="inst-share-'+band+'">'+esc(formatted)+'<small>'+n+' 条</small></button></td>';
  }
  function topicRow(topic) {
    if (!enabled(topic)) {
      return '<tr class="inst-topic-off"><th scope="row">'+esc(topic)+' <small>关闭</small></th>'+
        (periods.length?'<td colspan="'+periods.length+'"></td>':'')+'</tr>';
    }
    return '<tr><th scope="row">'+esc(topic)+'</th>'+periods.map(p=>cell(p,topic)).join('')+'</tr>';
  }
  function topicGroup([name, labels], index) {
    if (!name) return '<tbody>'+labels.map(topicRow).join('')+'</tbody>';
    const id = key+'-topic-group-'+index;
    const open = expandedGroups.has(name);
    const active = labels.some(enabled);
    const toggle = ' data-group-toggle="'+index+'" aria-controls="'+id+'" aria-expanded="'+open+'"';
    return '<tbody><tr class="inst-group-heading'+(active?'':' inst-topic-off')+'"><th scope="row">'+
      '<button type="button" class="inst-group-name"'+toggle+'><span>'+esc(name)+'</span>'+
      (active?'':' <small>关闭</small>')+'</button></th>'+
      (active?periods.map(p=>cell(p,name,toggle)).join(''):periods.length?'<td colspan="'+periods.length+'"></td>':'')+
      '</tr></tbody><tbody class="inst-group-topics" id="'+id+'"'+(open?'':' hidden')+'>'+
      (open?labels.map(topicRow).join(''):'')+'</tbody>';
  }
  const periodHeaders = periods.map(p => {
    const hasSubtitle = p.years && p.years !== p.label;
    const caption = hasSubtitle ? p.label+' '+p.years : p.label;
    return '<th scope="col" data-period-end="'+p.end+'" data-period-label="'+esc(caption)+'" title="'+p.start+' 至 '+p.end+'">'+esc(p.label)+
      (hasSubtitle?'<small>'+esc(p.years)+'</small>':'')+'<small>'+p.total+(focus?' / '+p.available:'')+' 条</small></th>';
  }).join('');
  const trend = '<section class="inst-trend inst-theme-trend"><h3>'+shareHeading+'</h3>'+
    (groupNames.length && periods.some(p=>p.total)
      ? '<div class="inst-theme-legend" role="group" aria-label="显示或隐藏主题曲线">'+
        '<button class="btn" type="button" data-series-all>全部显示</button>'+
        groupNames.map((name,index)=>'<button class="btn" type="button" data-series="'+index+'" title="单击切换显示，双击仅显示此主题" aria-pressed="'+
          !hiddenThemes.has(name)+'" style="--theme-line:'+POLICY_THEME_COLORS[index % POLICY_THEME_COLORS.length]+'">'+esc(name)+'</button>').join('')+
        '</div>'+
        POLICY_TIMELINE_SCROLL_CONTROLS+
        '<div class="inst-scroll" tabindex="0" role="region" aria-label="'+shareHeading+'" data-step="'+step+'">'+
        '<table class="inst-theme-chart"><thead><tr><th scope="col">占比</th>'+periodHeaders+'</tr></thead><tbody>'+
        '<tr><th scope="row"><div class="inst-theme-axis"><span>100%</span><span>75%</span><span>50%</span><span>25%</span><span>0%</span></div></th>'+
        periods.map((period,index)=>policyThemeCell(period,groupNames,index===0)).join('')+'</tr></tbody></table></div>'+
        '<div class="heat-hint inst-theme-hint" hidden></div>'+
        '<p>圆点表示各期实际占比，斜纹表示当期暂无收录。双击曲线只显示该主题。</p>'
      : '<p>当前范围暂无可绘制的大主题记录。</p>')+'</section>';
  const recentTopics = topics.filter(topic=>recent.counts.has(topic)).map(topic=>[topic, recent.counts.get(topic)]);
  const recentPanel='<section class="inst-trend inst-recent-summary"><div class="inst-recent"><h3>近 30 天收录</h3><strong>'+
    (focus?'所选 '+recent.total+' / 全部 '+recent.available:recent.total)+' 条</strong><span>'+recent.start+' 至 '+today+'</span></div>'+
    (recentRows.length?'<div class="inst-recent-records" role="region" aria-label="近 30 天收录记录" tabindex="0">'+
      '<ol class="inst-compact-records"></ol></div>':'<p>当前范围近 30 天暂无收录。</p>')+
    '<div class="inst-recent-topics">'+
    (focus && !recentTopics.length ? '<span>'+(focus.size?'所选主题暂无命中':'主题已关闭')+'</span>' : '')+
    recentTopics.map(([t,n])=>'<button type="button" class="btn" data-topic="'+esc(t)+'" data-start="'+recent.start+
      '" data-end="'+recent.end+'" aria-pressed="'+(selected?.start===recent.start && selected.end===recent.end && selected.value===t)+
      '">'+esc(t)+' '+n+'</button>').join('')+'</div></section>';
  const legend = '<div class="inst-share-legend"><strong>当期占比</strong><span class="inst-zero">0%</span>'+
    POLICY_SHARE_BANDS.map(([,text],i)=>'<span class="inst-share-'+(i+1)+'">'+esc(text)+'</span>').join('')+
    '<span class="inst-unsampled">— 暂无收录</span>'+
    (groups.some(([name])=>name)?'<button type="button" class="btn" data-expand-groups>全部展开</button>':'')+'</div>';
  const scales = eventPage ? EVENT_TIME_SCALES : POLICY_TIME_SCALES;
  container.innerHTML='<div class="inst-policy-controls" role="group" aria-label="图表筛选"><div class="inst-trend-controls">'+
    (eventPage?'':[['orientation','政策主题'],['policy_actions','政策措施取向']].map(([axis,title])=>
      '<button type="button" class="btn" data-trend="'+axis+'" aria-pressed="'+(axis===key)+'">'+title+'</button>').join(''))+
    '<span class="inst-time-scales" role="group" aria-label="时间刻度">'+scales.map(([n,text])=>
      '<button type="button" class="btn" data-step="'+n+'" aria-pressed="'+(step===n)+'">'+text+'</button>').join('')+'</span>'+
    '</div>'+(key==='orientation'?'<div class="inst-topic-focus" role="group" aria-label="经济政策专题">'+
      Object.entries({all:{label:'全部主题'},...INSTITUTION_ATLAS.policyFocus}).map(([id,item])=>
        '<button type="button" class="btn" data-focus="'+id+'" aria-pressed="'+policyFocus.has(id)+'">'+esc(item.label)+'</button>').join('')+'</div>':'')+
    '</div>'+recentPanel+trend+'<section class="inst-trend inst-topic-heatmap"><h3>'+heading+'变化</h3>'+legend+POLICY_TIMELINE_SCROLL_CONTROLS+
    '<div class="inst-scroll" tabindex="0" role="region" aria-label="可横向滚动的'+heading+'热图" data-step="'+step+
    '"><table class="inst-matrix"><thead><tr><th scope="col">主题 / 收录</th>'+
    periodHeaders+'</tr></thead>'+
    groups.map(topicGroup).join('')+'</table></div>'+
    '<p>大主题按当期命中任一开启细项的文件去重计算。点击大主题展开，点击细项色块可查看原文。'+
    (focus?'列头显示所选主题与全部收录条数。占比分母按当期命中任一开启主题的文件去重计算。':'')+
    (step===60?'五年周期沿用中国规划时间表。历史收录从 '+POLICY_START_YEAR+' 年开始，当前周期统计至 '+today+'。':'')+
    (eventDays && periods.length ? '当前时间轴 '+periods[0].start+' 至 '+periods.at(-1).end+
      '，修改截止日期可回看历史。'+(step==='week'?'每周从周一开始。':'') : '')+
    (!includeYearOnly?'仅记录年份的文件计入年度或五年视图。':'')+'各时期的档案来源和数量可能不同。</p></section>';
  if (recentRows.length) {
    container.querySelector('.inst-recent-records ol').replaceChildren(...recentRows.map(compactInstitutionRecord));
  }
  const matrix = container.querySelector('.inst-matrix');
  const groupControls = [...matrix.querySelectorAll('.inst-group-name')];
  const expand = container.querySelector('[data-expand-groups]');
  const allOpen = () => groupControls.every(button=>button.getAttribute('aria-expanded')==='true');
  const syncExpand = () => { if (expand) expand.textContent = allOpen() ? '全部收起' : '全部展开'; };
  function showGroup(button, open) {
    const [name, labels] = groups[Number(button.dataset.groupToggle)];
    const heading = button.closest('tr');
    const details = heading.parentElement.nextElementSibling;
    if (open) {
      expandedGroups.add(name);
      if (!details.rows.length) details.innerHTML = labels.map(topicRow).join('');
    } else {
      expandedGroups.delete(name);
    }
    details.hidden = !open;
    for (const toggle of heading.querySelectorAll('[data-group-toggle]')) toggle.setAttribute('aria-expanded',open);
  }
  matrix.addEventListener('click', event => {
    const button = event.target.closest('[data-group-toggle]');
    if (!button) return;
    showGroup(button, button.getAttribute('aria-expanded')!=='true');
    syncExpand();
  });
  if (expand) expand.onclick = () => {
    const open = !allOpen();
    for (const button of groupControls) showGroup(button,open);
    syncExpand();
  };
  syncExpand();
  const stopCurves = bindPolicyThemeCurves(container.querySelector('.inst-theme-trend'), periods, groupNames, key);
  const stopChart = attachPolicyTimelineScroll(container.querySelector('.inst-theme-trend'), step, previousChart);
  const stopHeatmap = attachPolicyTimelineScroll(container.querySelector('.inst-topic-heatmap'), step, previousHeatmap);
  return () => { stopCurves(); stopChart(); stopHeatmap(); };
}

function axisBars(entries, key, heading, fixed, selected, labelFor = value => value) {
  const values = institutionTotals(entries, key);
  const names = fixed || [...values.keys()].sort((a,b) => values.get(b)-values.get(a) || a.localeCompare(b,'zh-CN'));
  const max = Math.max(1,...values.values());
  const bars = names.map(name => {
    const n = values.get(name)||0;
    return '<button type="button" class="inst-bar" data-axis="'+key+'" data-value="'+esc(name)+'" aria-pressed="'+
      (selected?.axis===key && selected.value===name)+'" '+(n?'':'disabled')+'><span>'+esc(labelFor(name))+'</span>'+
      '<i><b style="width:'+(100*n/max)+'%"></b></i><strong>'+n+'</strong></button>';
  }).join('');
  return '<section class="inst-axis"><h4>'+heading+'</h4><div class="inst-axis-items" tabindex="0" role="region" aria-label="'+esc(heading)+'">'+
    (bars || '<p class="inst-axis-empty">暂无记录</p>')+'</div></section>';
}

function chinaMap(entries, table, selection, unit = '条') {
  const map = INSTITUTION_ATLAS.chinaMap;
  const counts = institutionTotals(entries,'places');
  const countryCounts = institutionTotals(entries,'countries');
  const national = counts.get('CN') || 0;
  const unlocated = entries.filter(entry=>entry.facets.countries.includes('CN')&&!entry.facets.places.length).length;
  const policy = ['economic_policies','political_events'].includes(table);
  const badge = (axis, label, count) => count ? '<button type="button" data-axis="'+axis+'" data-value="CN" aria-pressed="'+
    (selection?.axis===axis && selection.value==='CN')+'">'+label+' <b>'+count+'</b></button>' : '';
  const areas = map.regions.map(({code,name,path}) => {
    const province = code.startsWith('CN-');
    const axis = province ? 'places' : 'countries';
    const n = (province ? counts : countryCounts).get(code) || 0;
    const active = selection?.axis===axis && selection.value===code;
    const label = esc(name)+' · '+n+' '+unit;
    const controls = n || unit==='条' ? ' data-axis="'+axis+'" data-value="'+code+'" tabindex="0" role="button" aria-label="'+label+
      '" aria-pressed="'+active+'"' : '';
    return '<path class="inst-area '+(n?'observed ':'')+(n>=5?'frequent ':'')+(active?'selected':'')+'" d="'+path+
      '"'+controls+'><title>'+label+'</title></path>';
  }).join('');
  const cities = Object.entries(map.cities).flatMap(([name,[x,y]])=>counts.has('city:'+name)?[{name,x,y}]:[]);
  const shoreCodes = new Set(['CN-GX','CN-GD','CN-HI','CN-FJ','TW','HK','MO']);
  const shore = map.regions.filter(({code})=>shoreCodes.has(code)).map(({path})=>
    '<path class="inst-sea-land" d="'+path+'"/>').join('');
  const total = unit==='条' ? entries.length+' 条国内记录' : entries.length+' '+unit;
  return '<section class="inst-country"><header><h4>中国</h4><span>'+total+'</span></header>'+
    '<figure class="inst-china-figure" aria-label="中国地域分布">'+
    '<svg class="inst-provinces inst-china-map" viewBox="0 0 '+map.width+' '+map.height+
    '" role="group" aria-label="省市分布">'+areas+mapCityPins(cities,counts,selection,map.width-120,unit)+'</svg>'+
    '<figure class="inst-sea-inset"><svg viewBox="'+map.sea.viewBox.join(' ')+'" role="img" aria-label="南海诸岛附图">'+
    shore+'<path class="inst-sea-land" d="'+map.sea.islands+'"/>'+
    '<path class="inst-south-sea" d="'+map.sea.dashes+'" aria-label="南海断续线"/></svg>'+
    '<figcaption>南海诸岛</figcaption></figure></figure>'+
    '<div class="inst-map-notes">'+badge('places','国家级',national)+
    badge('countryOnly',policy?'未定位至具体范围':'仅国家归属',unlocated)+'</div></section>';
}

function mapCityPins(cities, counts, selection, labelBoundary, unit = '条') {
  const labels = [];
  return cities.sort((a,b)=>counts.get('city:'+b.name)-counts.get('city:'+a.name)).map(city=>{
    const key = 'city:'+city.name, n = counts.get(key), radius = Math.min(10,3+Math.sqrt(n));
    const active = selection?.axis==='places' && selection.value===key;
    const label = esc(city.name)+' · '+n+' '+unit;
    const canLabel = labels.length<4 && labels.every(p=>Math.abs(city.x-p.x)>75 || Math.abs(city.y-p.y)>20);
    if (canLabel) labels.push(city);
    const left = city.x>labelBoundary, x = city.x+(left?-1:1)*(radius+4);
    return '<g class="inst-pin '+(active?'selected':'')+'" data-axis="places" data-value="'+esc(key)+
      '" role="button" tabindex="0" aria-label="'+label+'" aria-pressed="'+active+'"><title>'+label+
      '</title><circle class="pin-target" cx="'+city.x+'" cy="'+city.y+'" r="'+Math.max(10,radius)+
      '"/><circle cx="'+city.x+'" cy="'+city.y+'" r="'+radius+'"/>'+
      (canLabel?'<text x="'+x+'" y="'+(city.y+3)+'" text-anchor="'+(left?'end':'start')+'">'+esc(city.name)+' · '+n+'</text>':'')+'</g>';
  }).join('');
}

function countryMap(entries, code, table, chosen, unit = '条') {
  const group = entries.filter(e => e.facets.countries.includes(code));
  const counts = institutionTotals(group,'places');
  const active = key => chosen?.axis === 'places' && chosen.value === key;
  const attributes = (key,label) => ' data-axis="places" data-value="'+esc(key)+'" role="button" tabindex="0" aria-label="'+
    esc(label)+'" aria-pressed="'+active(key)+'"';
  const areas = INSTITUTION_ATLAS.regions.filter(a => a.code.startsWith(code+'-')).map(a => {
    const n = counts.get(a.code)||0;
    return '<path class="inst-area '+(n?'observed ':'')+(n>=5?'frequent ':'')+(active(a.code)?'selected':'')+'" d="'+a.path+'"'+
      (n?attributes(a.code,a.name+' '+n+' '+unit):'')+'><title>'+esc(a.name)+' · '+n+' '+unit+
      (unit==='条'?'直接定位到省州的记录':'')+'</title></path>';
  }).join('');
  const cities = INSTITUTION_ATLAS.cities.filter(c => c.country===code && counts.has('city:'+c.name))
    .sort((a,b) => counts.get('city:'+b.name)-counts.get('city:'+a.name));
  const labels = [];
  const pins = cities.map(c => {
    const key = 'city:'+c.name, n=counts.get(key), radius=Math.min(10,3+Math.sqrt(n));
    const label = c.name+' · '+n;
    const canLabel = labels.length<4 && labels.every(p => Math.abs(c.x-p.x)>75 || Math.abs(c.y-p.y)>20);
    if (canLabel) labels.push(c);
    const left = c.x>380, x=c.x+(left?-1:1)*(radius+4);
    return '<g class="inst-pin '+(active(key)?'selected':'')+'"'+attributes(key,label+' '+unit)+'><title>'+esc(label)+
      ' '+unit+'</title><circle class="pin-target" cx="'+c.x+'" cy="'+c.y+'" r="'+Math.max(10,radius)+'"/><circle cx="'+c.x+
      '" cy="'+c.y+'" r="'+radius+'"/>'+(canLabel?'<text x="'+x+'" y="'+(c.y+3)+'" text-anchor="'+(left?'end':'start')+
      '">'+esc(label)+'</text>':'')+'</g>';
  }).join('');
  const nat = counts.get(code)||0, unknown = group.filter(e=>!e.facets.places.length && e.facets.countries.includes(code)).length;
  const policy = ['economic_policies','political_events'].includes(table);
  const badge = (text,n,key,axis) => n ? '<button type="button" data-axis="'+axis+'" data-value="'+esc(key)+'">'+
    text+' <b>'+n+'</b></button>' : '';
  return '<section class="inst-country"><header><h4>'+COUNTRY_NAMES[code]+'</h4><span>'+group.length+' '+unit+'</span></header>'+
    '<svg class="inst-provinces" viewBox="0 0 485 295" role="group" aria-label="'+COUNTRY_NAMES[code]+'地域分布">'+areas+pins+'</svg>'+
    '<div class="inst-map-notes">'+badge('国家级',nat,code,'places')+
    (unknown ? '<button type="button" data-axis="countryOnly" data-value="'+code+'">'+
      (policy?'未定位至具体范围':'仅国家归属')+' <b>'+unknown+'</b></button>' : '')+
    (!group.length?'<span>当前筛选下无记录</span>':'')+'</div></section>';
}

function institutionRevenue(row) {
  return (Number(row.revenue)/1e8).toLocaleString('zh-CN',{maximumFractionDigits:3})+
    (row.currency==='USD'?' 亿美元':row.currency==='CNY'?' 亿元人民币':' 亿 '+row.currency);
}

function institutionValuation(row) {
  const label = {market_cap:'收盘市值估算', post_money:'投后估值', funding_value:'融资估值'}[row.valuation_kind];
  const units = {USD:'亿美元', CNY:'亿元人民币', HKD:'亿港元', EUR:'亿欧元'};
  const prefix = row.valuation_qualifier==='over' ? '超过 ' : row.valuation_kind==='market_cap' ? '约 ' : '';
  const amount = (Number(row.equity_value)/1e8).toLocaleString('zh-CN',{maximumFractionDigits:2});
  return [label, prefix+amount+' '+(units[row.currency] || '亿 '+row.currency)];
}

function institutionValuationLinks(row) {
  let sources;
  try { sources = JSON.parse(row.valuation_sources || '[]'); } catch { sources = []; }
  return (Array.isArray(sources) ? sources : []).flatMap(source => {
    const link = sourceLink(source?.url);
    return link ? [[link, source.label]] : [];
  });
}

function financeValuations(entries) {
  const rows = entries.map(({row})=>row).filter(row=>row.equity_value && row.valuation_kind);
  if (!rows.length) return '';
  const list=records=>'<ul>'+records.map(row=>{
    const [kind, amount] = institutionValuation(row);
    const links = [[sourceLink(row.source_url), '原文'], ...institutionValuationLinks(row)]
      .filter(([source])=>source).map(([source,label])=>'<a href="'+esc(source.url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+' ↗</a>');
    return '<li><strong>'+esc(row.entity)+'</strong><span>'+esc(kind)+'</span><b>'+esc(amount)+
      '</b><time>'+esc(row.period_end)+'</time><span>'+links.join(' · ')+'</span></li>';
  }).join('')+'</ul>';
  const rest=rows.slice(8);
  return '<section class="inst-valuations"><h3>市值与融资估值</h3>'+list(rows.slice(0,8))+
    (rest.length?'<details><summary>查看其余 '+rest.length+' 条</summary>'+list(rest)+'</details>':'')+
    '<p>市值为收盘快照，估算口径见各条来源。融资估值按对应轮次原币列示。</p></section>';
}

function financeTrends(entries) {
  const firms = new Map();
  for (const {row} of entries) {
    if (!row.revenue || !row.currency || !row.period_end || row.period_kind==='annual') continue;
    const key = row.entity+' · '+row.currency;
    if (!firms.has(key)) firms.set(key,[]);
    firms.get(key).push(row);
  }
  return '<div class="inst-finance">'+[...firms].map(([key,rows]) => {
    rows.sort((a,b)=>a.period_end.localeCompare(b.period_end));
    const max=Math.max(1,...rows.map(r=>Number(r.revenue)));
    return '<section><h4>'+esc(key)+'</h4>'+rows.map(r=>'<div class="inst-period"><span>'+esc(r.period_label)+
      '</span><i><b style="width:'+(Number(r.revenue)*100/max)+'%"></b></i><strong>'+esc(institutionRevenue(r))+
      '</strong></div>').join('')+'</section>';
  }).join('')+'</div><p class="inst-finance-note">'+(firms.size?'集团季度营收按企业和原币分别绘制。各组内以最高季度为满格。':'当前筛选范围暂无可核实的季度营收。')+'</p>';
}

function worldMap(entries, selection, unit = '条') {
  const totals = institutionTotals(entries,'countries');
  const isForeign = code => !INSTITUTION_ATLAS.domestic.includes(code);
  const paths = INSTITUTION_ATLAS.world.map(({code,name,path}) => {
    const n = isForeign(code) ? totals.get(code) || 0 : 0;
    const label = esc(COUNTRY_NAMES[code] || name);
    const selected = selection?.axis==='countries' && selection.value===code;
    const attrs = n ? ' role="button" tabindex="0" data-axis="countries" data-value="'+esc(code)+'" aria-label="'+label+' '+n+' '+unit+'" aria-pressed="'+selected+'"' : '';
    return '<path class="inst-area '+(n?'observed ':'')+(n>=5?'frequent ':'')+(selected?'selected':'')+'" d="'+path+'"'+attrs+'><title>'+label+' · '+n+' '+unit+'</title></path>';
  }).join('');
  const badges = [...totals].filter(([code])=>isForeign(code)).sort((a,b)=>b[1]-a[1]).map(([code,n]) =>
    '<button data-axis="countries" data-value="'+esc(code)+'">'+esc(COUNTRY_NAMES[code])+' '+n+'</button>').join('');
  const total = unit==='条' ? entries.length+' 条国外记录' : entries.length+' '+unit;
  return '<section class="inst-country"><header><h4>世界地图</h4><span>'+total+'</span></header>'+
    '<svg viewBox="0 0 720 345" role="group" aria-label="国外世界分布">'+paths+'</svg><div class="inst-map-notes">'+badges+'</div></section>';
}

function drawInstitutionOverview(container, entries, table, partition, selection, sectorFilter) {
  const policy = ['economic_policies','political_events'].includes(table);
  const domestic = partition === 'domestic';
  const title = table==='economic_policies'?'政策适用范围':table==='political_events'?'事件地域':
    table==='job_postings'?'岗位工作地':'企业主要办公地';
  const available = institutionTotals(entries, 'level');
  const levels = ['国家级','省 / 州级','市级',
    ...['中央发文','中央层级','仅国家归属','地域待核验'].filter(level=>available.has(level))];
  const usDetail = partition==='international' && entries.some(e=>e.facets.countries.includes('US'));
  const geo = '<section class="inst-geo"><h3>'+title+'</h3><div class="inst-maps">'+
    (domestic ? chinaMap(entries,table,selection) : partition==='international' ? worldMap(entries,selection) : '地域依据不足')+'</div>'+
    (usDetail ? '<details class="inst-us-detail"><summary>查看美国州与城市</summary>'+countryMap(entries,'US',table,selection)+'</details>':'')+
    (partition!=='unresolved' ? '<div class="inst-map-key"><span>亮色为 5 条及以上</span>'+
      (domestic||usDetail?'<span>城市圆点按条数</span>':'')+'</div>' : '')+'</section>';
  const places = institutionTotals(entries,'places');
  const located = [...places].sort((a,b)=>b[1]-a[1]).map(([code])=>code);
  const provinces = located.filter(code=>code.startsWith('CN-') && AREA_BY_KEY.has(code));
  const cities = located.filter(code=>code.startsWith('city:'));
  const chinaControls = domestic ? axisBars(entries,'places','省级行政区 · 条',provinces,selection,code=>AREA_BY_KEY.get(code).name)+
    axisBars(entries,'places','城市 · 条',cities,selection,code=>code.slice('city:'.length)) : '';
  const sectorBars = table==='economic_policies' ? axisBars(entries,'sector','农业、工业与服务业 · 条',
    [...INSTITUTION_ATLAS.policySectors,...['跨产业','归属待核验'].filter(name=>entries.some(e=>e.facets.sector.includes(name)))],
    {axis:'sector',value:sectorFilter}) : '';
  const axes = '<div class="inst-charts">'+sectorBars+
    axisBars(entries,'industry',table==='political_events'?'涉及领域 · 条':'细分产业 · 条',null,selection)+
    axisBars(entries,'level',policy?'地域层级 · 条':'定位精度 · 条',levels,selection)+
    (domestic ? axisBars(entries,'tier','中国城市分层 · 条',
      [...CITY_TIERS,...(entries.some(e=>e.facets.tier.includes('样本外城市'))?['样本外城市']:[])],selection)+chinaControls:'')+'</div>';
  container.innerHTML = (table==='financial_reports'?financeValuations(entries)+financeTrends(entries):'')+'<div class="inst-overview-grid'+
    (domestic?' inst-overview-wide-map':'')+'">'+geo+axes+
    '</div><details class="inst-method"><summary>地图与统计口径</summary><p>统计当前筛选下的收录条数。全国文件只计一次。'+
    '国内记录可通过地图或省级行政区与城市条形图筛选。中央发文与中央层级统计已核实的发布或事件层级，适用地或事发地仍需原文依据。企业按集团公开办公地归集，岗位按披露的工作地定位。营收覆盖集团业务，社区讨论的作者所在地另待核验。'+
    '多地点记录在各相关地点分别计数。含境外地点的跨境记录归入国外表。中国直辖市政府文件计省级。分类由版本化规则生成，依据见记录明细。</p><p>'+
    (table==='economic_policies'?'农业、工业与服务业按三次产业归类。工业含建筑业。跨产业和依据不足的政策单列。 ' : '')+
    '城市分层采用国家统计局 70 城住宅价格统计样本（4 / 31 / 35 城），其余已定位城市单列。'+
    '美国按州或市统计。条数反映样本覆盖，政策执行效果仍需回看证据。 '+
    '<a href="'+INSTITUTION_ATLAS.tierSource+'" target="_blank" rel="noopener">城市分层口径 ↗</a> · '+
    (domestic ? '<a href="'+esc(INSTITUTION_ATLAS.chinaMap.reference)+'" target="_blank" rel="noopener">中国地图校对参考 ↗</a> · '+
      '<a href="'+esc(INSTITUTION_ATLAS.chinaMap.source)+'" target="_blank" rel="noopener">行政区矢量数据 ↗</a> · ':
      '<a href="https://www.naturalearthdata.com/" target="_blank" rel="noopener">Natural Earth 底图</a> · ')+
    '<a href="https://www.geonames.org/" target="_blank" rel="noopener">GeoNames 城市坐标（CC BY）</a></p></details>';
}
