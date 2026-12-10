# 聆心 · 前端 WS 客户端说明（T1-3）

> 状态：T1-3 产出。
> 代码：`apps/desktop/src/api/wsClient.ts`；测试：`apps/desktop/src/api/wsClient.test.ts`。
> 协议唯一事实来源仍是 `protocol/schema.json`，本文只说明客户端如何用它。

## 1. 连接方式

- 地址：`sessionWsUrl()`，即 `coreBaseUrl()` 把 `http(s)` 换成 `ws(s)` 后拼 `/ws`。
  **只有单连接 `/ws`**，没有 `/ws/session?sessionId=`；P0 单会话，连接即会话。
- 构造 `ChatWsClient` 后显式 `connect()`；连接建立后自动发送首帧：

  ```json
  { "type": "session.open", "payload": { "characterId": "lingxin", "contextWindowTokens": 8192 } }
  ```

- §8 没有 `session.opened` 成功 ack。客户端把 `session.open` 发出即视为连接可用，
  `onOpen` 立即回调；服务端若拒绝会回 `error`，此时走 `onError` 而不是断开重连。
- 服务端同一连接重复 `session.open` 幂等；重连后客户端会自动重发握手。

## 2. 线上帧与解析

- 业务消息信封为 `{ "type", "payload" }`，用 `protocol.ts` 的 `parseIncoming()` 校验，
  收发都复用 T1-1b 的类型安全入口（`sendMessage` / `parseIncoming`），不手写第二套字段。
- T1-2 在信封顶层附加 `traceId`（传输元数据，不在 schema 内）；客户端解析前把它摘掉，
  否则会触发 schema 的 `additionalProperties: false`。
- T1-2 还会发 §8 之外的传输心跳 `{"type":"ping","traceId":...}`；客户端回
  `{"type":"pong","traceId":...}`（同一 traceId），收到 `pong` 忽略。没有这层回应，
  服务端会在静默超时（默认 60s）后断开。
- 非法 JSON、非文本帧、schema 校验失败只通过 `onError` 上报，不断开连接。
- 客户端发送消息时未连接会同步抛 `WsNotConnectedError`，不静默排队；离线发送的
  队列/续传不在 P0 范围。

## 3. 回调

| 回调 | 时机 | 关键字段 |
|---|---|---|
| `onOpen` | 连接建立且 `session.open` 已发出 | `reconnected`、`attempt` |
| `onClose` | 连接关闭（手动或断线） | `code`、`reason`、`manual`、`willReconnect` |
| `onDelta` | 每个 `chat.delta` | `turnId`、`chunk`（本帧）、`text`（累积） |
| `onDone` | `chat.done` | `turnId`、`messageId`、`toolCalls`、`text` |
| `onToolStatus` | `tool.status` | `turnId`、`tool`、`state` |
| `onEmotion` | `emotion.update` | `state`、`feeling`（原载荷） |
| `onInterrupted` | 断线/手动关闭时仍有进行中的 turn | `turnId`、`text`、`reason`、`closeCode` |
| `onError` | 协议/服务端错误、非法帧、连接失败 | `code`、`label`、`message`、`retryable`、`severity`、`fatal` |
| `onMessage` | 所有通过校验的 S→C 消息 | 原 `ServerMessage`（给后续 memory/world/action 任务复用） |

同一 `turnId` 的 delta 按到达顺序追加到 `turns` 表，`onDelta.text` 是拼好的累积值；
`chat.done` 收尾后清空该 turn，`getTurnText(turnId)` 返回 `undefined`。

## 4. 取消

- `cancel(turnId)` 先在本地把该 turn 标记为 cancelled（立即停止追加），再发
  `chat.cancel`；即使发送失败，本地也不会继续增长。
- 取消后仍在途的 `chat.delta` 被丢弃；在途的 `chat.done` 也静默丢弃（T1-2 约定
  取消后不再发 done）。
- 服务端回 `error(code="cancelled")` 时通过 `onError` 上报，但映射为
  `severity: "info"`、`fatal: false`，不作为致命错误处理。
- `turnId` 由服务端生成，客户端要等首个 `chat.delta`（或 `chat.done`）才知道；
  首个 delta 前就失败/断线时无法定位该 turn，这是当前协议的已知缺口。

## 5. 自动重连

