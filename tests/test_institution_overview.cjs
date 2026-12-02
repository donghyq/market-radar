const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const read = file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
const atlas = JSON.parse(read('scripts/dashboard/institution_atlas.json'));
atlas.offices = JSON.parse(read('data/enterprise_locations.json'));
atlas.countries = {CN:'中国',US:'美国',DE:'德国'};
atlas.world = JSON.parse(read('scripts/dashboard/world_atlas.json'));
atlas.chinaMap = JSON.parse(read('scripts/dashboard/china_vector_map.json'));
atlas.domestic = ['CN','HK','MO','TW'];
const context = vm.createContext({
  __RADAR_INSTITUTION_ATLAS__: atlas,
  esc: String
});
vm.runInContext(read('scripts/dashboard/market_heat.js'), context);
vm.runInContext(read('scripts/dashboard/institution_overview.js'), context);

test('national policies and uncertain territories stay separate from cities and tiers', () => {
  const facets = geo => context.institutionFacets({geo, region:'中国',classification:{countries:['CN'],industry:'产业待核验'}}, 'economic_policies');
  assert.deepEqual(Array.from(facets('CN').places), ['CN']);
  assert.equal(facets('CN').tier.length, 0);
  assert.deepEqual(Array.from(facets('').level), ['仅国家归属']);
  assert.deepEqual(Array.from(facets('CN-BJ').level), ['省 / 州级']);
  const multi = facets('city:杭州|city:杭州|city:无锡');
  assert.equal(multi.places.length, 2);
  assert.deepEqual(Array.from(multi.tier), ['二线城市','三线城市']);
  assert.equal(context.institutionTotals([{facets:multi}], 'level').get('市级'), 1);
});

test('sourced cities without atlas coordinates retain their city facet', () => {
  const facets = context.institutionFacets({
    classification:{countries:['CN'],places:['city:江门'],industry:'跨产业'}
  },'economic_policies');
  assert.deepEqual(Array.from(facets.level), ['市级']);
  assert.deepEqual(Array.from(facets.tier), ['样本外城市']);
});

test('policy columns honor leap years and keep year-only records out of monthly and recent counts', () => {
  const months = context.policyTimelinePeriods(1, '1980-04-11');
  assert.equal(months[0].start, '1978-01-01');
  assert.equal(months.find(p => p.label === '1980-02').end, '1980-02-29');
  assert.equal(months.at(-1).end, '1980-04-11');
  const quarters = context.policyTimelinePeriods(3, '1980-04-11');
  assert.equal(quarters.at(-2).end, '1980-03-31');
  assert.equal(quarters.at(-1).label, '1980 Q2');
  const period = {value:'零售', start:'1980-01-01', end:'1980-03-31'};
  const row = {date:'1980', classification:{orientation:['零售']}};
  assert.equal(context.policyPeriodMatch(row, period, 'orientation', r => r.date), undefined);
  assert.equal(context.policyPeriodMatch(row, {...period,includeYearOnly:true}, 'orientation', r => r.date), true);
  assert.equal(context.policyPeriodMatch({...row,date:'1980-02-29'}, period, 'orientation', r => r.date), true);
});

test('policy plan periods use official boundaries and clip available dates at both ends', () => {
  const periods = context.policyTimelinePeriods(60, '2026-12-01');
  assert.equal(periods[0].years, '1976–1980');
  assert.equal(periods[0].start, '1978-01-01');
  assert.equal(periods[0].end, '1980-12-31');
  assert.equal(periods[1].label, '“六五”');
  assert.equal(periods.at(-2).end, '2025-12-31');
  assert.equal(periods.at(-1).years, '2026–2030');
  assert.equal(periods.at(-1).end, '2026-12-01');
  assert.equal(Math.floor(context.policyTimelineOffset('1980-12-31',60) / 60), 0);
  assert.equal(Math.floor(context.policyTimelineOffset('1981-01-01',60) / 60), 1);
});

test('political events use Monday weeks and can revisit a past date window by day', () => {
  const recent = context.eventTimelinePeriods('week', '2026-12-01');
  assert.equal(recent.length, 26);
  assert.equal(recent.at(-1).start, '2026-11-30');
  assert.equal(recent.at(-1).end, '2026-12-01');
  assert.equal(recent.at(-2).end, '2026-11-29');
  const days = context.eventTimelinePeriods('day', '2026-12-01', {from:'2025-10-31',to:'2025-11-02'});
  assert.deepEqual(Array.from(days,p=>p.start), ['2025-10-31','2025-11-01','2025-11-02']);
});

