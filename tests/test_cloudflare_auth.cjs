const { test } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const MIDDLEWARE_URL = pathToFileURL(path.join(__dirname, "..", "functions", "_middleware.js")).href;
const ORIGIN = "https://radar.example.com";

let middleware = null;
async function loadMiddleware() {
  if (!middleware) middleware = await import(MIDDLEWARE_URL);
  return middleware;
}

function makeContext(url, { method = "GET", headers = {}, body, env = {}, next } = {}) {
  const request = new Request(url, { method, headers, body });
  let nextCalls = 0;
  const context = {
    request,
    env,
    next: next || (async () => {
      nextCalls += 1;
      return new Response("protected-content", { status: 200, headers: { "Content-Type": "text/plain" } });
    }),
  };
  Object.defineProperty(context, "nextCalls", { get: () => nextCalls });
  return context;
}

function formBody(fields) {
  return new URLSearchParams(fields).toString();
}

function cookiePair(response) {
  const raw = response.headers.get("Set-Cookie") || "";
  return raw.split(";")[0];
}

async function login(passcode, { env, next = "/index.html", origin = ORIGIN } = {}) {
  const { onRequest } = await loadMiddleware();
  const context = makeContext(`${origin}/__auth`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: formBody({ passcode, next }),
    env,
  });
  return onRequest(context);
}

test("未配置 TEAM_PASSCODE 时 fail-closed 返回 503 且不放行", async () => {
  const { onRequest } = await loadMiddleware();
  for (const env of [{}, { TEAM_PASSCODE: "" }, { TEAM_PASSCODE: " , \n " }]) {
    const context = makeContext(`${ORIGIN}/index.html`, { env, headers: { Accept: "text/html" } });
    const response = await onRequest(context);
    assert.equal(response.status, 503);
    assert.equal(context.nextCalls, 0);
    const body = await response.text();
    assert.match(body, /TEAM_PASSCODE/);
    assert.doesNotMatch(body, /protected-content/);
  }
});

test("未登录访问页面返回 401 登录页，未登录访问数据接口返回 401 且不泄露内容", async () => {
  const { onRequest } = await loadMiddleware();
  const env = { TEAM_PASSCODE: "team-secret" };

  const pageContext = makeContext(`${ORIGIN}/index.html`, { env, headers: { Accept: "text/html" } });
  const page = await onRequest(pageContext);
  assert.equal(page.status, 401);
  assert.equal(pageContext.nextCalls, 0);
  const pageBody = await page.text();
  assert.match(pageBody, /action="\/__auth"/);
  assert.match(pageBody, /口令/);
  assert.doesNotMatch(pageBody, /protected-content/);

  for (const target of ["/data/hosted-market.json", "/market-comments.js", "/data/market-comments-part-1.js"]) {
    const dataContext = makeContext(`${ORIGIN}${target}`, { env, headers: { Accept: "*/*" } });
    const data = await onRequest(dataContext);
    assert.equal(data.status, 401);
    assert.equal(dataContext.nextCalls, 0);
    assert.equal(await data.text(), "Unauthorized");
  }
});

