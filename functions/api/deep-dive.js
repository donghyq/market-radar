/**
 * Cloudflare Pages 边缘接口：/api/deep-dive
 *
 * 鉴权由仓库根目录 functions/_middleware.js 统一拦截（未登录直接返回 401）。
 * 本文件只负责：
 * 1. POST /api/deep-dive：校验表单参数并调用 GitHub Actions workflow_dispatch 触发云端深挖；
 * 2. GET  /api/deep-dive：查询最近一次深挖工作流状态与自动 PR 状态，供前端轮询进度。
 *
 * 零外部依赖，仅使用标准 Web Fetch / Crypto API。
 */

const DEFAULT_REPO = "donghyq/market-radar";
const DEFAULT_WORKFLOW = "deep_dive.yml";
const DEFAULT_REF = "main";
const BOT_BRANCH = "bot/deep-dive-update";
const GITHUB_API = "https://api.github.com";

function jsonResponse(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

function resolveConfig(env = {}) {
  const token = String(env.GITHUB_DISPATCH_TOKEN || "").trim();
  const repo = String(env.GITHUB_REPO || DEFAULT_REPO).trim() || DEFAULT_REPO;
  const workflow = String(env.DEEP_DIVE_WORKFLOW || DEFAULT_WORKFLOW).trim() || DEFAULT_WORKFLOW;
  const ref = String(env.DEEP_DIVE_REF || DEFAULT_REF).trim() || DEFAULT_REF;
  const owner = repo.split("/")[0] || "donghyq";
  const workflowUrl = `https://github.com/${repo}/actions/workflows/${encodeURIComponent(workflow)}`;
  return { token, repo, owner, workflow, ref, workflowUrl };
}

function githubHeaders(token) {
  return {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "User-Agent": "market-radar-pages",
    "X-GitHub-Api-Version": "2022-11-28",
  };
}

/** 将逗号、顿号、换行分隔的关键词规范为去重数组。 */
export function parseKeywordList(raw, maxItems = 20) {
  const list = Array.isArray(raw)
    ? raw.map((item) => String(item || ""))
    : typeof raw === "string"
      ? raw.split(/[,，、;\n\r]+/)
      : [];
  const seen = new Set();
  const result = [];
  for (const piece of list) {
    const cleaned = piece.trim().slice(0, 60);
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(cleaned);
    if (result.length >= maxItems) break;
  }
  return result;
}

/** 支持纯数字 AppID 或完整 Steam 商店链接，提取去重后的整数列表。 */
export function parseSteamAppIds(raw, maxItems = 10) {
  const text = Array.isArray(raw) ? raw.map((item) => String(item || "")).join("\n") : String(raw || "");
  const seen = new Set();
  const ids = [];
  for (const token of text.split(/[\s,，、;]+/)) {
    const item = token.trim();
    if (!item) continue;
    let match = item.match(/store\.steampowered\.com\/app\/(\d+)/i);
    if (!match && /^\d{3,10}$/.test(item)) match = [item, item];
    if (!match) continue;
    const id = Number(match[1]);
    if (!Number.isInteger(id) || id <= 0 || seen.has(id)) continue;
    seen.add(id);
    ids.push(id);
    if (ids.length >= maxItems) break;
  }
  return ids;
}

export function normalizeCreatePayload(body = {}) {
  const title = String(body.title || "").trim();
  if (!title) return { error: "请填写方向名称。" };
  if (title.length > 120) return { error: "方向名称请控制在 120 字以内。" };

  const projectCode = String(body.project_code || "").trim();
  if (projectCode && !/^[A-Za-z0-9_-]{1,32}$/.test(projectCode)) {
    return { error: "项目编号仅支持字母、数字、短横线或下划线（最多 32 位）。" };
  }

  const keywords = parseKeywordList(body.keywords, 20);
  if (!keywords.length) return { error: "请至少填写 1 个关注关键词（可用逗号分隔）。" };

  const conclusion = String(body.conclusion || "").trim().slice(0, 400);
  const targetUser = String(body.target_user || "").trim().slice(0, 300);
  const steamApps = parseSteamAppIds(body.steam_apps, 10);

  return {
    data: {
      title,
      project_code: projectCode,
      conclusion,
      target_user: targetUser,
      keywords,
      steam_apps: steamApps,
    },
  };
}

function makeRequestId() {
  const bytes = new Uint8Array(4);
  if (globalThis.crypto && typeof globalThis.crypto.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `dd-${Date.now()}-${hex}`;
}

async function readErrorMessage(response) {
  try {
    const data = await response.json();
    if (data && typeof data.message === "string" && data.message.trim()) return data.message.trim();
  } catch {
    // ignore non-json upstream errors
  }
  return `GitHub 接口返回 HTTP ${response.status}`;
}

export async function onRequestPost(context) {
  const cfg = resolveConfig(context.env);
  if (!cfg.token) {
    return jsonResponse(
      {
        ok: false,
        error: "尚未在 Cloudflare Pages 环境变量中配置 GITHUB_DISPATCH_TOKEN，请联系管理员配置后再试。",
      },
      503
    );
  }

  let body;
  try {
    body = await context.request.json();
  } catch {
    return jsonResponse({ ok: false, error: "请求体不是合法的 JSON。" }, 400);
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return jsonResponse({ ok: false, error: "请求参数格式不正确。" }, 400);
  }

  const action = String(body.action || "create").trim().toLowerCase();
  if (action !== "create" && action !== "refresh") {
    return jsonResponse({ ok: false, error: "不支持的操作类型，仅支持 create 或 refresh。" }, 400);
  }

  let normalized = {};
  if (action === "create") {
    const check = normalizeCreatePayload(body);
    if (check.error) return jsonResponse({ ok: false, error: check.error }, 400);
    normalized = check.data;
  } else {
    const projectCode = String(body.project_code || "").trim();
    if (projectCode && !/^[A-Za-z0-9_-]{1,32}$/.test(projectCode)) {
      return jsonResponse({ ok: false, error: "项目编号格式不正确。" }, 400);
    }
    normalized = { project_code: projectCode };
  }

  const requestId = makeRequestId();
  const dispatchUrl = `${GITHUB_API}/repos/${cfg.repo}/actions/workflows/${encodeURIComponent(cfg.workflow)}/dispatches`;
  let upstream;
  try {
    upstream = await fetch(dispatchUrl, {
      method: "POST",
      headers: { ...githubHeaders(cfg.token), "Content-Type": "application/json" },
      body: JSON.stringify({
        ref: cfg.ref,
        inputs: {
          action,
          payload: JSON.stringify(normalized),
          request_id: requestId,
        },
      }),
    });
  } catch {
    return jsonResponse({ ok: false, error: "连接 GitHub Actions 接口失败，请稍后重试。" }, 502);
  }

  if (upstream.status !== 204 && upstream.status !== 200) {
    const detail = await readErrorMessage(upstream);
    const status = upstream.status === 401 || upstream.status === 403 || upstream.status === 404 ? upstream.status : 502;
    return jsonResponse(
      { ok: false, error: `派发云端任务失败：${detail}` },
      status
    );
  }

  return jsonResponse(
    {
      ok: true,
      request_id: requestId,
      action,
      workflow_url: cfg.workflowUrl,
      message:
        action === "create"
          ? "已派发云端深挖任务，预计 2~3 分钟后自动合入并更新到看板。"
          : "已触发最新数据刷新，预计 2~3 分钟后自动更新到看板。",
    },
    202
  );
}

export async function onRequestGet(context) {
  const cfg = resolveConfig(context.env);
  if (!cfg.token) {
    return jsonResponse({
      ok: true,
      configured: false,
      workflow_url: cfg.workflowUrl,
      latest_run: null,
      open_pr: null,
    });
  }

  const runsUrl = `${GITHUB_API}/repos/${cfg.repo}/actions/workflows/${encodeURIComponent(cfg.workflow)}/runs?per_page=3`;
  const prUrl = `${GITHUB_API}/repos/${cfg.repo}/pulls?head=${encodeURIComponent(`${cfg.owner}:${BOT_BRANCH}`)}&state=open&per_page=1`;
  const headers = githubHeaders(cfg.token);

  let latestRun = null;
  let openPr = null;
  try {
    const [runsRes, prRes] = await Promise.all([fetch(runsUrl, { headers }), fetch(prUrl, { headers })]);
    if (runsRes.ok) {
      const runsData = await runsRes.json();
      const first = Array.isArray(runsData.workflow_runs) ? runsData.workflow_runs[0] : null;
      if (first) {
        latestRun = {
          id: first.id,
          status: first.status || "",
          conclusion: first.conclusion || "",
          created_at: first.created_at || "",
          updated_at: first.updated_at || "",
          html_url: first.html_url || cfg.workflowUrl,
          display_title: first.display_title || "",
        };
      }
    }
    if (prRes.ok) {
      const prList = await prRes.json();
      const pr = Array.isArray(prList) ? prList[0] : null;
      if (pr) {
        openPr = {
          number: pr.number,
          html_url: pr.html_url || "",
          title: pr.title || "",
        };
      }
    }
  } catch {
    return jsonResponse({ ok: false, configured: true, error: "查询云端任务状态失败，请稍后重试。" }, 502);
  }

  return jsonResponse({
    ok: true,
    configured: true,
    workflow_url: cfg.workflowUrl,
    latest_run: latestRun,
    open_pr: openPr,
  });
}