test('theme summary counts each eligible record once per group', () => {
  const groups = new Map([
    ['人工智能与算力','高新技术与研发'],
    ['集成电路与半导体','高新技术与研发'],
    ['零售与电子商务','消费、流通与市场'],
    ['货币政策与利率','宏观经济与金融'],
  ]);
  const focus = new Set(['人工智能与算力','集成电路与半导体','零售与电子商务']);
  const period = context.policyTimelinePeriods(12, '2026-12-01').at(-1);
  for (const topics of [
    ['人工智能与算力','集成电路与半导体','零售与电子商务'],
    ['集成电路与半导体','货币政策与利率'],
    ['货币政策与利率'],
  ]) context.countPolicyRecord(period, topics, focus, groups, '主题待核验');
  assert.equal(period.available, 3);
  assert.equal(period.total, 2);
  assert.equal(period.groupCounts.get('高新技术与研发'), 2);
  assert.equal(period.groupCounts.get('消费、流通与市场'), 1);
  assert.equal(period.groupCounts.has('宏观经济与金融'), false);
  assert.equal(period.counts.get('集成电路与半导体'), 2);
});

test('policy time curves preserve observed shares and split at periods with no records', () => {
  const periods = context.policyTimelinePeriods(60, '1988-12-01');
  const name = '宏观经济与金融';
  const [first, missing, latest] = periods;
  first.total = 12;
  first.groupCounts.set(name, 5);
  latest.total = 4;
  const cell = context.policyThemeCell(first, [name], true);
  assert.match(cell, /1978-01-01 至 1980-12-31/);
  assert.match(cell, /5 \/ 12 条（41\.7%）/);
  assert.match(context.policyThemeCell(missing, [name]), /inst-theme-gap/);
  assert.match(context.policyThemeCell(missing, [name]), /当期暂无收录/);
  assert.match(context.policyThemeCell(latest, [name]), /0 \/ 4 条（0%）/);
  const runs = context.policyThemeRuns([first,missing,latest],name,[20,60,100]);
  assert.equal(runs.length, 2);
  assert.equal(runs[0][0][1], 100 - 100 * 5 / 12);
  assert.equal(runs[1][0][1], 100);
  const points = [[0,64],[30,10],[60,70]];
  assert.equal(context.policyThemeCurvePath(points,context.policyThemeCurveSegments(points)), 'M0 64C10 46 20 10 30 10C40 10 50 50 60 70');
  assert.equal(context.policyShareLabel(0), '0%');
  assert.equal(context.policyShareLabel(0.01), '<0.1%');
});

test('theme hover picks the nearest enabled curve between markers and respects gaps', () => {
  const positions = [0,96,192,288];
  const series = [[[0,20],[96,90],[192,90]],[[0,48],[96,48]],[[288,15]]].map(points => {
    const segments = context.policyThemeCurveSegments(points);
    return new Map(points.map(([x,y],index)=>[x,{y,curve:segments[index]}]));
  });
  const at = (x,y,enabled = () => true) => context.policyThemeAt(series,positions,enabled,x,y,2,null);
  assert.equal(at(48,127.5), 0);
  assert.equal(at(48,97), 1);
  assert.equal(at(48,97,index=>index===0), null);
  assert.equal(at(240,105), null);
  assert.equal(at(287,35), 2);
});

test('jobs locate the job rather than its employer, US cities have no Chinese market tier', () => {
  const job = {entity:'Apple',region:'美国',location:'New York, NY',classification:{countries:['US'],industry:'消费电子与软件'}};
  const jobFacets = context.institutionFacets(job, 'job_postings');
  assert.deepEqual(Array.from(jobFacets.places), ['city:纽约']);
  assert.equal(jobFacets.tier.length, 0);
  assert.deepEqual(Array.from(context.institutionFacets(job, 'financial_reports').places), ['city:库比蒂诺']);
  assert.deepEqual(Array.from(context.institutionFacets({...job,location:'Remote'},'job_postings').places), []);
});

test('world view can select non-US countries and quarterly revenue series retain original units', () => {
  const map=context.worldMap([{facets:{countries:['DE']}}],null);
  assert.match(map,/data-value="DE"/);
  assert.doesNotMatch(map,/data-value="CN"/);
  assert.ok(atlas.world.length>180);
  const row = {entity:'A',currency:'CNY',revenue:'1250000000',period_end:'2025-12-31',period_label:'Q4'};
  const chart = context.financeTrends([{row}, {row:{...row,currency:'USD'}}]);
  assert.match(chart, /A · CNY/);
  assert.match(chart, /A · USD/);
  assert.match(chart, /12.5 亿元人民币/);
  assert.match(chart, /12.5 亿美元/);
});

test('the interactive China map includes all provincial regions and South China Sea vectors', () => {
  assert.equal(atlas.chinaMap.regions.length, 34);
  assert.equal(atlas.chinaMap.sea.dashes.split('M').length - 1, 10);
  assert.ok(atlas.chinaMap.sea.islands.split('M').length > 100);
  assert.ok(atlas.chinaMap.height < 650);
  const map = context.chinaMap([{facets:{countries:['CN'],places:['CN-HI','city:海口']}}], 'economic_policies',
    {axis:'places',value:'CN-HI'});
  assert.match(map, /data-value="CN-HI"[^>]+aria-pressed="true"/);
  assert.match(map, /data-axis="countries" data-value="TW"/);
  assert.match(map, /data-value="city:海口"/);
  assert.match(map, /class="inst-sea-inset".*南海诸岛附图/);
  assert.doesNotMatch(map, /<img|data:image/);
});