test("多人口令登录签发签名 Cookie，凭有效 Cookie 放行", async () => {
  const { onRequest } = await loadMiddleware();
  const env = { TEAM_PASSCODE: "alice:pass1,bob:pass2" };

  const loginResponse = await login("pass2", { env, next: "/?tab=signals" });
  assert.equal(loginResponse.status, 302);
  assert.equal(loginResponse.headers.get("Location"), "/?tab=signals");
  const setCookie = loginResponse.headers.get("Set-Cookie");
  assert.match(setCookie, /^mr_team_auth=/);
  assert.match(setCookie, /HttpOnly/);
  assert.match(setCookie, /Secure/);
  assert.match(setCookie, /SameSite=Lax/);
  assert.match(setCookie, /Path=\//);
  assert.match(setCookie, /Max-Age=2592000/);

  const cookie = cookiePair(loginResponse);
  const okContext = makeContext(`${ORIGIN}/index.html`, { env, headers: { Cookie: cookie, Accept: "text/html" } });
  const ok = await onRequest(okContext);
  assert.equal(ok.status, 200);
  assert.equal(okContext.nextCalls, 1);
  assert.equal(await ok.text(), "protected-content");
});

test("错误口令、伪造与篡改 Cookie 一律拒绝", async () => {
  const { onRequest } = await loadMiddleware();
  const env = { TEAM_PASSCODE: "alice:pass1,bob:pass2" };

  const wrong = await login("not-the-passcode", { env });
  assert.equal(wrong.status, 401);
  assert.equal(wrong.headers.get("Set-Cookie"), null);

  const good = await login("pass1", { env });
  const cookie = cookiePair(good);
  const [payload, signature] = cookie.replace(/^mr_team_auth=/, "").split(".");

  const forged = [
    "mr_team_auth=forged.payload",
    "mr_team_auth=" + payload + "." + signature.slice(0, -2) + "AA",
    "mr_team_auth=" + Buffer.from(JSON.stringify({ u: "alice", e: 4102444800 })).toString("base64url") + "." + signature,
    "mr_team_auth=" + payload,
  ];
  for (const value of forged) {
    const context = makeContext(`${ORIGIN}/index.html`, { env, headers: { Cookie: value, Accept: "text/html" } });
    const response = await onRequest(context);
    assert.equal(response.status, 401, `应拒绝 ${value.slice(0, 40)}`);
    assert.equal(context.nextCalls, 0);
  }
});

test("退出登录清除 Cookie", async () => {
  const { onRequest } = await loadMiddleware();
  const env = { TEAM_PASSCODE: "team-secret" };
  for (const method of ["GET", "POST"]) {
    const context = makeContext(`${ORIGIN}/__logout`, { method, env });
    const response = await onRequest(context);
    assert.equal(response.status, 302);
    assert.equal(response.headers.get("Location"), "/");
    const setCookie = response.headers.get("Set-Cookie");
    assert.match(setCookie, /^mr_team_auth=;/);
    assert.match(setCookie, /Max-Age=0/);
  }
});

test("开放重定向防护：只跳回本站相对路径", async () => {
  for (const next of ["//evil.com/steal", "https://evil.com/steal", "/\\evil.com", "javascript:alert(1)", "evil.com", ""]) {
    const response = await login("team-secret", { env: { TEAM_PASSCODE: "team-secret" }, next });
    assert.equal(response.status, 302);
    assert.equal(response.headers.get("Location"), "/", `next=${next} 应回落到 /`);
  }
  const kept = await login("team-secret", { env: { TEAM_PASSCODE: "team-secret" }, next: "/docs/index.html?a=1#x" });
  assert.equal(kept.headers.get("Location"), "/docs/index.html?a=1#x");
});

test("Basic Auth 作为脚本与自动化回退方式", async () => {
  const { onRequest } = await loadMiddleware();
  const env = { TEAM_PASSCODE: "alice:pass1,team-secret" };
  const basic = (user, pass) => "Basic " + Buffer.from(`${user}:${pass}`).toString("base64");

  const ok = makeContext(`${ORIGIN}/data/hosted-market.json`, { env, headers: { Authorization: basic("alice", "pass1") } });
  assert.equal((await onRequest(ok)).status, 200);
  assert.equal(ok.nextCalls, 1);

  const anonymous = makeContext(`${ORIGIN}/data/hosted-market.json`, { env, headers: { Authorization: basic("", "team-secret") } });
  assert.equal((await onRequest(anonymous)).status, 200);

  for (const header of [basic("alice", "wrong"), basic("bob", "pass1"), basic("alice", "pass1:extra"), "Basic !!!not-base64"]) {
    const context = makeContext(`${ORIGIN}/data/hosted-market.json`, { env, headers: { Authorization: header } });
    const response = await onRequest(context);
    assert.equal(response.status, 401, `应拒绝 ${header}`);
    assert.equal(context.nextCalls, 0);
  }
});

test("本地调试（127.0.0.1 / localhost）签发的 Cookie 不带 Secure", async () => {
  for (const origin of ["http://127.0.0.1:8788", "http://localhost:8788"]) {
    const response = await login("team-secret", { env: { TEAM_PASSCODE: "team-secret" }, origin });
    assert.equal(response.status, 302);
    assert.doesNotMatch(response.headers.get("Set-Cookie"), /Secure/);
    assert.match(response.headers.get("Set-Cookie"), /HttpOnly/);
  }
});

test("删除某个人的口令只让他的 Cookie 失效，其他人不受影响", async () => {
  const { onRequest } = await loadMiddleware();
  const before = { TEAM_PASSCODE: "alice:pass1,bob:pass2" };
  const aliceCookie = cookiePair(await login("pass1", { env: before }));
  const bobCookie = cookiePair(await login("pass2", { env: before }));

  const after = { TEAM_PASSCODE: "alice:pass1" };
  const aliceContext = makeContext(`${ORIGIN}/index.html`, { env: after, headers: { Cookie: aliceCookie, Accept: "text/html" } });
  assert.equal((await onRequest(aliceContext)).status, 200);

  const bobContext = makeContext(`${ORIGIN}/index.html`, { env: after, headers: { Cookie: bobCookie, Accept: "text/html" } });
  assert.equal((await onRequest(bobContext)).status, 401);
  assert.equal(bobContext.nextCalls, 0);
});
