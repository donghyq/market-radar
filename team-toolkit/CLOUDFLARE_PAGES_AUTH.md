# Cloudflare Pages 边缘鉴权部署指南

本仓库用 Cloudflare Pages 托管 `docs/` 目录，并在边缘拦截所有请求：未登录的浏览器访问会看到口令登录页，脚本和数据请求直接返回 401。整套方案不依赖数据库，也不需要改动看板代码。

## 5 分钟上线步骤

1. **连接私有 GitHub 仓库**
   登录 Cloudflare 控制台 → Workers & Pages → Create → Pages → Connect to Git，选择本仓库与分支（`main`）。

2. **填写构建设置**
   - Framework preset：None
   - Build command：留空
   - Build output directory：`docs`
   - Root directory：`/`（保持默认，鉴权中间件位于仓库根目录的 `functions/`）

3. **配置口令环境变量**
   在 Pages 项目的 Settings → Environment variables 中新增 `TEAM_PASSCODE`（Production 与 Preview 都建议配置），然后重新部署。
   支持三种写法：
   - 单口令：`my-secret`
   - 多人口令（共用口令）：`pass1,pass2`
   - 按人发放（便于随时踢人）：`alice:pass1,bob:pass2`
   逗号和换行都可以分隔。

4. **仓库转私有并关掉 GitHub Pages**
   GitHub 仓库 Settings → General → Change visibility → Private。
   随后进入 Settings → Pages，把 Source 设为 None（或删除已发布的站点），避免同一份看板继续从 `github.io` 公网裸奔。

5. **验证**
   打开 Pages 分配的域名，应看到口令登录页；输入口令后进入看板，30 天内无需重复输入。
   退出登录访问 `https://<你的域名>/__logout`。

## 未配置口令时的行为

如果 `TEAM_PASSCODE` 缺失或为空，站点会拒绝所有请求并返回 503 提示页，不会放行任何内容。这是有意的默认拒绝设计，避免配置遗漏导致数据公开。

## 更换口令与踢人

- **换口令**：修改 `TEAM_PASSCODE` 环境变量后重新部署。旧口令立即失效。
- **踢掉某个人**：把 `alice:pass1` 从 `TEAM_PASSCODE` 里删掉再重新部署。签名密钥按人派生，只有 Alice 的登录 Cookie 会失效，其他人不受影响。
- **踢掉所有人**：直接清空或整体替换 `TEAM_PASSCODE`。

## 脚本与自动化访问

不使用浏览器时，可以带 HTTP Basic 认证头访问任意地址：

```bash
curl -u alice:pass1 https://<你的域名>/data/hosted-market.json -o hosted-market.json
```

用户名填 `alice`（无用户名的口令留空即可），口令填对应密码。

## 本地调试

用 `npx wrangler pages dev docs` 启动后，访问 `http://127.0.0.1:8788`。本地地址下签发的 Cookie 不带 `Secure` 属性，便于明文调试。

## 发布目录体积约束

Cloudflare Pages 限制单个文件不超过 25 MiB。评论载荷超过 14 MiB 时，`scripts/export_dashboard.py` 会把它拆成 `docs/data/market-comments-part-*.js` 多个分片，并删除超大的 `docs/market-comments.js`。`scripts/verify_ci.py` 会检查 `docs/` 下没有任何单个文件超过 24 MiB（`--max-docs-file-mb`）。

## 启用网页端一键立项深挖（`/api/deep-dive`）

看板的「立项深挖」页支持在网页端直接点 **「+ 新建立项深挖」** 和 **「刷新数据」**，无需本地敲命令。边缘接口 `functions/api/deep-dive.js` 已自动受 `TEAM_PASSCODE` 鉴权保护，只需再补配一个环境变量：

1. 在 Cloudflare Pages 项目的 **Settings → Environment variables**（Production）新增 `GITHUB_DISPATCH_TOKEN`（勾选 Secret）。
2. 值填入对 `donghyq/market-radar` 具备 **Actions: Read and write** 权限的单仓 Fine-grained PAT（可直接复用仓库 Secrets 中的 `ROUTINE_PAT`）。
3. 保存后触发一次重新部署，网页端即可直接派发 `.github/workflows/deep_dive.yml` 并原地查看云端采集与自动合并进度。
