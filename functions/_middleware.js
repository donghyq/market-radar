/**
 * Cloudflare Pages 边缘鉴权中间件（方案 1：边缘鉴权 + 零数据库）
 *
 * 部署形态：Pages 的 Root directory = "/"，Build output directory = "docs"。
 * 本文件位于仓库根目录 functions/，Cloudflare Pages 会把它编译成拦截所有请求的中间件。
 *
 * 鉴权流程：
 * 1. 未配置 TEAM_PASSCODE 时一律返回 503（fail-closed），绝不裸奔放行；
 * 2. 浏览器访问页面且未登录时返回 401 口令登录页，脚本/数据请求直接返回 401；
 * 3. POST /__auth 校验口令后用 Web Crypto API 签发 HMAC-SHA256 签名 Cookie（记住 30 天）；
 * 4. GET|POST /__logout 清除 Cookie；
 * 5. Authorization: Basic 作为脚本与自动化任务的回退方式。
 *
 * 仅使用标准 Web Fetch / Web Crypto API，零外部依赖，可在 Node 22+ 里直接做单元测试。
 */

const COOKIE_NAME = "mr_team_auth";
const COOKIE_MAX_AGE = 60 * 60 * 24 * 30; // 记住登录 30 天
const AUTH_PATH = "/__auth";
const LOGOUT_PATH = "/__logout";
const SIGNING_PREFIX = "market-radar-team-auth|";

const encoder = new TextEncoder();
const decoder = new TextDecoder();

function base64UrlEncode(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function base64UrlDecode(text) {
  const padded = text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

/**
 * 解析 TEAM_PASSCODE：支持单口令（my-secret）、多人口令（pass1,pass2 或 alice:pass1,bob:pass2），
 * 逗号与换行都可分隔。带 user: 前缀的条目用于按人发放与随时踢人。
 */
function parsePasscodes(raw) {
  if (typeof raw !== "string") return [];
  return raw
    .split(/[,\r\n]+/)
    .map((entry) => entry.trim())
    .filter(Boolean)
    .map((entry) => {
      const sep = entry.indexOf(":");
      if (sep > 0) return { user: entry.slice(0, sep).trim(), secret: entry.slice(sep + 1), raw: entry };
      return { user: "", secret: entry, raw: entry };
    })
    .filter((entry) => entry.secret);
}

/** 常量时间比较：先各自取 SHA-256 摘要再逐字节异或，避免按长度或前缀提前返回。 */
async function timingSafeEqual(a, b) {
  const [da, db] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(a)),
    crypto.subtle.digest("SHA-256", encoder.encode(b)),
  ]);
  const left = new Uint8Array(da);
  const right = new Uint8Array(db);
  let diff = 0;
  for (let i = 0; i < left.length; i++) diff |= left[i] ^ right[i];
  return diff === 0;
}

/** 校验提交的口令；遍历全部条目，避免通过响应时间判断命中了哪一条。 */
async function matchPasscode(entries, submitted) {
  if (typeof submitted !== "string" || !submitted) return null;
  let matched = null;
  for (const entry of entries) {
    const secretOk = await timingSafeEqual(submitted, entry.secret);
    const rawOk = await timingSafeEqual(submitted, entry.raw);
    if ((secretOk || rawOk) && !matched) matched = entry;
  }
  return matched;
}

