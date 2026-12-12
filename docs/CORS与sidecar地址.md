# CORS 与 sidecar 地址

> T1-5：修复「webview 探测 `/healthz` 被 CORS 挡掉 → 界面永远显示 core 服务未连接」。
> 代码：`services/core/app/cors.py`（中间件装配）与 `services/core/app/main.py`（挂载点）。

## 1. 为什么需要 CORS

core sidecar 监听 `http://127.0.0.1:8787`，而前端运行在 webview 里，两者的源不同：

| 运行形态 | webview origin | 对 sidecar 的请求 |
| --- | --- | --- |
| `npm run tauri dev`（vite） | `http://127.0.0.1:1420` | 跨源 fetch，浏览器强制 CORS |
| Tauri 2 打包 | `tauri://localhost`（部分平台/配置为 `http://tauri.localhost` 或 `https://tauri.localhost`） | 同上 |

跨源请求若响应没有 `Access-Control-Allow-Origin`，webview 会直接拦截（前端表现为
`Failed to fetch`），即使 sidecar 已经健康、Rust 侧探测也通过——这正是 T1-5 之前
「core 服务未连接」误报的根因。服务端用 FastAPI `CORSMiddleware` 对允许的源回显该头。

## 2. 允许的源（默认）与打包后 origin 的关系

默认允许来源写死在 `app/cors.py` 的 `DEFAULT_CORS_ORIGINS`，覆盖两种运行形态：

- `http://127.0.0.1:1420`、`http://localhost:1420` —— vite dev（tauri dev 默认端口 1420）；
- `tauri://localhost` —— Tauri 2 打包后 Windows 上常见的自定义 scheme origin；
- `http://tauri.localhost` / `https://tauri.localhost` —— Tauri 2 打包后另一类
  origin 写法（随平台与 `tauri.conf.json` 配置而不同），两种 scheme 都放行。

打包后 origin 不是固定的，取决于 Tauri 版本/平台/配置；**如果换了壳配置导致探测仍被
CORS 挡，把新 origin 加进环境变量即可（见 §3），不需要改代码。**

## 3. 配置覆盖：`LIAOXIN_CORS_ORIGINS`

环境变量 `LIAOXIN_CORS_ORIGINS`（逗号分隔，逐项去空白）覆盖默认列表：

```powershell
$env:LIAOXIN_CORS_ORIGINS = "http://127.0.0.1:1420,http://my-dev-host:5173"
```

- 未设置或全为空白 → 使用 `DEFAULT_CORS_ORIGINS`。
- 设置后是**整体替换**（默认来源不再放行），适合自定义 dev 地址或验证问题。
- 列表来自部署方显式配置；本服务从不使用 `*` 通配来源。`*`（含前后空白）会被
  启动时直接拒绝并抛错，出现新 origin 时请逐个列出，不要写通配。

## 4. 方法与头最小化、凭据关闭

- `allow_methods = GET, POST, PATCH`：健康探测（GET）、JSON API（POST）与设置更新
  （PATCH `/settings`，T7-2a）。
  **WebSocket 握手不受 CORS 约束**——浏览器对 WebSocket 升级请求不发 preflight、
  不检查 ACAO，所以 `/ws` 不需要也不依赖这里的配置。
- `allow_headers = Accept, Content-Type`：探测请求与后续 JSON 请求体实际用到的头。
- `allow_credentials = false`：sidecar API 不依赖 cookie/凭据；同时避免
  「通配来源 + 凭据」这类被浏览器禁止的组合。

## 5. 前端地址的单一来源

前端不硬编码第二份地址：`apps/desktop/src/api/client.ts` 的 `coreBaseUrl()` 读
`VITE_CORE_BASE_URL`（未设置时回落 `http://127.0.0.1:8787`，与
`src-tauri/sidecar.config.json` 的默认端口一致）；`sidecar.ts` 的探测优先用 Rust
侧 `sidecar_status` 返回的 `baseUrl`。改端口时同时改 `sidecar.config.json` 与
`VITE_CORE_BASE_URL`（见 `apps/desktop/README.md`），不要新增常量。

## 6. 验证

```powershell
# 允许来源：应回显 access-control-allow-origin
curl.exe -H "Origin: http://127.0.0.1:1420" -i http://127.0.0.1:8787/healthz
# 未允许来源：应没有 access-control-allow-origin 头
curl.exe -H "Origin: http://evil.example" -i http://127.0.0.1:8787/healthz
```

单测：`services/core/tests/test_cors.py`（默认来源逐个回显、未允许来源不回、
preflight、环境变量覆盖与空白回落）。