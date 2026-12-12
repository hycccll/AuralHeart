/**
 * core 的 WebSocket 客户端（T1-3）。
 *
 * 线上契约（以 `protocol/schema.json` + WS 服务端实现为准）：
 *
 * - **单连接**：只连 `ws://<core-host>:<port>/ws`（`sessionWsUrl()`），没有
 *   `/ws/session?sessionId=` 这条路径。P0 单会话，会话由首条 `session.open`
 *   （`characterId` + `contextWindowTokens`）在连接上建立。
 * - **握手无 ack**：§8 没有 `session.opened`，服务端握手成功不回消息；因此
 *   `onOpen` 在 `session.open` 发出后立即回调，后续收到 `error` 才算握手失败。
 * - **传输帧**：WS 服务端会在信封顶层附加 `traceId`（不属于 schema），并发送
 *   §8 之外的 `{"type":"ping"}`。本客户端解析前先摘掉 `traceId`，收到 `ping`
 *   回 `pong`（回带同一 traceId），否则 60s 后被服务端按静默断开。
 * - **流式**：`chat.delta` 按到达顺序累积到同一 `turnId`；`chat.done` 收尾并
 *   清空累积；`chat.cancel` 后本地立即停止累积，服务端的 `error(cancelled)`
 *   只作为非致命的“已取消”状态上报（`severity: "info"`）。
 * - **重连**：非手动断开后指数退避（初始约 400ms、上限 10s、±20% 抖动），
 *   重连成功后自动重发 `session.open`；断开瞬间未完成的 turn 逐个通过
 *   `onInterrupted` 上报，不静默丢消息。手动 `close()` 不触发重连。
 *
 * 本文件只做连接与协议编解码，不含 React / store 状态；UI 侧在 T1-4 接入。
 */
import { sessionWsUrl } from "./client";
import {
  assertNever,
  parseIncoming,
  sendMessage,
  type ChatDeltaPayload,
  type ChatDonePayload,
  type ClientMessageType,
  type ClientPayloadOfType,
  type EmotionUpdatePayload,
  type ErrorCode,
  type ErrorPayload,
  type ServerMessage,
  type ToolStatusPayload,
} from "./protocol";

/** `WebSocket.OPEN`；不直接引用 DOM 常量，便于测试注入假实现。 */
const WS_OPEN = 1;

/** WS 服务端的传输心跳帧类型（§8 之外，只用于连接保活）。 */
const TRANSPORT_PING = "ping";
const TRANSPORT_PONG = "pong";

/**
 * 客户端只需要的最小 WebSocket 面。
 * 测试用可注入的假实现替换真实 `WebSocket`，因此不依赖 DOM 的 `MessageEvent` 等类型。
 */
