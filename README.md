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

> 占位：安装/配置章节待 T8-2 补。

- 前端：Tauri 2 + React 18 + TypeScript + Vite（`apps/desktop`）；脚手架由 T0-2 落地后补 `npm install` / `npm run tauri dev` 步骤。
- 后端：Python 3.11 + FastAPI sidecar（`services/core`）；脚手架由 T0-3 落地后补启动命令。
- 协议：`protocol/schema.json` 由 `services/core/protocol` 的 pydantic 模型生成（T1-1a）。

## 许可证

本项目以 **PolyForm Noncommercial License 1.0.0** 发布，即 **source-available, non-commercial（源码可见、禁止商用）**。

- 完整许可文本与 `Required Notice`：仓库根 [LICENSE](LICENSE)
- 版权、CLA 与贡献规则：仓库内 [docs/许可与贡献.md](docs/许可与贡献.md)
