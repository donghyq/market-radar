const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const dashboardDir = path.join(__dirname, '../scripts/dashboard');

function stubElement() {
  return {
    hidden: false,
    innerHTML: '',
    textContent: '',
    dataset: {},
    style: {},
    children: [],
    classList: {add() {}, remove() {}, toggle() {}, contains: () => false},
    setAttribute() {},
    removeAttribute() {},
    getAttribute: () => null,
    addEventListener() {},
    appendChild() {},
    querySelector: () => null,
    querySelectorAll: () => [],
    scrollIntoView() {},
    focus() {},
  };
}

function loadDashboard(data) {
  const store = new Map();
  const context = vm.createContext({
    console,
    window: {},
    location: {hash: '', href: 'http://localhost/'},
    localStorage: {
      getItem: key => (store.has(key) ? store.get(key) : null),
      setItem: (key, value) => store.set(key, String(value)),
    },
    document: {
      getElementById: () => stubElement(),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {},
      body: {appendChild() {}},
      createElement: () => stubElement(),
    },
    fetch: () => Promise.reject(new Error('no network in test')),
    URLSearchParams,
    Intl,
    setTimeout,
    DATA: data,
  });
  vm.runInContext(fs.readFileSync(path.join(dashboardDir, 'dashboard_app.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(dashboardDir, 'research_workstation.js'), 'utf8'), context);
  return context;
}

const direction = {
  project_code: 'STRAT-02',
  slug: 'desktop-companion',
  title: '桌面陪伴产品 · 独自工作时的低打扰桌面陪伴',
  conclusion: '不做又一个需要喂养和做任务的电子宠物。',
  updated_at: '2026-12-10 15:00',
  kpis: {
    benchmark_count: 1,
    paid_price_range: '¥22 ~ ¥40',
    paid_count: 1,
    free_count: 0,
    sampled_reviews: 1219,
    local_signal_count: 2,
    github_ref_count: 1,
  },
  benchmarks: [{
    appid: 3167550,
    name: '动物栏：桌面牧场',
    note: '国产底部透明陪伴',
    url: 'https://store.steampowered.com/app/3167550/',
    price_text: '¥ 22.00',
    price_cny: 22,
    is_free: false,
    dlc_count: 4,
    release_date: '2025 年 2 月 17 日',
    total_reviews: 1219,
    positive_rate: 93.9,
    review_scope: 'steam_purchase',
    business_model: '买断 + 抽卡 + DLC',
    takeaway: '国产低价买断能跑量。',
    stale: false,
    quotes: {negative: [], positive: []},
  }],
  github_refs: [{
    full_name: 'ayangweb/BongoCat',
    url: 'https://github.com/ayangweb/BongoCat',
    stars: 25149,
    forks: 1269,
    fork_rate: 5.0,
    language: 'Rust',
    description: '跨平台桌宠',
    purpose: '跨平台桌宠',
    takeaway: 'Rust 加 Tauri 实现。',
    intent: '轻量桌宠实现与模型生态',
  }],
  local_signals: {
    total: 2,
    channels: [{key: 'bilibili', label: 'B 站', count: 1}, {key: 'xianyu', label: '闲鱼', count: 1}],
    samples: [{id: 154, channel: 'B 站', title: '开源桌宠实测', metric: '36 万播放', price: '', url: 'https://example.com/1'}],
  },
  death_redlines: [{
    id: 'resource',
    title: '常驻资源占用必须压到几乎看不见',
    detail: '空闲 CPU 低于 1%。',
    evidence: {text: '我一打开怎么风扇就库库响', app: "Rusty's Retirement", hours: 51.5, votes: 6, source: 'offline_reference'},
  }],
  willingness_to_pay: [{
    id: 'buyout_low_price',
    title: '低单价买断是默认成交方式',
    detail: '付费标杆集中在低价买断。',
    price_anchor: '国区买断价区间 ¥22 ~ ¥40',
    evidence: null,
  }],
  product_decisions: {
    target_user: '独自长时间用电脑工作的人',
    pricing_anchor: '对标国区付费标杆',
    core_wedge: ['陪用户等 Agent', '自动工作手帐卡片', '开放自推 PNG 序列帧导入'],
    do_list: ['首版只做三件事'],
    dont_list: ['不做饿死养成', '不做重型 Electron', '不做先免后付', '不做纯闲聊套壳'],
    perf_redlines: ['空闲 CPU 低于 1%', '常驻内存低于 50 MB'],
    validation_ledger: [{stage: '素材', target: '2 条 20 秒短片', metric: '三渠道发布', status: '待回填', current: ''}],
  },
  sources: {steam: 'Steam 接口', github: 'GitHub Search API', signals: 'signals_master.jsonl'},
};

test('立项深挖面板渲染四个模块并展示真实证据', () => {
  const context = loadDashboard({project_deep_dives: {version: 1, generated_at: '2026-12-10 15:00', directions: [direction]}});
  const host = {innerHTML: '', hidden: false};
  context.document.getElementById = id => (id === 'tab-deep-dive' ? host : stubElement());
  context.renderDeepDive();

  const html = host.innerHTML;
  assert.equal((html.match(/desk-panel dd-module/g) || []).length, 4);
  for (const label of ['模块 01', '模块 02', '模块 03', '模块 04']) assert.ok(html.includes(label), label);
  assert.ok(html.includes('动物栏：桌面牧场'));
  assert.ok(html.includes('ayangweb/BongoCat'));
  assert.ok(html.includes('我一打开怎么风扇就库库响'));
  assert.ok(html.includes('国区买断价区间 ¥22 ~ ¥40'));
  assert.ok(html.includes('待回填'));
  assert.ok(html.includes('+ 新建立项深挖'));
  assert.ok(html.includes('刷新数据'));
  assert.ok(!html.includes('undefined'));
  assert.ok(!html.includes('[object Object]'));
});

test('没有深挖档案时给出网页新建按钮而不是空白页', () => {
  const context = loadDashboard({});
  const host = {innerHTML: '', hidden: false};
  context.document.getElementById = id => (id === 'tab-deep-dive' ? host : stubElement());
  context.renderDeepDive();
  assert.ok(host.innerHTML.includes('+ 新建立项深挖'));
  assert.ok(host.innerHTML.includes('openDeepDiveModal'));
});

test('机会工作台区分已有深挖与未深挖项目的入口按钮', () => {
  const context = loadDashboard({project_deep_dives: {directions: [direction]}});
  assert.equal(context.hasDeepDive('STRAT-02'), true);
  assert.equal(context.hasDeepDive('PROJ-01'), false);
  const optionsHtml = context.projectOptionsHtml('STRAT-02');
  assert.ok(optionsHtml.includes('新建独立立项方向'));
});
