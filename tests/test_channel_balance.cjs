const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const code = fs.readFileSync(path.join(__dirname, '../scripts/dashboard/dashboard_app.js'), 'utf8');
const lib = {channelLabel: s => s, esc: s => s};
vm.createContext(lib);
vm.runInContext(code.slice(code.indexOf('function channelGroup('), code.indexOf('function renderSignals(')), lib);

test('loading comments preserves a search, its filters and the insertion point', () => {
  const old = [
    {id: 'qInput', value: '公众号 同日同题文章', selectionStart: 3, selectionEnd: 5},
    {id: 'timeSelect', value: 'all_time'},
    {id: 'chSelect', value: '微信公众号'},
    {id: 'audSelect', value: 'unavailable'}
  ];
  const fields = {
    'tab-signals': {querySelectorAll: () => old},
    qInput: {focus() { this.focused = true; }, setSelectionRange(a, b) { this.range = [a, b]; }},
    timeSelect: {value: '7d', options: [{value: '7d'}, {value: 'all_time'}]},
    chSelect: {value: '', options: [{value: ''}, {value: '微信公众号'}]},
    audSelect: {value: '', options: [{value: ''}]}
  };
  let renders = 0;
  const scope = {
    DATA: {signals: []}, collectionPanel: () => '', filterRows: () => { renders++; },
    document: {querySelector: () => null, getElementById: id => fields[id], activeElement: old[0]}
  };
  vm.runInNewContext(code.slice(code.indexOf('function renderSignals('),
    code.indexOf('function selectRecordView(')), scope);
  scope.renderSignals();
  assert.equal(fields.qInput.value, old[0].value);
  assert.equal(fields.qInput.focused, true);
  assert.deepEqual(fields.qInput.range, [3, 5]);
  assert.equal(fields.timeSelect.value, 'all_time');
  assert.equal(fields.chSelect.value, '微信公众号');
  assert.equal(fields.audSelect.value, '');
  assert.equal(renders, 1);
});

test('search combines channel, account, title and description on a single record', () => {
  const scope = {commentLabelLines: () => [], marketLabelLines: () => [], MARKET_SEGMENTS: {},
    displayedId: s => s.id, channelLabel: s => s};
  vm.runInNewContext(code.slice(code.indexOf('function signalMatches('), code.indexOf('function capGeekRows(')), scope);
  const row = {channel: '微信公众号', author_or_app: '小众软件', title: '看图工具', content: '支持 ＭａｃＯＳ'};
  assert.equal(scope.signalMatches(row, ['公众号', '小众软件', '看图', 'macos']), true);
  assert.equal(scope.signalMatches(row, ['公众号', '小众软件', '同步']), false);
  const archive = {...row, source_url: 'https://mp.weixin.qq.com/s/abcdefghijk',
    source_tier: '公众号历史索引', metric_secondary: '历史回补 · 标题索引'};
  assert.equal(scope.signalMatches(archive, ['公众号原文', '历史回补', '标题索引']), true);
  assert.equal(scope.signalMatches({...archive, verified_wechat: false}, ['公众号待核实']), true);
  assert.equal(scope.signalMatches({...archive, reprint_url: 'https://www.xinfinite.net/t/topic/123'},
    ['公众号原文', '冷月清谈', '转载']), true);
  assert.equal(scope.signalMatches(archive, ['冷月清谈', '转载']), false);
  assert.equal(scope.signalMatches({...archive, verified_wechat: true}, ['有效公众号']), true);
  assert.equal(scope.signalMatches({...archive, verified_wechat: false}, ['有效公众号']), false);
  assert.equal(scope.signalMatches(archive, ['mp.weixin.qq.com', '小众软件']), true);
  assert.equal(scope.signalMatches({...row, source_url: 'https://weixin.sogou.com/link?url=abc'}, ['公众号原文']), false);
});

test('balanced view interleaves platforms without losing or reordering each source', () => {
  const channels = ['AppStore应用', 'App Store', 'AppStore', 'V2EX实时', 'V2EX', 'GitHub Issues', 'GitHub项目', 'Steam'];
  const rows = channels.map((channel, id) => ({signal: {channel, id}}));
  const order = Array.from(lib.rotatePlatforms(rows), row => row.signal.id);
  assert.deepEqual(order, [0, 3, 5, 7, 1, 4, 6, 2]);
  assert.equal(new Set(order).size, rows.length);
  assert.equal(lib.rotatePlatforms([]).length, 0);
});

test('articles and forum discussions from Appinn share one rotation slot', () => {
  const channels = ['小众软件', '小众软件论坛', '少数派', '开源中国'];
  const rows = channels.map((channel, id) => ({signal: {channel, id}}));
  assert.deepEqual(Array.from(lib.rotatePlatforms(rows), row => row.signal.id), [0, 2, 3, 1]);
});

test('panel reports missing channels, not invented hits', () => {
  lib.DATA = {collection: {checked: '2026-12-26T16:01:00Z', day:'2026-12-27', new_signals:4, new_comments:0,
    signals:{GitHub:4}, remaining:{signals:{GitHub:4, V2EX:8}}, comments:{}}};
  const panel = lib.collectionPanel();
  assert.match(panel, /V2EX <b>0<\/b> · 0.0% · 还差 8/);
  assert.match(panel, /采集延迟/);
  assert.doesNotMatch(panel, /NaN/);
});