export interface WsSocketLike {
  readonly readyState: number;
  send(data: string): void;
  close(code?: number, reason?: string): void;
  onopen: ((event: unknown) => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null;
  onerror: ((event: unknown) => void) | null;
}

/** 建立一条连接；测试注入假工厂，生产默认用浏览器 `WebSocket`。 */
export type WsSocketFactory = (url: string) => WsSocketLike;

// DOM 的 `WebSocket` 回调参数比上面的最小面更具体；只在这一处做一次收窄断言。
const browserSocketFactory: WsSocketFactory = (url) =>
  new WebSocket(url) as unknown as WsSocketLike;

/** 退避参数：延时 = clamp(base · 2^(attempt-1)) × (1 ± jitterRatio)。 */
export interface ReconnectPolicy {
  baseDelayMs: number;
  maxDelayMs: number;
  jitterRatio: number;
}

export const DEFAULT_RECONNECT_POLICY: ReconnectPolicy = Object.freeze({
  baseDelayMs: 400,
  maxDelayMs: 10_000,
  jitterRatio: 0.2,
});

/**
 * 第 `attempt` 次重连前的等待时间（纯函数，便于单测）。
 * `random` 返回 [0,1)；0.5 表示不加抖动。
 */
export function computeReconnectDelay(
  attempt: number,
  policy: ReconnectPolicy = DEFAULT_RECONNECT_POLICY,
  random: () => number = Math.random,
): number {
  if (!Number.isFinite(attempt) || attempt < 1) {
    return policy.baseDelayMs;
  }
  const nominal = Math.min(policy.maxDelayMs, policy.baseDelayMs * 2 ** (attempt - 1));
  const jitter = 1 + (random() * 2 - 1) * policy.jitterRatio;
  return Math.max(1, Math.min(policy.maxDelayMs, Math.round(nominal * jitter)));
}

/** 连接状态机；`reconnecting` 期间可调用 `close()` 放弃重连。 */
export type WsPhase = "idle" | "connecting" | "open" | "reconnecting" | "closed";

/** 协议错误码 + 客户端本地状态码。 */
export type WsErrorCode = ErrorCode | "connection_lost" | "not_connected";

export type WsErrorSeverity = "info" | "warning" | "error";

/** 交给 UI 的可读错误：`label` 由协议 code 映射，`fatal` 表示本轮无法继续。 */
export interface WsErrorEvent {
  code: WsErrorCode;
  label: string;
  /** 服务端/本地的原始说明，保留用于排查 */
  message: string;
  retryable: boolean;
  severity: WsErrorSeverity;
  fatal: boolean;
}

export interface WsOpenEvent {
  /** 本次是否由自动重连建立 */
  reconnected: boolean;
  /** 重连成功时是第几次尝试；首次连接为 0 */
  attempt: number;
}

export interface WsCloseEvent {
  code: number;
  reason: string;
  /** 是否由本地 `close()` 主动关闭 */
  manual: boolean;
  /** 是否会自动重连（手动关闭一律 false） */
  willReconnect: boolean;
}

export interface WsDeltaEvent {
  turnId: string;
  /** 本帧增量 */
  chunk: string;
  /** 该 turn 到本帧为止的累积文本 */
  text: string;
}

export interface WsDoneEvent {
  turnId: string;
  messageId: string;
  toolCalls: Record<string, unknown>[];
  /** 本轮累积文本（取消后不会再有 done） */
  text: string;
  /** 上游 finish_reason（stop/length/…）；后端未提供时为 null */
  finishReason: string | null;
}

export interface WsToolStatusEvent {
  turnId: string;
  tool: string;
  state: string;
}

export interface WsInterruptedEvent {
  turnId: string;
  /** 已收到的累积文本 */
  text: string;
  reason: "disconnected" | "closed";
  /** 触发中断的 WS close code（主动关闭为 1000） */
  closeCode: number;
}

/** 流式与连接生命周期回调；未提供的回调会被安全跳过。 */
export interface ChatWsHandlers {
  onOpen?: (event: WsOpenEvent) => void;
  onClose?: (event: WsCloseEvent) => void;
  onDelta?: (event: WsDeltaEvent) => void;
  onDone?: (event: WsDoneEvent) => void;
  onToolStatus?: (event: WsToolStatusEvent) => void;
  onEmotion?: (event: EmotionUpdatePayload) => void;
  onInterrupted?: (event: WsInterruptedEvent) => void;
  onError?: (event: WsErrorEvent) => void;
  /** 所有通过校验的 S→C 消息（含 memory.debug/world.snapshot/action.start，供后续任务复用） */
  onMessage?: (message: ServerMessage) => void;
}

export interface ChatWsClientOptions {
  characterId: string;
  contextWindowTokens: number;
  /** 默认 `sessionWsUrl()`；测试可显式传假地址 */
  url?: string;
  /** 默认浏览器 WebSocket；测试注入假实现 */
  factory?: WsSocketFactory;
  reconnect?: Partial<ReconnectPolicy>;
  /** 抖动随机源；测试固定为 0.5 可得到确定延时 */
  random?: () => number;
  handlers?: ChatWsHandlers;
}

interface TurnState {
  text: string;
  cancelled: boolean;
}

const ERROR_META: Record<WsErrorCode, { label: string; severity: WsErrorSeverity }> = {
  protocol_error: { label: "协议错误：消息格式不符合 schema", severity: "error" },
  unknown_message: { label: "未知消息：服务端不支持该消息类型", severity: "error" },
  model_unavailable: { label: "模型不可用：可稍后重试", severity: "warning" },
  tool_timeout: { label: "工具超时：本轮回复可能不完整", severity: "warning" },
  cancelled: { label: "已取消：本轮不再输出", severity: "info" },
  internal_error: { label: "服务端内部错误：请稍后重试", severity: "error" },
  not_found: { label: "目标不存在或已结束", severity: "error" },
  invalid_settings: { label: "设置值不合法", severity: "error" },
  storage_error: { label: "本地存储读写失败", severity: "error" },
  connection_lost: { label: "连接已断开：正在自动重连", severity: "warning" },
  not_connected: { label: "尚未连接 core：消息未发送", severity: "error" },
};

/** 把协议/本地错误码映射成可读状态；`cancelled` 一律非致命。 */
export function describeWsError(
  code: WsErrorCode,
  message: string,
  retryable: boolean,
): WsErrorEvent {
  const meta = ERROR_META[code];
  return {
    code,
    label: meta.label,
    message,
    retryable,
    severity: meta.severity,
    fatal: meta.severity === "error",
  };
}

/** 未连接时同步发送会抛这个错；避免调用方以为消息已经进入队列。 */
export class WsNotConnectedError extends Error {
  readonly code = "not_connected" as const;

