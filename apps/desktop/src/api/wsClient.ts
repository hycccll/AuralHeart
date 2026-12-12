/**
 * core 的 WebSocket 客户端（T1-3；T-S2 拆分后保留为对外入口）。
 *
 * 连接面/退避见 `./ws/connection.ts`，帧编解码与分发见 `./ws/messages.ts`；
 * 本文件只保留 `ChatWsClient` 类与对外导出，导出名与拆分前一致。
 */
import { sessionWsUrl } from "./client";
import { sendMessage, type ClientMessageType, type ClientPayloadOfType } from "./protocol";
import {
  browserSocketFactory,
  computeReconnectDelay,
  DEFAULT_RECONNECT_POLICY,
  WS_OPEN,
  type ChatWsClientOptions,
  type ReconnectPolicy,
  type WsPhase,
  type WsSocketFactory,
  type WsSocketLike,
} from "./ws/connection";
import {
  decodeFrame,
  describeWsError,
  dispatchServerMessage,
  encodePong,
  errorText,
  interruptTurns,
  WsNotConnectedError,
  type ChatWsHandlers,
  type DispatchSink,
  type TurnState,
} from "./ws/messages";

// 对外导出面与拆分前一致（调用方 import 路径不变）。
export { computeReconnectDelay, DEFAULT_RECONNECT_POLICY } from "./ws/connection";
export type {
  ChatWsClientOptions,
  ReconnectPolicy,
  WsPhase,
  WsSocketFactory,
  WsSocketLike,
} from "./ws/connection";
export { describeWsError, WsNotConnectedError } from "./ws/messages";
export type {
  ChatWsHandlers,
  WsCloseEvent,
  WsDeltaEvent,
  WsDoneEvent,
  WsErrorCode,
  WsErrorEvent,
  WsErrorSeverity,
  WsInterruptedEvent,
  WsOpenEvent,
  WsToolStatusEvent,
} from "./ws/messages";

/** 单连接 WS 客户端；构造后需显式 `connect()`，`turnId` 以首个 `onDelta` 为准。 */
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

  private get sink(): DispatchSink {
    return { handlers: this.handlers, turns: this.turns };
  }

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

    interruptTurns(this.sink, "closed", code);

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

    interruptTurns(this.sink, "disconnected", code);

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

  private handleFrame(socket: WsSocketLike, data: unknown): void {
    if (socket !== this.socket) {
      return;
    }
    const decoded = decodeFrame(data);
    switch (decoded.kind) {
      case "ping":
        this.replyPong(decoded.traceId);
        return;
      case "pong":
        return;
      case "error":
        this.handlers.onError?.(decoded.error);
        return;
      case "message":
        dispatchServerMessage(this.sink, decoded.message);
        return;
    }
  }

  private replyPong(traceId?: string): void {
    const socket = this.socket;
    if (socket === null || socket.readyState !== WS_OPEN) {
      return;
    }
    socket.send(encodePong(traceId));
  }
}