/** 每个口令派生一把独立的签名密钥：删除某个人的口令只会让他的 Cookie 失效，其余人不受影响。 */
async function signingKeyFor(secret) {
  const material = await crypto.subtle.digest("SHA-256", encoder.encode(SIGNING_PREFIX + secret));
  return crypto.subtle.importKey("raw", material, { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

async function issueToken(entry) {
  const exp = Math.floor(Date.now() / 1000) + COOKIE_MAX_AGE;
  const payload = base64UrlEncode(encoder.encode(JSON.stringify({ u: entry.user, e: exp })));
  const key = await signingKeyFor(entry.secret);
  const signature = new Uint8Array(await crypto.subtle.sign("HMAC", key, encoder.encode(payload)));
  return `${payload}.${base64UrlEncode(signature)}`;
}

async function verifyToken(entries, token) {
  if (typeof token !== "string") return null;
  const dot = token.indexOf(".");
  if (dot <= 0) return null;
  const payloadText = token.slice(0, dot);
  const signatureText = token.slice(dot + 1);
  let data;
  try {
    data = JSON.parse(decoder.decode(base64UrlDecode(payloadText)));
  } catch {
    return null;
  }
  if (!data || typeof data.e !== "number" || data.e < Math.floor(Date.now() / 1000)) return null;
  const user = typeof data.u === "string" ? data.u : "";
  let signature;
  try {
    signature = base64UrlDecode(signatureText);
  } catch {
    return null;
  }
  for (const entry of entries) {
    if (entry.user !== user) continue;
    const key = await signingKeyFor(entry.secret);
    let ok = false;
    try {
      ok = await crypto.subtle.verify("HMAC", key, signature, encoder.encode(payloadText));
    } catch {
      ok = false;
    }
    if (ok) return { user: entry.user, exp: data.e };
  }
  return null;
}

function readCookie(request, name) {
  const header = request.headers.get("Cookie") || "";
  for (const part of header.split(";")) {
    const eq = part.indexOf("=");
    if (eq < 0) continue;
    if (part.slice(0, eq).trim() === name) return part.slice(eq + 1).trim();
  }
  return "";
}

function isLocalDebug(url) {
  return url.hostname === "127.0.0.1" || url.hostname === "localhost";
}

function buildCookie(token, url) {
  const attrs = [
    `${COOKIE_NAME}=${token}`,
    "HttpOnly",
    "Path=/",
    `Max-Age=${COOKIE_MAX_AGE}`,
    "SameSite=Lax",
  ];
  if (!isLocalDebug(url)) attrs.push("Secure");
  return attrs.join("; ");
}

function clearCookie(url) {
  const attrs = [`${COOKIE_NAME}=`, "HttpOnly", "Path=/", "Max-Age=0", "SameSite=Lax"];
  if (!isLocalDebug(url)) attrs.push("Secure");
  return attrs.join("; ");
}

/** 只允许跳回本站相对路径：拒绝 //evil.com、绝对 URL 和带控制字符的目标。 */
function safeRedirect(target) {
  if (typeof target !== "string") return "/";
  const value = target.trim();
  if (!value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return "/";
  if (/[\u0000-\u001f\u007f]/.test(value)) return "/";
  try {
    const base = "https://market-radar.invalid";
    const url = new URL(value, base);
    if (url.origin !== base) return "/";
    return url.pathname + url.search + url.hash;
  } catch {
    return "/";
  }
}

/** 判断是否浏览器页面导航：这类请求返回登录页，其余（JSON/JS/数据接口）直接 401。 */
function wantsHtml(request, url) {
  if (request.method !== "GET" && request.method !== "HEAD") return false;
  if ((request.headers.get("Accept") || "").includes("text/html")) return true;
  if (url.pathname.endsWith("/") || url.pathname.endsWith(".html")) return true;
  return !/\.[a-z0-9]+$/i.test(url.pathname);
}

function htmlResponse(status, body) {
  return new Response(body, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

function loginPage(next, message = "") {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>团队看板 · 请输入口令</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         background: #0b0f14; color: #e6edf3; font: 15px/1.6 -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
  .box { width: min(360px, 86vw); padding: 32px 28px; border: 1px solid #1f2933; border-radius: 14px; background: #111820; }
  h1 { margin: 0 0 6px; font-size: 18px; font-weight: 600; }
  p { margin: 0 0 20px; color: #8b98a5; font-size: 13px; }
  label { display: block; margin-bottom: 8px; color: #8b98a5; font-size: 13px; }
  input[type=password] { width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 10px;
                         border: 1px solid #25313d; background: #0b0f14; color: inherit; font-size: 15px; }
  input[type=password]:focus { outline: none; border-color: #3b82f6; }
  button { width: 100%; margin-top: 16px; padding: 10px 12px; border: 0; border-radius: 10px;
           background: #2563eb; color: #fff; font-size: 15px; cursor: pointer; }
  button:hover { background: #1d4ed8; }
  .msg { margin: 0 0 16px; color: #f87171; font-size: 13px; }
</style>
</head>
<body>
<form class="box" method="post" action="${AUTH_PATH}">
  <h1>团队看板</h1>
  <p>请输入团队口令，登录后 30 天内无需重复输入。</p>
  ${message ? `<p class="msg">${escapeHtml(message)}</p>` : ""}
  <input type="hidden" name="next" value="${escapeHtml(next)}">
  <label for="passcode">口令</label>
  <input id="passcode" name="passcode" type="password" autocomplete="current-password" autofocus required>
  <button type="submit">登录</button>
</form>
</body>
</html>`;
}

function misconfiguredPage() {
  return htmlResponse(
    503,
    `<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>服务未配置</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0f14;color:#e6edf3;
font:15px/1.7 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}main{width:min(520px,86vw);padding:28px;
border:1px solid #1f2933;border-radius:14px;background:#111820}h1{margin:0 0 10px;font-size:18px}
code{color:#93c5fd}</style></head>
<body><main>
<h1>看板尚未完成鉴权配置</h1>
<p>站点已按“默认拒绝”处理所有请求。请管理员在 Cloudflare Pages 的环境变量中配置 <code>TEAM_PASSCODE</code> 后重新部署。</p>
<p>支持单口令（如 <code>my-secret</code>）或多人口令（如 <code>alice:pass1,bob:pass2</code>）。</p>
</main></body></html>`,
  );
}

function unauthorizedResponse(request, url) {
  if (wantsHtml(request, url)) return htmlResponse(401, loginPage(url.pathname + url.search));
  return new Response("Unauthorized", {
    status: 401,
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "no-store",
      "WWW-Authenticate": 'Basic realm="market-radar"',
    },
  });
}

async function readSubmitted(request) {
  const contentType = (request.headers.get("Content-Type") || "").toLowerCase();
  try {
    if (contentType.includes("application/json")) {
      const body = await request.json();
      return { passcode: body && (body.passcode || body.password), next: body && (body.next || body.redirect) };
    }
    const form = await request.formData();
    return { passcode: form.get("passcode") || form.get("password"), next: form.get("next") || form.get("redirect") };
  } catch {
    return { passcode: "", next: "" };
  }
}

async function handleAuth(context, url, entries) {
  const { request } = context;
  if (request.method === "POST") {
    const { passcode, next } = await readSubmitted(request);
    const entry = await matchPasscode(entries, typeof passcode === "string" ? passcode : "");
    if (!entry) return htmlResponse(401, loginPage(safeRedirect(next), "口令不正确，请重新输入。"));
    const token = await issueToken(entry);
    return new Response(null, {
      status: 302,
      headers: {
        Location: safeRedirect(next),
        "Set-Cookie": buildCookie(token, url),
        "Cache-Control": "no-store",
      },
    });
  }
  const session = await verifyToken(entries, readCookie(request, COOKIE_NAME));
  if (session) {
    return new Response(null, { status: 302, headers: { Location: safeRedirect(url.searchParams.get("next")), "Cache-Control": "no-store" } });
  }
  return htmlResponse(401, loginPage(safeRedirect(url.searchParams.get("next"))));
}

function handleLogout(url) {
  return new Response(null, {
    status: 302,
    headers: { Location: "/", "Set-Cookie": clearCookie(url), "Cache-Control": "no-store" },
  });
}

async function checkBasicAuth(request, entries) {
  const header = request.headers.get("Authorization") || "";
  if (!/^Basic\s+/i.test(header)) return null;
  let decoded = "";
  try {
    decoded = atob(header.replace(/^Basic\s+/i, "").trim());
  } catch {
    return null;
  }
  const sep = decoded.indexOf(":");
  const user = sep >= 0 ? decoded.slice(0, sep) : "";
  const secret = sep >= 0 ? decoded.slice(sep + 1) : decoded;
  const entry = await matchPasscode(entries, secret);
  if (!entry) return null;
  if (entry.user && entry.user !== user) return null;
  return entry;
}

export async function onRequest(context) {
  const request = context.request;
  const env = context.env || {};
  const url = new URL(request.url);
  const entries = parsePasscodes(env.TEAM_PASSCODE);

  // Fail-closed：未配置口令时拦截所有请求，绝不裸奔放行。
  if (!entries.length) return misconfiguredPage();

  if (url.pathname === AUTH_PATH) return handleAuth(context, url, entries);
  if (url.pathname === LOGOUT_PATH) return handleLogout(url);

  if (await checkBasicAuth(request, entries)) return context.next();
  const session = await verifyToken(entries, readCookie(request, COOKIE_NAME));
  if (session) return context.next();
  return unauthorizedResponse(request, url);
}
