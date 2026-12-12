# 聆心（AuralHeart）

聆心是一个本地优先的 AI 桌面伴侣：模型由你自带 OpenAI 兼容 API，记忆、情感与人物模型都落在本机。

## 目录结构

严格对应 [docs/聆心-开发-v1.md](docs/聆心-开发-v1.md) §3：

```
apps/desktop/        Tauri 2 + React 桌面壳与界面
  src/app/           应用装配与启动
  src/views/         页面（聊天、记忆管理、设置、调试）
  src/components/    通用组件
  src/scene/         场景与物件锚点
  src/avatar/        立绘渲染
  src/store/         前端状态（zustand）
  src/api/           WS / HTTP 客户端
  src/styles/        样式与 Tailwind 入口
  src-tauri/         Tauri 2 Rust 壳（窗口 + sidecar 生命周期）
services/core/       Python 3.11 core（FastAPI + WS）
  app/main.py        服务入口
  agent/             agent 循环、工具注册与实现
  context/           上下文预算、装配、裁剪、观测
  memory/            store、decay、retrieval_adapter、injection、reconstruct、writeback
  emotion/           feeling 解析、person_model、规则、projection
  intent/            意图分类器与配额
  providers/         model、retriever、store
  protocol/          pydantic → schema.json
  config/            配置与默认值
protocol/schema.json 前后端协议单一来源（由 services/core/protocol 生成）
docs/                项目文档
assets/              公开素材（assets/private/ 为私有素材，内容不入库）
scripts/             开发与打包脚本
tests/               跨端与端到端测试
```

## 本地运行

> 安装/配置章节待 T8-2 补；以下为开发期路径。

前置：Node 18+、Rust stable、[uv](https://docs.astral.sh/uv/)、WebView2 Runtime（Win11 自带）。

```powershell
# 一条命令：同步 Python 依赖 → 后端可启动预检 → 端口检查 → 启动 Tauri
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1

# 干净重装：清 .venv / node_modules / target 后重来
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -Reset

# 只起 sidecar（调后端/手工联调，Ctrl+C 结束）
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -NoGui

# 无 GUI 冒烟：拉起 sidecar → /healthz → 杀进程 → 无残留 + 端口占用错误路径
powershell -ExecutionPolicy Bypass -File scripts/smoke-sidecar.ps1

# 端到端聊天链路：真实 uvicorn + 前端真实 WS 客户端，验证流式回显、取消、
# 服务端编码器帧跨端解析与 >60s 心跳保活（实等约 70s）；自动选空闲端口（不用 8787），
# 跑完杀进程并检查无残留，日志在 .e2e-logs/
powershell -ExecutionPolicy Bypass -File scripts/e2e-chat.ps1

# 全量门禁（E2E 默认不跑，加 -WithE2E 才执行）
powershell -ExecutionPolicy Bypass -File scripts/check-all.ps1 -WithE2E
```

- 「本地可运行」的验收标准与未来打包占位见 [docs/可运行构建.md](docs/可运行构建.md)。
- 前端：Tauri 2 + React 18 + TypeScript + Vite（`apps/desktop`）。
- 后端：Python 3.11 + FastAPI sidecar（`services/core`），开发期由 Tauri/Rust 侧拉起并守护；
  端口默认 `127.0.0.1:8787`，配置见 `apps/desktop/src-tauri/sidecar.config.json`。
- 协议：`protocol/schema.json` 由 `services/core/protocol` 的 pydantic 模型生成（T1-1a）。
- 缓存就近（不修改全机环境变量）：`scripts/dev.ps1` / `scripts/smoke-sidecar.ps1` 通过
  `scripts/cache-env.ps1` 把 cargo/uv/pip/npm 缓存与 `TMP/TEMP` 指到仓库内 `.cache/`、cargo target 指到仓库根 `target/`；
  `apps/desktop/.npmrc` 固定 npm 项目缓存；WebView2 用户数据在 `apps/desktop/.webview2/`。
  以上目录均已 gitignore。

## 许可证

本项目以 **PolyForm Noncommercial License 1.0.0** 发布，即 **source-available, non-commercial（源码可见、禁止商用）**。

- 完整许可文本与 `Required Notice`：仓库根 [LICENSE](LICENSE)
- 版权、CLA 与贡献规则：仓库内 [docs/许可与贡献.md](docs/许可与贡献.md)