  constructor() {
    super("WS 尚未连接，消息未发送");
    this.name = "WsNotConnectedError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * 单连接 WS 客户端。构造后需显式 `connect()`。
 *
 * 典型用法：
 * ```ts
 * const client = new ChatWsClient({
 *   characterId: "lingxin",
 *   contextWindowTokens: 8192,
 *   handlers: { onDelta: (e) => append(e.text), onDone: (e) => commit(e.messageId) },
 * });
 * client.connect();
 * client.sendChat("今天有点累。");
 * client.cancel(turnId); // turnId 来自首个 onDelta
 * ```
 */
export class ChatWsClient {
  private readonly url: string;
  private readonly characterId: string;
  private readonly contextWindowTokens: number;
  private readonly factory: WsSocketFactory;
  private readonly policy: ReconnectPolicy;
  private readonly random: () => number;
  private readonly handlers: ChatWsHandlers;

  private socket: WsSocketLike | null = null;
  private phaseValue: WsPhase = "idle";
  private reconnectAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private manualClose = false;
  /** 按 turnId 累积的文本；`cancelled` 后不再追加。 */
  private readonly turns = new Map<string, TurnState>();

  constructor(options: ChatWsClientOptions) {
    if (options.characterId.trim().length === 0) {
      throw new Error("characterId 不能为空白字符串");
    }
    if (!Number.isInteger(options.contextWindowTokens) || options.contextWindowTokens <= 0) {
      throw new Error("contextWindowTokens 必须是正整数");
    }
    this.characterId = options.characterId;
    this.contextWindowTokens = options.contextWindowTokens;
    this.url = options.url ?? sessionWsUrl();
    this.factory = options.factory ?? browserSocketFactory;
    this.policy = { ...DEFAULT_RECONNECT_POLICY, ...options.reconnect };
    this.random = options.random ?? Math.random;
    this.handlers = options.handlers ?? {};
  }

  get phase(): WsPhase {
    return this.phaseValue;
  }

  get isOpen(): boolean {
    return this.phaseValue === "open" && this.socket !== null;
  }

  /** 建立连接；已连接/连接中时幂等。手动关闭后再次调用可重新连接。 */
  connect(): void {
    if (this.phaseValue === "open" || this.phaseValue === "connecting") {
      return;
    }
    this.manualClose = false;
    this.clearReconnectTimer();
    this.reconnectAttempt = 0;
    this.openSocket();
  }

  /** 主动关闭：不触发重连，并把进行中的 turn 以 `reason: "closed"` 上报。 */
  close(code = 1000, reason = "client closed"): void {
    if (this.phaseValue === "closed") {
      return;
    }
    this.manualClose = true;
    this.clearReconnectTimer();
    const socket = this.socket;
    this.socket = null;
    this.phaseValue = "closed";

    this.interruptTurns("closed", code);

    if (socket !== null) {
      // 先摘回调，避免 close 事件再走一次 _handleClose 导致重复 onClose/重连。
      socket.onopen = null;
      socket.onmessage = null;
      socket.onclose = null;
      socket.onerror = null;
      try {
        socket.close(code, reason);
      } catch {
        // 已经断开：主动关闭视为幂等。
      }
    }

    this.handlers.onClose?.({ code, reason, manual: true, willReconnect: false });
  }

  /** 发送任意 C→S 协议消息；未连接时抛 `WsNotConnectedError`。 */
  send<T extends ClientMessageType>(type: T, payload: ClientPayloadOfType<T>): void {
    const socket = this.socket;
    if (this.phaseValue !== "open" || socket === null || socket.readyState !== WS_OPEN) {
      throw new WsNotConnectedError();
    }
    socket.send(JSON.stringify(sendMessage(type, payload)));
  }

  /** 发送聊天文本；滚动 `turnId` 以首个 `onDelta` 为准。 */
  sendChat(text: string, attachments?: Record<string, unknown>[] | null): void {
    const payload: ClientPayloadOfType<"chat.send"> = { text };
    if (attachments !== undefined) {
      payload.attachments = attachments;
    }
    this.send("chat.send", payload);
  }

  /**
   * 取消某回合：先本地标记（立即停止累积），再发 `chat.cancel`。
   * 即使发送失败，本地也不会再追加该 turn 的 delta。
   */
  cancel(turnId: string): void {
    const turn = this.turns.get(turnId) ?? { text: "", cancelled: false };
    turn.cancelled = true;
    this.turns.set(turnId, turn);
    this.send("chat.cancel", { turnId });
  }

  /** 播放完一个表现层动作后回执（§8 `action.done`）。 */
  actionDone(actionId: string): void {
    this.send("action.done", { actionId });
  }

  /** 当前累积文本；已结束时返回 undefined。供 UI 重连/取消后取已显示内容。 */
  getTurnText(turnId: string): string | undefined {
    return this.turns.get(turnId)?.text;
  }

  // ------------------------------------------------------------------
  // 连接生命周期
  // ------------------------------------------------------------------

  private openSocket(): void {
    this.clearReconnectTimer();
    this.phaseValue = "connecting";

    let socket: WsSocketLike;
    try {
      socket = this.factory(this.url);
    } catch (error) {
      this.phaseValue = "reconnecting";
      this.handlers.onError?.(
        describeWsError("connection_lost", `无法创建 WebSocket：${errorText(error)}`, true),
      );
      this.scheduleReconnect();
      return;
    }

    this.socket = socket;
    socket.onopen = () => this.handleOpen(socket);
    socket.onmessage = (event) => this.handleFrame(socket, event.data);
    socket.onclose = (event) => this.handleClose(socket, event);
    // 浏览器 onerror 之后必有 onclose，统一在 handleClose 里重连，避免重复上报。
  }

  private handleOpen(socket: WsSocketLike): void {
    if (socket !== this.socket) {
      return;
    }
    const attempt = this.reconnectAttempt;
    this.reconnectAttempt = 0;
    this.phaseValue = "open";

    try {
      // 每次（重）连成功都重发握手；服务端同一连接重复 open 幂等。
      this.send("session.open", {
        characterId: this.characterId,
        contextWindowTokens: this.contextWindowTokens,
      });
    } catch (error) {
      this.handlers.onError?.(
        describeWsError("not_connected", `session.open 发送失败：${errorText(error)}`, false),
      );
      try {
        socket.close(1011, "session.open failed");
      } catch {
        // 连接已坏，等 onclose 走重连。
      }
      return;
    }

    this.handlers.onOpen?.({ reconnected: attempt > 0, attempt });
  }

  private handleClose(
    socket: WsSocketLike,
    event: { code: number; reason: string; wasClean: boolean },
  ): void {
    if (socket !== this.socket) {
      return;
    }
    this.socket = null;
    const code = Number.isFinite(event.code) ? event.code : 1006;
    const reason = typeof event.reason === "string" ? event.reason : "";

    this.interruptTurns("disconnected", code);

    const willReconnect = !this.manualClose;
    this.phaseValue = willReconnect ? "reconnecting" : "closed";
    this.handlers.onClose?.({ code, reason, manual: this.manualClose, willReconnect });

    if (willReconnect) {
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect(): void {
    if (this.manualClose) {
      return;
    }
    this.reconnectAttempt += 1;
    const delay = computeReconnectDelay(this.reconnectAttempt, this.policy, this.random);
    this.phaseValue = "reconnecting";
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (this.manualClose) {
        return;
      }
      this.openSocket();
    }, delay);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  /** 断线/主动关闭时把所有未取消的 turn 逐个上报，然后清空累积。 */
  private interruptTurns(reason: WsInterruptedEvent["reason"], closeCode: number): void {
    for (const [turnId, turn] of this.turns) {
      if (turn.cancelled) {
        continue;
      }
      this.handlers.onInterrupted?.({ turnId, text: turn.text, reason, closeCode });
    }
    this.turns.clear();
  }

  // ------------------------------------------------------------------
  // 入站帧
  // ------------------------------------------------------------------

  private handleFrame(socket: WsSocketLike, data: unknown): void {
    if (socket !== this.socket) {
      return;
    }
    if (typeof data !== "string") {
      this.emitParseError("WS 帧不是文本，无法解析");
      return;
    }

    let frame: unknown;
    try {
      frame = JSON.parse(data);
    } catch {
      this.emitParseError("WS 帧不是合法 JSON");
      return;
    }

    if (isRecord(frame)) {
      const frameType = frame.type;
      if (frameType === TRANSPORT_PING) {
        this.replyPong(frame.traceId);
        return;
      }
      if (frameType === TRANSPORT_PONG) {
        return;
      }
      // traceId 是 WS 服务端的信封级传输元数据，不在 schema 内；解析前摘掉。
      delete frame.traceId;
    }

    const parsed = parseIncoming(frame);
    if (!parsed.ok) {
      this.handlers.onError?.(describeWsError(parsed.error.code, parsed.error.message, false));
      return;
    }
    this.dispatch(parsed.message);
  }

  private replyPong(traceId: unknown): void {
    const socket = this.socket;
    if (socket === null || socket.readyState !== WS_OPEN) {
      return;
    }
    const frame: { type: string; traceId?: string } = { type: TRANSPORT_PONG };
    if (typeof traceId === "string" && traceId.length > 0) {
      frame.traceId = traceId;
    }
    socket.send(JSON.stringify(frame));
  }

  private emitParseError(message: string): void {
    this.handlers.onError?.(describeWsError("protocol_error", message, false));
  }

  // ------------------------------------------------------------------
  // 按 type 分发
  // ------------------------------------------------------------------

  private dispatch(message: ServerMessage): void {
    this.handlers.onMessage?.(message);

    switch (message.type) {
      case "chat.delta":
        this.handleDelta(message.payload);
        break;
      case "chat.done":
        this.handleDone(message.payload);
        break;
      case "tool.status":
        this.handleToolStatus(message.payload);
        break;
      case "emotion.update":
        this.handlers.onEmotion?.(message.payload);
        break;
      case "error":
        this.handleServerError(message.payload);
        break;
      case "memory.debug":
      case "world.snapshot":
      case "action.start":
        // 已通过 onMessage 透传；具体消费由 T4-8 / T6-3 / T6-4 接入。
        break;
      default:
        // 新增 S→C 消息而没接分支时编译期报错。
        assertNever(message);
    }
  }

  private handleDelta(payload: ChatDeltaPayload): void {
    const turn = this.turns.get(payload.turnId) ?? { text: "", cancelled: false };
    if (turn.cancelled) {
      return;
    }
    turn.text += payload.text;
    this.turns.set(payload.turnId, turn);
    this.handlers.onDelta?.({
      turnId: payload.turnId,
      chunk: payload.text,
      text: turn.text,
    });
  }

  private handleDone(payload: ChatDonePayload): void {
    const turn = this.turns.get(payload.turnId);
    this.turns.delete(payload.turnId);
    if (turn?.cancelled) {
      // 取消后服务端可能仍有一帧 done 在途（WS 服务端约定取消后不发 done）；静默丢弃。
      return;
    }
    this.handlers.onDone?.({
      turnId: payload.turnId,
      messageId: payload.messageId,
      toolCalls: payload.toolCalls,
      text: turn?.text ?? "",
      finishReason: payload.finishReason ?? null,
    });
  }

  private handleToolStatus(payload: ToolStatusPayload): void {
    this.handlers.onToolStatus?.({
      turnId: payload.turnId,
      tool: payload.tool,
      state: payload.state,
    });
  }

  private handleServerError(payload: ErrorPayload): void {
    // cancelled 的 severity 是 info / fatal=false：取消不是致命错误。
    this.handlers.onError?.(describeWsError(payload.code, payload.message, payload.retryable));
  }
}
