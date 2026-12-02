const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const read = file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
const parse = file => JSON.parse(read(file));
const atlas = {
  ...parse('scripts/dashboard/institution_atlas.json'),
  offices: {},
  domestic: ['CN','HK','MO','TW'],
  countries: {CN:'中国',US:'美国'},
};
const context = vm.createContext({__RADAR_INSTITUTION_ATLAS__: atlas});
vm.runInContext(read('scripts/dashboard/institution_overview.js'),context);
vm.runInContext(read('scripts/dashboard/enterprise_directory.js'),context);
const rules = {
  ...parse('rules/enterprise/industries.json'),
  profiles: parse('data/enterprise_profiles.json').companies,
};

test('industry and company maps share the drill-down scope and deduplicate evidence', () => {
  const profiles=Object.fromEntries(['蔚来','小鹏汽车','Duolingo'].map(name=>[name,rules.profiles[name]]));
  const job = (entity,location,country,status='在招') => ({
    entity,location,status,source_url:'https://example.com/jobs',
    classification:{countries:[country],partition:country==='CN'?'domestic':'international'}
  });
  const directory=context.buildEnterpriseDirectory({job_postings:[
    job('NIO','上海','CN'),job('蔚来汽车','上海','CN'),job('蔚来汽车','北京','CN','已下架'),
    job('XPeng','深圳','CN'),job('多邻国','Beijing, China','CN')
  ]},{...rules,profiles});
  const scope={partition:'domestic',sector:'manufacturing',industry:'vehicles'};
  const firms=context.scopedEnterpriseFirms(directory,scope);
  assert.deepEqual(Array.from(firms,f=>f.name),['蔚来','小鹏汽车']);
  const industry=context.enterpriseGeography(firms,rules.job_areas);
  const industryCounts=context.institutionTotals(context.enterpriseMapEntries(industry,false),'places');
  assert.equal(industryCounts.get('CN-SH'),1);
  assert.equal(industryCounts.get('CN-GD'),1);
  assert.equal(industryCounts.has('city:北京'),false);
  const company=context.scopedEnterpriseFirms(directory,{...scope,company:directory.firmId('NIO')});
  const companyPlaces=context.enterpriseGeography(company,rules.job_areas);
  assert.deepEqual(Array.from(companyPlaces,p=>p.key).sort(),['city:上海','city:合肥']);
  assert.equal(companyPlaces.find(place=>place.key==='city:上海').sources.size,2);
  assert.equal(directory.firms.get(directory.firmId('多邻国')).partition,'international');
  const international=context.enterpriseGeography([directory.firms.get(directory.firmId('多邻国'))],rules.job_areas);
  assert.ok(international.some(place=>place.country==='CN'));
});

test('treemap areas follow comparable sample revenues while companies without estimates stay selectable', () => {
  const profiles={华为:rules.profiles.华为, 样本企业:{country:'CN',industry:'communications-equipment'}};
  const directory=context.buildEnterpriseDirectory({},{...rules,profiles});
  const scope={partition:'domestic',sector:'manufacturing',industry:'communications-equipment',year:2025};
  const cells=context.enterpriseChildren(directory,scope);
  assert.ok(cells.some(c=>c.name==='华为' && c.value>0));
  assert.ok(cells.some(c=>c.name==='样本企业' && c.value===0));
  assert.equal(context.enterpriseScale({count:1000,approx:true}),'中厂');
  assert.equal(context.enterpriseScale({count:1001}),'大厂');
  assert.equal(context.enterpriseScale({count:900,bound:'over'}),'规模待核验');
  const layout=context.enterpriseTreemap([{value:70},{value:27},{value:3}]);
  for (const cell of layout) assert.ok(Math.abs(cell.w*cell.h-cell.value*100)<1e-8);
});

test('sector overview keeps its official output denominator separate from sampled company revenues', () => {
  const directory=context.buildEnterpriseDirectory({},rules);
  const scope={partition:'domestic',sector:'',year:2025};
  const observed=context.enterpriseChildren(directory,scope);
  const cells=context.enterpriseOutputCells(directory,observed,rules.sector_output.domestic);
  assert.equal(cells.find(cell=>cell.id==='manufacturing').value,132587580000000);
  assert.equal(cells.reduce((sum,cell)=>sum+cell.value,0),338146210000000);
  assert.notEqual(cells[0].value,observed[0].value);
});

test('current recruitment uses dated postings and explicitly observed public jobs', () => {
  assert.equal(context.employmentDate({cohort:'2025年4月就业调研',observed_at:'2026-12-02'},2026),'');
  assert.equal(context.employmentDate({published_at:'2025-10-01',observed_at:'2026-12-02'},2026),'');
  assert.equal(context.employmentDate({published_at:'2026-04-02',observed_at:'2026-12-02'},2026),'2026-04-02');
  assert.equal(context.employmentDate({status:'公开职位快照',observed_at:'2026-12-02'},2026),'2026-12-02');
});

