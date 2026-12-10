const { test } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const API_URL = pathToFileURL(path.join(__dirname, "..", "functions", "api", "deep-dive.js")).href;

let api = null;
async function loadApi() {
  if (!api) api = await import(API_URL);
  return api;
}

function makeContext(url, { method = "GET", body, env = {} } = {}) {
  const init = { method, headers: { "Content-Type": "application/json" } };
  if (body !== undefined) init.body = typeof body === "string" ? body : JSON.stringify(body);
  return { request: new Request(url, init), env };
}

test("parseSteamAppIds 支持纯数字和完整 Steam 链接并去重", async () => {
  const { parseSteamAppIds } = await loadApi();
  const ids = parseSteamAppIds(
    "https://store.steampowered.com/app/2113850/Spirit_City/, 3167550\nhttps://store.steampowered.com/app/2113850/ invalid 99"
  );
  assert.deepEqual(ids, [2113850, 3167550]);
});

test("POST 未配置 GITHUB_DISPATCH_TOKEN 时返回 503", async () => {
  const { onRequestPost } = await loadApi();
  const res = await onRequestPost(
    makeContext("https://radar.example.com/api/deep-dive", {
      method: "POST",
      body: { action: "create", title: "测试方向", keywords: "桌宠" },
      env: {},
    })
  );
  assert.equal(res.status, 503);
  const data = await res.json();
  assert.equal(data.ok, false);
  assert.match(data.error, /GITHUB_DISPATCH_TOKEN/);
});

test("POST 缺少必填字段返回 400", async () => {
  const { onRequestPost } = await loadApi();
  const res = await onRequestPost(
    makeContext("https://radar.example.com/api/deep-dive", {
      method: "POST",
      body: { action: "create", title: "测试方向", keywords: "" },
      env: { GITHUB_DISPATCH_TOKEN: "ghp_test" },
    })
  );
  assert.equal(res.status, 400);
  const data = await res.json();
  assert.equal(data.ok, false);
  assert.match(data.error, /关键词/);
});

test("POST create 规范化入参并派发 GitHub Actions workflow_dispatch", async () => {
  const { onRequestPost } = await loadApi();
  const calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response(null, { status: 204 });
  };
  try {
    const res = await onRequestPost(
      makeContext("https://radar.example.com/api/deep-dive", {
        method: "POST",
        body: {
          action: "create",
          project_code: "STRAT-03",
          title: "AI 论文速读助手",
          conclusion: "帮研究生 3 分钟拆解论文实验细节",
          keywords: "论文阅读，PDF 翻译、文献管理",
          steam_apps: "https://store.steampowered.com/app/2113850/",
        },
        env: { GITHUB_DISPATCH_TOKEN: "ghp_secret_token" },
      })
    );
    assert.equal(res.status, 202);
    const data = await res.json();
    assert.equal(data.ok, true);
    assert.equal(data.action, "create");
    assert.ok(data.request_id.startsWith("dd-"));
    assert.equal(calls.length, 1);
    assert.match(calls[0].url, /\/repos\/donghyq\/market-radar\/actions\/workflows\/deep_dive\.yml\/dispatches$/);
    const dispatched = JSON.parse(calls[0].init.body);
    assert.equal(dispatched.ref, "main");
    assert.equal(dispatched.inputs.action, "create");
    const payload = JSON.parse(dispatched.inputs.payload);
    assert.equal(payload.project_code, "STRAT-03");
    assert.deepEqual(payload.keywords, ["论文阅读", "PDF 翻译", "文献管理"]);
    assert.deepEqual(payload.steam_apps, [2113850]);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("POST refresh 派发刷新任务成功", async () => {
  const { onRequestPost } = await loadApi();
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(null, { status: 204 });
  try {
    const res = await onRequestPost(
      makeContext("https://radar.example.com/api/deep-dive", {
        method: "POST",
        body: { action: "refresh", project_code: "STRAT-02" },
        env: { GITHUB_DISPATCH_TOKEN: "ghp_secret_token" },
      })
    );
    assert.equal(res.status, 202);
    const data = await res.json();
    assert.equal(data.ok, true);
    assert.equal(data.action, "refresh");
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("GET 返回未配置状态或最新云端运行与 PR 状态", async () => {
  const { onRequestGet } = await loadApi();
  const unconfigured = await onRequestGet(makeContext("https://radar.example.com/api/deep-dive", { env: {} }));
  assert.equal(unconfigured.status, 200);
  assert.equal((await unconfigured.json()).configured, false);

  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).includes("/actions/workflows/")) {
      return new Response(
        JSON.stringify({
          workflow_runs: [
            {
              id: 9988,
              status: "in_progress",
              conclusion: "",
              created_at: "2026-12-10T14:20:00Z",
              updated_at: "2026-12-10T14:21:00Z",
              html_url: "https://github.com/donghyq/market-radar/actions/runs/9988",
              display_title: "Project Deep Dive Trigger",
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    return new Response(
      JSON.stringify([{ number: 25, html_url: "https://github.com/donghyq/market-radar/pull/25", title: "deep-dive update" }]),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };
  try {
    const res = await onRequestGet(
      makeContext("https://radar.example.com/api/deep-dive", {
        env: { GITHUB_DISPATCH_TOKEN: "ghp_secret_token" },
      })
    );
    assert.equal(res.status, 200);
    const data = await res.json();
    assert.equal(data.ok, true);
    assert.equal(data.configured, true);
    assert.equal(data.latest_run.id, 9988);
    assert.equal(data.latest_run.status, "in_progress");
    assert.equal(data.open_pr.number, 25);
  } finally {
    globalThis.fetch = origFetch;
  }
});
