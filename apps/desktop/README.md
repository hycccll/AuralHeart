# 聆心桌面端（apps/desktop）

T0-2 落地的前端脚手架：Tauri 2 桌面壳 + React 18 界面。
P0 阶段 Rust 只负责窗口与 sidecar 生命周期，业务逻辑在 `services/core`（Python）。

## 技术栈与版本

| 项         | 版本（本仓库锁定）                                                        |
| ---------- | ------------------------------------------------------------------------- |
| Tauri      | 2（crate `tauri` 2.x，CLI `@tauri-apps/cli` 2.13.0）                      |
| React      | 18.3.1（react-dom 同级）                                                  |
| TypeScript | 5.6.3（`strict`、`noUnusedLocals`）                                       |
| 构建       | Vite 6.4.6 + `@vitejs/plugin-react` 4.7.0                                 |
| 状态管理   | zustand 5.1.0                                                             |
| 样式       | **Tailwind CSS 3.4.19**（PostCSS 8 + autoprefixer；未引入其它 UI 组件库） |
| Lint       | ESLint 9.39.5（flat config）+ typescript-eslint 8                         |

> Tailwind 选 v3：配置式 `tailwind.config.js` 与 P0 的极简需求匹配，后续可整体迁到 v4。

## 目录结构

严格对应《聆心-开发-v1.md》§3：

```
src/app/         应用装配（App）
src/views/       页面（HomeView：P0 首页占位）
src/components/  通用组件（StatusBadge）
src/scene/       场景与物件锚点（sceneLayout：书桌/床/窗边）
src/avatar/      立绘渲染接口（avatarRenderer：静态占位实现）
src/store/       zustand store（appStore：角色名/文案/情绪/连接状态）
src/api/         core 的 HTTP/WS 客户端（client：/healthz、WS 地址；wsClient：单连接 /ws、握手、自动重连、流式回调；sidecar：状态/健康等待；protocolTypes：schema 生成物；protocol：类型安全入口）
src/styles/      样式与 Tailwind 入口（index.css）
src-tauri/       Tauri 2 Rust 壳（窗口 + sidecar 生命周期）
```

## 常用命令

```bash
npm install          # 安装依赖
npm run dev          # 只起 Vite（127.0.0.1:1420）
npm run typecheck    # tsc --noEmit
npm run lint         # eslint .
npm run build        # typecheck + vite build（产物 dist/）
npm run tauri dev    # 起桌面窗口（热更新；Rust 侧会拉起 Python sidecar）
npm run tauri build  # 出安装包（T8-1 再完善）
```

前置条件：Node 18+、Rust stable（`rustup default stable`）、MSVC Build Tools、WebView2 Runtime（Win11 自带）。

## 协议类型（T1-1b）

`src/api/protocolTypes.ts` 由 `protocol/schema.json` 生成（勿手改），重新生成、重跑时机与 CI 校验见 [docs/协议类型生成.md](../../docs/协议类型生成.md)。

## WS 客户端（T1-3）

单连接 `ws://127.0.0.1:8787/ws`（由 `coreBaseUrl()` 换 scheme），连上先发 `session.open`，断线按指数退避自动重连（初始约 400ms、上限 10s、±20% 抖动）并重发握手；回调与实现细节见 `src/api/wsClient.ts` 和 [docs/WS客户端说明.md](../../docs/WS客户端说明.md)。

## T0-4 sidecar 集成（窗口 + 后端）

开发期 Rust 侧用 `std::process::Command` 拉起 Python sidecar（不使用 Tauri sidecar 打包通道，打包在 T8-1 换成 PyInstaller 产物）：

```
app setup → 后台线程
  → 检查 127.0.0.1:8787 是否被占用（占用则给可读错误，不拉起）
  → 定位 services/core（环境变量 / 仓库根 / exe 祖先 / CWD 祖先）
  → spawn: uv run uvicorn app.main:app --host 127.0.0.1 --port 8787
  → 轮询 GET /healthz，直到 status=ok 或超时（默认 20s）
  → 通过后才把状态置为 online；前端据此显示「已连接」
```

