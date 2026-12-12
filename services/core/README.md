# services/core — 聆心核心服务（Python sidecar）

FastAPI + WebSocket 的本地核心服务，对应《聆心-开发-v1.md》§3 的 `services/core/`。

- T0-3：`GET /healthz` 健康检查、最小 WS 脚手架。
- T1-2：`WS /ws` 协议服务端（连接/握手/心跳/按 type 分发/错误码/traceId/断线重连）；
  业务链路已接入真实模型（T2-6）：`chat.send` 读 settings → `ModelProvider.stream()` → `chat.delta`（只推 content）→ `chat.done`；意图分类仍是最小规则（P0）。

## 环境要求

- [uv](https://docs.astral.sh/uv/)（本机验证版本 0.12.5）
- Python ≥ 3.11（`requires-python = ">=3.11"`，uv 会自动选择/下载解释器）

## 常用命令（均在 `services/core/` 下执行）

```sh
uv sync                 # 创建 .venv 并安装依赖（含 dev 组）
uv run pytest -q        # 运行测试
uv run ruff check .     # lint
uv run ruff format --check .
uv run mypy .
uv run uvicorn app.main:app --host 127.0.0.1 --port 8787   # 手动启动服务
```

开发期通常不需要手动起后端：Tauri 桌面壳会在窗口启动时用
`uv run uvicorn app.main:app --host 127.0.0.1 --port 8787` 拉起 sidecar，
轮询 `/healthz`，关窗时终止整棵进程树（见 `apps/desktop/README.md` T0-4 一节）。
端口固定在 `apps/desktop/src-tauri/sidecar.config.json`（默认 8787），
可用 `LIAOXIN_CORE_PORT` 覆盖。

## WS 协议服务端（T1-2）

入口：`ws://127.0.0.1:8787/ws`。传输/会话逻辑在 `session/`，协议模型仍以
`protocol/`（T1-1a）为唯一 schema 来源；本任务未改模型。

### 信封与 traceId

每条消息是 `{"type": ..., "payload": {...}}`；服务端在所有响应/错误上附加
**信封级** `traceId`（不放进 payload，也不改 pydantic 模型）：

```json
{ "type": "chat.delta", "payload": {"turnId": "turn-...", "text": "我在"}, "traceId": "..." }
```

- 每条入站消息分配 traceId；客户端自带合法 traceId 时沿用，否则服务端生成。
- 同一 turn 的 `chat.delta` / `chat.done` 共用该 `chat.send` 的 traceId。
- 服务端日志每条关键事件都带 `connectionId` / `traceId`；不打印消息正文等敏感内容。
- traceId 规则：非空字符串、≤128 字符；非法值回 `protocol_error`。

### 握手

- 连接后第一条业务消息必须是 `session.open`（`characterId` + `contextWindowTokens`）。
- 校验：characterId 去空白后非空且 ≤128 字符；contextWindowTokens 在
  1024–2,000,000 之间（schema 只约束非空/>0，这里补运行边界）。
- 成功只记录连接级会话，**不回成功 ack**（§8 无 `session.opened`，见
  `docs/协议消息说明.md` §6-4）；客户端以“未收到 `error`”为成功。
- 同一连接重复 open：同角色幂等（可更新预算），换角色回 `protocol_error`。
- 未握手就发 `chat.send` / `chat.cancel` → `protocol_error`。

### 分发与已实现消息

按 `type` 查 `HandlerRegistry`；`session.open` / `chat.send` / `chat.cancel` 已注册。

- `chat.send`：读 settings 的 `model_config()` → `ModelProvider.stream()`，把模型输出（已剥离 feeling/丢弃 reasoning）按片推 `chat.delta`，
  最后回 `chat.done`（带 `finishReason`，`toolCalls` 由工具循环决定）；上游错误映射为可读 `error`。
- `chat.cancel`：中断对应 turn 的流，回 `error(code=cancelled)`，**不再发 `chat.done`**；
  取消不存在的 turn → `not_found`。
- 协议中已定义、但本任务未注册 handler 的类型（`action.done`、`memory.*`、`settings.*`）
  → `unknown_message` + “服务端尚未实现消息类型 …”；由 T4-8/T7-2a 等任务注册。
- 扩展方式：`app.state.handler_registry.register("memory.list", handler)`，handler 签名
  `async def handler(ctx: MessageContext, message: BaseModel) -> None`；业务异常抛
  `SessionError(code, message, retryable=...)`。

### 错误码

`error.payload = {code, message, retryable}`，覆盖：

| 场景 | code | retryable |
|---|---|---|
| JSON/信封/payload 校验失败、未握手、握手参数越界 | `protocol_error` | false |
| type 不在协议清单 / 已定义但未实现 | `unknown_message` | false |
| 取消不存在的 turn | `not_found` | false |
| 回合被取消 | `cancelled` | false |
| handler 未捕获异常 | `internal_error` | false |

内部异常只回通用文案，traceback 只进本地日志（`logger.exception`），不泄漏给客户端。

### 心跳与静默断开

- 应用层心跳帧（§8 之外的传输帧）：`{"type":"ping","traceId":...}` /
  `{"type":"pong","traceId":...}`；客户端 ping 服务端回 pong，回带同一 traceId。
- 服务端默认每 20s 发一次 ping；任意入站帧（含 pong、业务消息）都刷新活跃时间。
- 超过 60s 无任何入站帧 → 服务端 `close(1001)`；客户端重连后需重新 `session.open`。
- 参数在 `session.ws.ServerConfig`，测试可注入更小的值；WebSocket 协议级 ping/pong
  由 uvicorn 处理，这里是前端可观测的应用层心跳。

### 断线重连与清理

客户端断开、静默超时、连接异常都走统一清理：取消心跳任务与所有进行中的 turn、
清空会话/任务集合；重连是全新连接，需要重新握手。服务端不保留跨连接状态。

## 测试与验收

```sh
uv run pytest -q                       # 全量
uv run pytest -q tests/test_ws.py      # WS 用例（16 个）
```

`tests/test_ws.py` 用 FastAPI TestClient 覆盖：握手成功/失败、未知 type、非法 payload、
未握手、chat.send 流式输出（测试注入假 provider）、chat.cancel 中断、取消不存在 turn、内部异常脱敏、
traceId 生成/回带、client ping/pong、服务端心跳、静默 1001、重连再握手。

## 已知边界（T1-2 决策）

- `protocol/schema.json` 不含 traceId 与心跳帧，这是 T1-1a 的既定边界；T1-3 已把
  前端客户端对齐到单连接 `/ws`（`apps/desktop/src/api/client.ts` + `wsClient.ts`），
  没有 `/ws/session?sessionId=` 之类遗留路径。
- 握手无成功 ack、`chat.send` 无 turn ack 是 §8 缺口的既定处理（traceId 不能替代 ack）；
  若 T1-3/T1-4 需要 `session.opened` / `chat.accepted`，应走协议变更流程同步 schema。
- `chat.done.messageId` 复用为 messages 表里 assistant 行的主键（B7 起落库）。

## 说明

- 依赖与版本由 `pyproject.toml` + `uv.lock` 管理；包版本单一来源为 `app/__init__.py` 的 `__version__`。
- `.venv/`、`__pycache__/` 不入库（根 `.gitignore` 已覆盖）。