test('development themes count a company once per theme and retain unclassified evidence in the denominator', () => {
  const themes = [{label:'雷达与信号处理',pattern:/雷达|信号链/}, {label:'软件与云算力',pattern:/分布式/}];
  const entry=(id,title,category='研发方向')=>({firm:{id},row:{entity:id,title,classification:{category}}});
  const a=entry('甲','雷达与分布式系统');
  const b=entry('甲','信号链方案');
  const c=entry('雷达公司','雷达公司 2025 年研发投入','研发投入');
  const history=entry('旧公司','雷达项目','企业业务沿革');
  const job=entry('甲','分布式平台工程师','招聘岗位');
  const {series,matches}=context.enterpriseDirectionStats(themes,[a,b,c,history],[job],true);
  assert.deepEqual(Array.from(series[0].counts),[1,1]);
  assert.equal(series[0].total,2);
  assert.equal(series[0].matched,1);
  assert.deepEqual(Array.from(series[1].counts),[0,1]);
  assert.deepEqual(Array.from(matches.get(a)),[0,1]);
  assert.equal(matches.has(c),false);
  assert.equal(matches.has(history),false);
  const company=context.enterpriseDirectionStats(themes,[a,b],[],false);
  assert.deepEqual(Array.from(company.series[0].counts),[2,1]);
  assert.equal(company.series[1].total,0);
});

test('development filters use the actual job location and keep research in the matching company scope', () => {
  const a={id:'甲'}, b={id:'乙'};
  const themes=Object.entries(parse('rules/enterprise/development_topics.json'))
    .map(([label,pattern])=>({label,pattern:new RegExp(pattern,'iu')}));
  const theme=themes.findIndex(item=>item.label==='通信与网络');
  const research=[a,b].map(firm=>({firm,row:{title:'NTN 卫星网络',classification:{category:'研发方向'}}}));
  const job=(firm,title,city,status)=>({firm,row:{title,status,classification:{category:'招聘岗位',countries:['CN'],places:['city:'+city]}}});
  const jobs=[job(a,'NTN 工程师','北京','在招'),job(a,'卫星物联网研究','深圳','在招'),
    job(a,'算法研发','深圳','在招'),job(b,'卫星通信测试','深圳','已下架')];
  const locations=[a,b].map(firm=>({firm,country:'CN',places:new Set(['CN-GD','city:深圳'])}));
  const view=context.linkedEnterpriseView([a,b],locations,research,jobs,{themes,theme,status:'在招',
    place:{axis:'places',value:'CN-GD'},byCompany:true,jobAreas:rules.job_areas});
  assert.deepEqual(Array.from(view.firms,firm=>firm.id),['甲']);
  assert.deepEqual(Array.from(view.jobs,entry=>entry.row.title),['卫星物联网研究']);
  assert.deepEqual(Array.from(view.research,entry=>entry.firm.id),['甲']);
  assert.deepEqual(Array.from(view.statuses),['在招','已下架']);
});

test('treemap keeps very small entries selectable at readable widths', () => {
  const cells=[{id:'large',value:79},{id:'medium',value:20},{id:'small',value:1}];
  const {layout,small}=context.readableEnterpriseTiles(cells,620,500);
  assert.deepEqual(Array.from(small,cell=>cell.id),['small']);
  for (const cell of layout) {
    assert.ok(cell.w*6.2>=95 && cell.h*5>=54);
    assert.ok(Math.abs(cell.w*cell.h-cell.value*1e4/99)<1e-8);
  }
  const many=[{id:0,value:10000},...Array.from({length:16},(_,i)=>({id:i+1,value:1}))];
  const mobile=context.readableEnterpriseTiles(many,315,280);
  assert.equal(mobile.columns,2);
  assert.ok(mobile.extraHeight>0);
  assert.equal(new Set([...mobile.layout,...mobile.small].map(cell=>cell.id)).size,many.length);
});

test('revenue treemap keeps small companies readable and ranks their area by revenue', () => {
  const amounts=[8809,1339,243.265,192,173,126,60.09,43.88,37.471,10.052,8.911];
  const cells=amounts.map((value,id)=>({id,value}));
  for (const [width,height] of [[646,498],[234,268]]) {
    const {layout,small,extraHeight}=context.fixedEnterpriseTiles(cells,width,height,true);
    assert.deepEqual(Array.from(layout,tile=>tile.value),amounts);
    assert.equal(small.length,0);
    assert.equal(extraHeight,0);
    const area=tile=>tile.w*tile.h;
    for (const [i,tile] of layout.entries()) {
      assert.ok(tile.w*width/100>=(width<250?64:95)-1e-8);
      assert.ok(tile.h*height/100>=(width<250?29:40)-1e-8);
      if (i) assert.ok(area(tile)<area(layout[i-1]));
    }
    assert.ok(area(layout[0])/area(layout.at(-1))>5);
    assert.ok(layout.some(tile=>tile.x>0 && tile.y>0));
    assert.ok(Math.abs(layout.reduce((sum,tile)=>sum+area(tile),0)-10000)<1e-8);
  }
});
