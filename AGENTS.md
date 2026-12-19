---
type: project
status: active
updated: 2026-12-19
---

# gemini-web2api · Gemini Web 反向网关（Mag1cFall/Gemini-Web2API fork）

> 上级规则：`~/Github_projects/AGENTS.md`。本地 fork：origin=`dhammavipassi/Gemini-Web2API`（我们的 fork），upstream=`Mag1cFall/Gemini-Web2API`。

## 定位

把 gemini.google.com 网页端额度投影为 OpenAI / Claude / Gemini 三协议 API 的常驻网关（上游 Mag1cFall/Gemini-Web2API 的本地 fork）。

- 本机常驻：LaunchAgent `com.dhammavipassi.gemini-web2api` → `bin/gemini-web2api --listen 127.0.0.1:8007 --open-ui=false`，WorkingDirectory=仓库根。
- 运行数据：`data/`（SQLite 请求账本、日志）、`auth/`（账号状态）、`.env`（配置）均在 `.gitignore`，只留本机。
- 当前状态：已导入 5 个 Google AI Pro 账号（2026-12-19，专用 Chrome 登录 profile `~/.local/share/gemini-web2api-login-profile` 经 CDP 导入，随后该登录窗口已关闭）；`/readyz` → accounts=5 available=5。

## 边界

- 只做「网页额度 → 标准 API」网关，不承载自动化管道业务逻辑，**不进自动化主链**（不写入 `:3425` / `:2048` 路由链）。
- 不调用官方 Gemini API / AI Studio / Antigravity，不持有凭据。
- 仅监听 `127.0.0.1`，不开公网端口；管理端默认无鉴权，仅本机。
- 本地修改提交到 fork `main` 并 push origin；合并上游：`git fetch upstream && git merge upstream/main`，冲突手动解决（daily-sync `standard-fork` / `manual`）。

## 常用命令

```bash
# 前端（pnpm 12 对 packageManager=11.10.0 的校验需 --pm-on-fail=ignore）
pnpm --pm-on-fail=ignore -C web install --frozen-lockfile
pnpm --pm-on-fail=ignore -C web build
# Go 构建（内嵌 web dist）
go build -tags nomsgpack -o bin/gemini-web2api ./cmd/gemini-web2api
# 测试
go test -mod=readonly -vet=off ./...
# 健康 / 管理端
curl -s http://127.0.0.1:8007/readyz
open http://127.0.0.1:8007/
# 账号重登（单命令）：自动开专用 Chrome → 登录 → 自动发现/导入/verify → 达标自动关窗
python3 scripts/login-loop.py --open-chrome --expect 5 --require-pro
# 账号巡检（_scripts，每 5 分钟由 LaunchAgent 自动跑；单独跑一次看状态）
python3 ~/Github_projects/_scripts/gemini_web_gateway_monitor.py --no-alert
```

- 账号重登触发：`_scripts/gemini_web_gateway_monitor.py` 推到 OmniFocus `故障 · Gemini Web 网关` 时，按备注步骤跑上面的重登命令即可；`auth_required`（需重登）账号会在浏览器重新登录后被 `login-loop.py` 以 `relogin` 路径重新导入（`--expect 5` 达标退出）。
- 账号来源是 Cookie 导入（macOS 上上游不支持 Chrome OAuth 续签，仅 Windows amd64），会话失效只能人工重登；网关自身每 ~10 分钟轮换 Cookie 保活。

## 验收判据

- `go test ./...` 全绿；`/readyz` 返回 `status: ready`。
- 监控：automation-hub `src/state.py` 的 `ZONE_MAP` 已登记 `com.dhammavipassi.gemini-web2api`（基础设施），automation.json 中 `scope=owned`。
- 更新闭环：daily-sync `scripts/registry.json` 条目 `gemini-web2api`（static-fork / standard-fork / push-origin / manual / runtime_contract，探针 `docker_endpoint:http://127.0.0.1:8007/readyz`）。
