# 聆心桌面端（apps/desktop）

T0-2 落地的前端脚手架：Tauri 2 桌面壳 + React 18 界面。
P0 阶段 Rust 只负责窗口与 sidecar 生命周期，业务逻辑在 `services/core`（Python）。

## 技术栈与版本

| 项 | 版本（本仓库锁定） |
|---|---|
| Tauri | 2（crate `tauri` 2.x，CLI `@tauri-apps/cli` 2.13.0） |
| React | 18.3.1（react-dom 同级） |
| TypeScript | 5.6.3（`strict`、`noUnusedLocals`） |
| 构建 | Vite 6.4.6 + `@vitejs/plugin-react` 4.7.0 |
| 状态管理 | zustand 5.1.0 |
| 样式 | **Tailwind CSS 3.4.19**（PostCSS 8 + autoprefixer；未引入其它 UI 组件库） |
| Lint | ESLint 9.39.5（flat config）+ typescript-eslint 8 |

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
src/api/         core 的 HTTP/WS 客户端骨架（client：/healthz、WS 地址）
src/styles/      样式与 Tailwind 入口（index.css）
src-tauri/       Tauri 2 Rust 壳（窗口 + 后续 sidecar）
```

## 常用命令

```bash
npm install          # 安装依赖
npm run dev          # 只起 Vite（127.0.0.1:1420）
npm run typecheck    # tsc --noEmit
npm run lint         # eslint .
npm run build        # typecheck + vite build（产物 dist/）
npm run tauri dev    # 起桌面窗口（热更新）
npm run tauri build  # 出安装包（T8-1 再完善）
```

前置条件：Node 18+、Rust stable（`rustup default stable`）、MSVC Build Tools、WebView2 Runtime（Win11 自带）。

## 与其它任务的关系

- `src/api/client.ts` 默认访问 `http://127.0.0.1:8787`，可用 `VITE_CORE_BASE_URL` 覆盖；core 服务由 T0-3 落地，未启动时首页「探测 /healthz」显示未连接属预期。
- `src-tauri/capabilities/default.json` 当前只开放 `core:default`，需要新权限时按最小必要增补。
- 图标由 `src-tauri/app-icon.png` 生成：`npx tauri icon src-tauri/app-icon.png`。

## 占位说明

首页标题「聆心」+ 一句占位文案；情绪与「打招呼」次数由 zustand store 驱动（点按钮会改情绪与计数，立绘表情随之切换），用来验证 Tailwind 与状态管理都已接通。素材、真实对话与场景渲染在后续任务替换。
