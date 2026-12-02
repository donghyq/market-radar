const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const context=vm.createContext({postKey: url => {
  const link=new URL(url);
  return link.hostname==='apps.apple.com' ? 'appstore:'+link.pathname.split('/id').at(-1) : url;
}});
for (const script of ['enterprise_products.js','enterprise_finance.js']) {
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../scripts/dashboard',script),'utf8'),context);
}

test('quarterly revenues deduplicate revisions, preserve gaps and currency, and compare a fixed panel',()=>{
  const row=(end,revenue,fields={})=>({table:'financial_reports',row:{period_kind:'quarter',period_end:end,currency:'CNY',revenue,...fields}});
  const firms=[{id:'a',records:[row('2026-03-31',100,{published_at:'2026-04-20'}),
    row('2026-03-31',120,{published_at:'2026-04-22'}),row('2026-06-30',140),row('2026-09-30',160),
    row('2026-03-31',999,{period_kind:'annual'}),row('2026-06-30',999,{valuation_kind:'market_cap'}),
    row('2026-06-30',999,{currency:'USD'})]},
  {id:'b',records:[row('2026-03-31',80),row('2026-09-30',70),row('2026-12-31','')]}];
  const reports=context.quarterlyDisclosures(firms);
  const start=context.financialQuarter('2026-03-31');
  const variable=context.financialSeries(reports,'CNY',start,start+2,false);
  const fixed=context.financialSeries(reports,'CNY',start,start+2,true);
  assert.deepEqual(Array.from(variable,p=>p.value),[200,140,230]);
  assert.deepEqual(Array.from(variable,p=>p.items.length),[2,1,2]);
  assert.deepEqual(Array.from(fixed,p=>p.value),[120,140,160]);
  assert.equal(context.financialSeries(reports,'CNY',start,start+3,false).at(-1).value,null);
  assert.deepEqual(Array.from(context.financialSeries(reports,'USD',start,start+2,false),p=>p.value),[null,999,null]);
});

test('reviews match storefront ID and release matching requires a single product within the issuer',()=>{
  const products=[
    {id:'ios',company:'A',app_id:113},
    {id:'api',company:'A',release_title:'^AI.*API'},
    {id:'model',company:'A',release_title:'Model'},
  ];
  const app='https://apps.apple.com/cn/app/id113';
  const news='https://example.org/press';
  const releases=[{entity:'A',title:'Version 1',source_url:app}, {entity:'B',title:'Wrong issuer',source_url:app},
    {entity:'A',title:'AI API',source_url:news}, {entity:'A',title:'AI Model and API bundle',source_url:news}];
  const signals=[{channel:'AppStore应用(实时API)',source_url:app},
    {channel:'App Store',record_type:'comment',parent_url:app,source_url:news},
    {channel:'App Store',record_type:'comment',parent_url:app+'4',content:'A 带同名产品的评论'},
    {channel:'Other',record_type:'comment',parent_url:app}];
  const {entries,unlinked}=context.enterpriseProductEntries(products,releases,signals,name=>name);
  assert.deepEqual(Array.from(entries,entry=>entry.releases.length),[1,1,0]);
  assert.deepEqual(Array.from(unlinked,r=>r.title),[releases[1].title,releases[3].title]);
  assert.equal(entries[0].signals.length,1);
  assert.equal(entries[0].comments.length,1);
});
