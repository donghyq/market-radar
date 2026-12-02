const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const context = vm.createContext({channelLabel: channel => channel});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../scripts/dashboard/market_heat.js'), 'utf8'), context);

test('heat links stable channels through collection drops without creating a false decline', () => {
  const events = [], records = new Map();
  function add(day, channel, size, hits) {
    for (let index = 0; index < size; index++) {
      const id = String(events.length);
      events.push({id, day, category: index < hits ? 'target' : 'other', metrics: ['discussion']});
      records.set(id, {channel, record_type: 'comment'});
    }
  }

  add('2026-11-21', 'App Store', 120, 120);
  add('2026-11-21', 'Steam', 24, 12);
  add('2026-11-22', 'App Store', 12, 0);
  add('2026-11-22', 'Steam', 24, 12);
  add('2026-11-23', 'Steam', 24, 6);
  add('2026-11-24', 'Steam', 3, 1);
  add('2026-11-25', 'Steam', 24, 12);
  add('2026-11-26', 'Steam', 24, 0);

  const start = '2026-11-21', end = '2026-11-26';
  const sample = context.heatSamples(start, end, 'day', events, records);
  const comparison = {categories: ['target'], metric: 'discussion'};
  const raw = context.heatPeriods(start, end, 'day', events, [], comparison);
  const periods = context.heatTrendPeriods(raw, sample, comparison.metric);
  const [first, dropped, declined, missing, recovered, partial] = Array.from(periods, period => period.series.target);

  assert.equal(first.count, dropped.count);
  assert.equal(dropped.carried, false);
  assert.equal(dropped.refs.length, 12);
  assert.ok(declined.count < dropped.count);
  assert.equal(missing.carried, true);
  assert.equal(missing.count, declined.count);
  assert.equal(missing.hasEvidence, true);
  assert.equal(missing.refs.length, 0);
  assert.ok(Math.abs(recovered.count - first.count) < 1e-9);
  assert.equal(partial.carried, true);
  assert.equal(partial.count, recovered.count);
  assert.equal(partial.hasEvidence, false);
  assert.deepEqual(Array.from(raw, period => period.series.target.count), [132, 12, 6, 1, 12, null]);
});

test('curve hit testing finds a line between markers and ignores chart background', () => {
  const axes = {x: index => index * 100, y: count => count};
  const periods = [5, 95].map(count => ({series: {rising: {count}, flat: {count: 65}}}));
  const styles = {rising: {}, flat: {}};

  assert.equal(context.heatCurveAt(periods, axes, styles, 50, 50), 'rising');
  assert.equal(context.heatCurveAt(periods, axes, styles, 50, 65), 'flat');
  assert.equal(context.heatCurveAt(periods, axes, {flat: {}}, 50, 50), '');
  assert.equal(context.heatCurveAt(periods, axes, styles, 50, 10), '');
});

test('raw chart counts include all recorded hits irrespective of index coverage or smoothing', () => {
  const periods = [{series: {discussion: {refs: [{id: 'C1'}, {id: 'S1'}], count: 2}}},
    {series: {discussion: {refs: [], count: null}}}];
  const raw = context.recordedHeatPeriods(periods);
  assert.deepEqual(Array.from(raw, p => p.series.discussion.count), [2, 0]);
  assert.deepEqual(Array.from(raw, p => p.series.discussion.hasEvidence), [true, false]);
  assert.equal(periods[1].series.discussion.count, null);
});

test('only isolated peaks concentrated in one source and thread are dampened', () => {
  const trend = [10, 50, 15].map(count => ({series: {
    concentrated: {count, hasEvidence: true},
    independent: {count, hasEvidence: true},
  }}));
  const records = new Map([
    ['S1', {channel: 'A', source_url: 'https://example.test/topic/1'}],
    ['C1', {channel: 'A', parent_url: 'https://example.test/topic/1?p=2#reply'}],
    ['S2', {channel: 'B', source_url: 'https://example.test/topic/2'}],
  ]);
  const raw = trend.map(() => ({series: {
    concentrated: {refs: [{id: 'S1'}, {id: 'C1'}]},
    independent: {refs: [{id: 'S1'}, {id: 'S2'}]},
  }}));

  const adjusted = context.heatDampenSpikes(trend, raw, records);
  assert.equal(adjusted[1].series.concentrated.count, 15);
  assert.equal(adjusted[1].series.concentrated.peak, 50);
  assert.equal(adjusted[1].series.concentrated.hasEvidence, true);
  assert.equal(adjusted[1].series.independent.count, 50);
  assert.equal(trend[1].series.concentrated.count, 50);
});