状态机：`idle → connecting → open → reconnecting → connecting → …`，主动
`close()` 后为 `closed`。

- 非手动断线（`onclose`）后：把所有未取消的进行中 turn 逐个 `onInterrupted`
  上报，清空累积，进入 `reconnecting`，按指数退避重连。
- 延时公式：`min(maxDelayMs, baseDelayMs · 2^(attempt-1)) × (1 ± jitterRatio)`，
  四舍五入并再次钳到 `maxDelayMs`。默认 `baseDelayMs=400`、`maxDelayMs=10000`、
  `jitterRatio=0.2`，首次等待落在 320–480ms（满足 300–500ms 要求），上限 10s。
- 重连成功：自动重发 `session.open`，尝试次数归零，`onOpen({ reconnected: true })`。
- 重连失败（连接又断）：继续下一轮退避，不放弃。
- 手动 `close()`：取消待执行的重连定时器、摘掉 socket 回调、上报
  `onClose({ manual: true, willReconnect: false })` 与进行中 turn 的
  `onInterrupted(reason: "closed")`；之后调用 `connect()` 可重新开始。

## 6. 错误码映射

| code | label（可读状态） | severity | fatal |
|---|---|---|---|
| `protocol_error` | 协议错误：消息格式不符合 schema | error | 是 |
| `unknown_message` | 未知消息：服务端不支持该消息类型 | error | 是 |
| `model_unavailable` | 模型不可用：可稍后重试 | warning | 否 |
| `tool_timeout` | 工具超时：本轮回复可能不完整 | warning | 否 |
| `cancelled` | 已取消：本轮不再输出 | info | 否 |
| `internal_error` | 服务端内部错误：请稍后重试 | error | 是 |
| `not_found` | 目标不存在或已结束 | error | 是 |
| `invalid_settings` | 设置值不合法 | error | 是 |
| `storage_error` | 本地存储读写失败 | error | 是 |
| `connection_lost` | 连接已断开：正在自动重连 | warning | 否 |
| `not_connected` | 尚未连接 core：消息未发送 | error | 是 |

`retryable` 直接采用服务端 `error.payload.retryable`（文档 §7 说明不能只按 code 推断）；
`fatal` 由 severity 推导，`cancelled` 永远非致命。

## 7. 测试：不连真服务覆盖重连

`wsClient.test.ts` 用一个 `FakeSocket implements WsSocketLike` 的假实现替代浏览器
`WebSocket`，通过构造参数 `factory: (url) => new FakeSocket(url)` 注入：

- 测试自己调用 `socket.open()` / `socket.receive(frame)` / `socket.serverClose(code)`
  驱动连接、业务帧与断线，不需要起 Python core，也不碰真实网络。
- 重连延时用 vitest `vi.useFakeTimers()` + `vi.advanceTimersByTime()` 精确推进；
  抖动随机源固定为 `() => 0.5`，因此等待时间确定（400/800/…）。
- `FakeSocket.instances` 记录每次新建的连接，用来断言“断线后没有立刻重连”
  “到点才建新连接”“手动 close 后 60s 内不再新建”。
- 覆盖用例：握手帧、delta 顺序拼接、done 收尾、tool/emotion 分派、传输 ping/pong、
  取消后不再累积与 cancelled 非致命、error code 映射、非法帧不打断连接、
  退避公式/抖动/上限、断线重连重握手与中断上报、手动 close 不重连。

跑法（在 `apps/desktop`）：`npm test`。

## 8. 未解决风险

- 首个 delta 前没有 `turnId`（`chat.send` 无 ack），此阶段断线只能报连接错误，
  无法通过 `onInterrupted` 定位具体 turn；需要协议层补 `chat.accepted` 或客户端 turnId。
- 重连只重发 `session.open`，不恢复服务端已中断的 turn（服务端断线会取消所有 turn）；
  用户需重发消息，P0 不实现续传。
- `error.payload` 没有 `turnId`，`cancelled` 错误只能按“最近一次本地取消”理解；
  多 turn 并发时无法精确归因。
- 没有离线发送队列：未连接时发送抛错，调用方需自行等待 `onOpen`。
- 传输心跳 `ping/pong` 是 T1-2 的私有帧，未写入 `protocol/schema.json`；若 T1-2
  后续改成 WS 协议级心跳，客户端需同步删除 `replyPong`。