- 配置单一来源：`src-tauri/sidecar.config.json`（编译期内嵌）。端口默认 8787，与 `src/api/client.ts` 的默认 base URL 一致。
- 主窗口在 `setup` 里用 `WebviewWindowBuilder` 创建，并用 `data_directory` 把 WebView2 用户数据固定到
  `apps/desktop/.webview2/`（I: 盘，gitignore）；`tauri.conf.json` 的 `app.windows` 因此置空。
  可用 `LIAOXIN_WEBVIEW2_DATA_DIR` 覆盖；打包后无源码树时退回应用本地数据目录。
- 工作区缓存：`scripts/cache-env.ps1` 把 `CARGO_HOME`、`CARGO_TARGET_DIR`、`UV_CACHE_DIR`、
  `PIP_CACHE_DIR`、`npm_config_cache`、`TMP/TEMP` 指到仓库内（`.cache/` 与根 `target/`）；`apps/desktop/.npmrc`
  固定 npm 项目缓存。脚本入口 `scripts/dev.ps1` / `scripts/smoke-sidecar.ps1` 会自动调用；
  直接跑 cargo/npm 前可先 `. .\scripts\cache-env.ps1; Enable-WorkspaceCaches -Root (Resolve-Path .)`。
- 环境变量覆盖：`LIAOXIN_CORE_HOST`、`LIAOXIN_CORE_PORT`、`LIAOXIN_CORE_DIR`、`LIAOXIN_SIDECAR_PROGRAM`、
  `LIAOXIN_SIDECAR_ARGS`（JSON 字符串数组）、`LIAOXIN_SIDECAR_LOG_DIR`、`LIAOXIN_HEALTH_TIMEOUT_MS`、
  `LIAOXIN_WEBVIEW2_DATA_DIR`、`LIAOXIN_SIDECAR_DISABLED=1`、`LIAOXIN_SIDECAR_EXIT_ON_FAILURE=1`。
- 健康等待失败：状态置 `failed` 并带中文原因（端口占用、uv 缺失、core 目录缺失、提前退出、超时 + 日志尾部）；
  窗口保持打开用于展示错误，关窗即退出；自动化场景可设 `LIAOXIN_SIDECAR_EXIT_ON_FAILURE=1` 直接退出。
- 退出清理：`RunEvent::ExitRequested/Exit` 调 `TerminateJobObject` 终止整棵进程树；
  Windows Job Object 设置 `KILL_ON_JOB_CLOSE`，应用异常退出（panic/被强杀）时由系统兜底杀子进程。
  Job 创建失败时退回 `taskkill /PID <pid> /T /F`。
- 日志：仓库根 `.sidecar-logs/sidecar-*.log`（不入库），前端会显示路径。

无 GUI 验证：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/smoke-sidecar.ps1   # 拉起→/healthz→杀进程→无残留 + 端口占用报错
cargo test --all-targets               # Rust 侧健康探测/端口检测/配置单测
```

## 与其它任务的关系

- `src/api/client.ts` 默认访问 `http://127.0.0.1:8787`，可用 `VITE_CORE_BASE_URL` 覆盖；T0-4 起窗口启动会自动拉起 core，首页自动等待健康结果并显示状态/失败原因。
- `src-tauri/capabilities/default.json` 当前只开放 `core:default`，需要新权限时按最小必要增补。
- 图标由 `src-tauri/app-icon.png` 生成：`npx tauri icon src-tauri/app-icon.png`。

## 占位说明

首页标题「聆心」+ 一句占位文案；情绪与「打招呼」次数由 zustand store 驱动（点按钮会改情绪与计数，立绘表情随之切换），用来验证 Tailwind 与状态管理都已接通。素材、真实对话与场景渲染在后续任务替换。
