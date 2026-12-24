<div align="center">

<img src="docs/design/character/avatar/chengyin-avatar-512.png" width="132" alt="澄音头像" />

# 聆心 · AuralHeart

**本地优先的 AI 桌面伴侣——她有自己的记忆、情绪，和一间会自己开灯的书房。**

</div>

![澄音在雨夜书房里：左图台灯关着，右图台灯亮着](docs/design/ui-shell-v16-lamp-zoom.jpg)

> 当前是 Windows 上的 **P0 可运行开发版**。现有表现是分层 2D 立绘 + 四时段书房；
> Live2D / three.js 3D 舞台（走动、坐、躺、真灯光）是后续方向，还没有落地。

## 她是什么

聆心（AuralHeart）是一个住在电脑桌面里的 AI 伴侣。模型由你自带 OpenAI 兼容 API，
聊天、记忆、情感与房间状态都保存在本机。她不是随叫随到的问答框：
她会记得之前聊过的事，有情绪和关系状态，偶尔主动开口；夜深了，她会自己把书桌台灯打开。

## 现在能做什么

- **流式陪伴对话** — 多条气泡节奏发送、可取消、历史分页加载；输入在思考时不会抢话。
- **长期记忆** — 原文、重要事实与「相处摘要」多层记忆；关键词 + 可选本地语义检索（Chroma）、
  记忆注入预算与防污染、工具循环里可以检索/写入/重建记忆；检索器有可替换接口和黄金评测集。
- **情感与关系** — 解析每次回复里的 feeling、更新六维 PersonModel；
  主动消息有每日上限、安静时段、未回应抑制，并受关系/情绪调制。
- **会动、会看、会说话** — 1536 分层透明立绘（23 层，待机呼吸/发丝/眨眼）、
  3 档表情（平静/温和/好奇）与说话口型；四时段书房背景随现实时间切换，带天气层。
- **她自己的房间** — `world_state` 持久化台灯状态；后端 tick 按时间自己开关灯，
  对话里的 `room_lamp` 工具由她自己决定是否调用，回复发出之后灯才真的切换。
  前端的 lamp-on / lamp-off 是四时段各一张底图的交叉淡化，**没有用户点击开关灯的入口**。
- **本地优先** — API 配置、聊天、记忆、情感与设置落在本机（SQLite / Chroma）。
  仓库不含你的数据库或密钥；`.env*`、`*.db`、日志与生成缓存均被 gitignore。

## 快速开始

前置：[Node.js](https://nodejs.org/) 20+（推荐 22 LTS）、[Rust](https://rustup.rs/) stable、
[uv](https://docs.astral.sh/uv/)、Windows 10/11 与 WebView2 Runtime（Win11 自带）。
Python 3.11 由 uv 管理。

```powershell
git clone https://github.com/hycccll/AuralHeart.git
cd AuralHeart

# 同步依赖 → 预检 → 启动 Tauri（会自动拉起 Python sidecar）
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1

# 其它常用入口
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -Reset     # 干净重装
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -NoGui     # 只起后端
powershell -ExecutionPolicy Bypass -File scripts/smoke-sidecar.ps1  # 无 GUI 冒烟
powershell -ExecutionPolicy Bypass -File scripts/check-all.ps1      # 全量门禁
```

启动后进入「设置」，填 OpenAI 兼容的 `base URL`、模型名和 API key 即可开始对话。
首次运行可能需要几分钟编译 Rust；默认 sidecar 在 `127.0.0.1:8787`。
目前没有再分发安装包，开发模式运行见 [本地运行指南](docs/运行指南.md)。

## 架构

```text
Tauri 2 桌面壳（React 18 + TypeScript + Vite + zustand）
        │  WebSocket / HTTP
        ▼
Python 3.11 sidecar（FastAPI + pydantic v2）
  ├─ session/  对话回合、流式事件、WS、主动消息
  ├─ context/  五层上下文装配与预算
  ├─ memory/   记忆、摘要、检索、重建、评测
  ├─ emotion/  feeling 解析、六维 PersonModel
  ├─ world/    她自己的房间：world_state、tick、动作
  ├─ agent/    工具循环与 tool 定义
  └─ providers/ 模型与检索适配
        ↓
本机 SQLite / Chroma         你的 OpenAI 兼容模型 API
```

- **前端**：`apps/desktop/` — Tauri 2 + React 18 + TypeScript + Vite + zustand；
  人物在 `src/character/chengyin/`（可替换的临时分层舞台，入口是 `src/components/CharacterStage.tsx`）。
- **后端**：`services/core/` — Python 3.11 + FastAPI；入口 `app/main.py`。
- **协议**：`services/core/protocol/`（pydantic）生成 `protocol/schema.json` 与前端类型，
  单一来源；具体消息见 [协议消息说明](docs/协议消息说明.md)。
- **素材**：运行时立绘/背景在 `apps/desktop/public/character/` 与 `public/backgrounds/`；
  设定图和头像在 [docs/design/character](docs/design/character/)。
- 缓存（`.cache/`）、构建产物（`node_modules/`、`target/`、`dist/` 等）都不入库。

## 质量与开发

全量门禁 `scripts/check-all.ps1` 覆盖：前端 ESLint / Prettier / TypeScript / Vitest / Vite build；
后端 Ruff / mypy / pytest；Rust fmt / clippy / cargo test。CI 配置在
[`.github/workflows/ci.yml`](.github/workflows/ci.yml)，本地提交规范见
[docs/CI与提交规范.md](docs/CI与提交规范.md)。

- 当前门禁：后端 361 项、前端 112 项测试；12 项检查通过（2026-12-24）。
- 运行期本机数据在 `services/core/data/`（gitignored）；不要把数据库、`.env`、API key 提交进来。

## 文档索引

- 产品与设计：[需求 v1](docs/聆心-需求-v1.md) · [设计 v1](docs/聆心-设计-v1.md) ·
  [架构总览 v1.3](docs/聆心-架构总览-v1.md) · [对话节奏与主动性](docs/对话节奏与主动性.md) ·
  [表达风格与持续成长](docs/表达风格与持续成长.md) · [状态机与工具能力](docs/状态机与工具能力.md) ·
  [界面布局与表现层](docs/界面布局与表现层.md)
- 当前实现：[房间世界状态 · 台灯 v1](docs/房间世界状态-台灯-v1.md) ·
  [记忆检索：可替换接口与评测 v1](docs/记忆检索-接口与评测-v1.md) ·
  [角色临时分层待机 · 替换说明](docs/角色临时分层待机-替换说明.md) ·
  [澄音头像三稿](docs/澄音头像-2026-12-24.md)
- 工程：[协议消息说明](docs/协议消息说明.md) · [协议类型生成](docs/协议类型生成.md) ·
  [WS 客户端说明](docs/WS客户端说明.md) · [CI 与提交规范](docs/CI与提交规范.md) ·
  [可运行构建](docs/可运行构建.md) · [运行指南](docs/运行指南.md)
- [许可与贡献](docs/许可与贡献.md) · [完整文档目录](docs/)

> 2026-12-24 清理后：早期设计过程稿、旧 UI 迭代截图、概念图和源 PSD 已归档到仓库之外，不随仓库公开。

## 许可证

本项目以 **PolyForm Noncommercial License 1.0.0** 发布：**source-available，非商业使用**。
这不是 OSI 认证的开源许可证；禁止商业使用，商业授权需另行联系作者。
完整条款与 Required Notice 见 [LICENSE](LICENSE)，版权与贡献说明见
[docs/许可与贡献.md](docs/许可与贡献.md)。
