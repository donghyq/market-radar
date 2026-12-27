const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const code = fs.readFileSync(path.join(__dirname, '../scripts/dashboard/dashboard_app.js'), 'utf8');
const lib = {channelLabel: s => s, esc: s => s};
vm.createContext(lib);
vm.runInContext(code.slice(code.indexOf('function channelGroup('), code.indexOf('function renderSignals(')), lib);

test('balanced view interleaves platforms without losing or reordering each source', () => {
  const channels = ['AppStore应用', 'App Store', 'AppStore', 'V2EX实时', 'V2EX', 'GitHub Issues', 'GitHub项目', 'Steam'];
  const rows = channels.map((channel, id) => ({signal: {channel, id}}));
  const order = Array.from(lib.rotatePlatforms(rows), row => row.signal.id);
  assert.deepEqual(order, [0, 3, 5, 7, 1, 4, 6, 2]);
  assert.equal(new Set(order).size, rows.length);
  assert.equal(lib.rotatePlatforms([]).length, 0);
});

test('panel reports missing channels, not invented hits', () => {
  lib.DATA = {collection: {checked: '2026-12-26T16:01:00Z', day:'2026-12-27', new_signals:4, new_comments:0,
    signals:{GitHub:4}, remaining:{signals:{GitHub:4, V2EX:8}}, comments:{}}};
  const panel = lib.collectionPanel();
  assert.match(panel, /V2EX <b>0<\/b> · 0.0% · 还差 8/);
  assert.match(panel, /采集延迟/);
  assert.doesNotMatch(panel, /NaN/);
});
