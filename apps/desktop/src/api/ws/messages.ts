/**
 * WS 帧编解码与消息分发（T-S2 从 wsClient.ts 拆出）。
 *
 * 负责「收到的一帧」如何解析、校验、按 type 分发；不碰连接生命周期。
 * 对外类型（事件、handlers、错误映射）也从这里导出，由 `../wsClient.ts` 统一
 * re-export，调用方 import 路径与导出名不变。
 */
import {
  assertNever,
  parseIncoming,
  type EmotionUpdatePayload,
  type ErrorCode,
  type ServerMessage,
} from "../protocol";

const TRANSPORT_PING = "ping";
const TRANSPORT_PONG = "pong";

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

/** 按 turnId 累积的文本；`cancelled` 后不再追加。 */
export interface TurnState {
  text: string;
  cancelled: boolean;
}

/** 分发一帧所需的连接侧状态。 */
export interface DispatchSink {
  handlers: ChatWsHandlers;
  turns: Map<string, TurnState>;
}

/** 断线/主动关闭时把所有未取消的 turn 逐个上报，然后清空累积。 */
export function interruptTurns(
  sink: DispatchSink,
  reason: WsInterruptedEvent["reason"],
  closeCode: number,
): void {
  for (const [turnId, turn] of sink.turns) {
    if (turn.cancelled) {
      continue;
    }
    sink.handlers.onInterrupted?.({ turnId, text: turn.text, reason, closeCode });
  }
  sink.turns.clear();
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

/** 异常 → 可读文本（不把异常对象直接拼进消息）。 */
export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 一帧的解析结果：心跳 / 非法帧 / 合法业务消息。 */
export type DecodedFrame =
  | { kind: "ping"; traceId?: string }
  | { kind: "pong" }
  | { kind: "message"; message: ServerMessage }
  | { kind: "error"; error: WsErrorEvent };

/**
 * 解析入站帧：非文本/非法 JSON/schema 校验失败都折成 `kind:"error"`；
 * 传输心跳 ping/pong 单独返回；业务帧先摘掉信封顶层 traceId 再校验。
 */
export function decodeFrame(data: unknown): DecodedFrame {
  if (typeof data !== "string") {
    return {
      kind: "error",
      error: describeWsError("protocol_error", "WS 帧不是文本，无法解析", false),
    };
  }

  let frame: unknown;
  try {
    frame = JSON.parse(data);
  } catch {
    return {
      kind: "error",
      error: describeWsError("protocol_error", "WS 帧不是合法 JSON", false),
    };
  }

  if (isRecord(frame)) {
    const frameType = frame.type;
    if (frameType === TRANSPORT_PING) {
      return {
        kind: "ping",
        traceId: typeof frame.traceId === "string" ? frame.traceId : undefined,
      };
    }
    if (frameType === TRANSPORT_PONG) {
      return { kind: "pong" };
    }
    // traceId 是 WS 服务端的信封级传输元数据，不在 schema 内；解析前摘掉。
    delete frame.traceId;
  }

  const parsed = parseIncoming(frame);
  if (!parsed.ok) {
    return {
      kind: "error",
      error: describeWsError(parsed.error.code, parsed.error.message, false),
    };
  }
  return { kind: "message", message: parsed.message };
}

/** 构造心跳 pong 帧（回带同一 traceId）；连接状态检查由调用方负责。 */
export function encodePong(traceId?: string): string {
  const frame: { type: string; traceId?: string } = { type: TRANSPORT_PONG };
  if (typeof traceId === "string" && traceId.length > 0) {
    frame.traceId = traceId;
  }
  return JSON.stringify(frame);
}

/** 按 `message.type` 分发到 handlers，并维护 turn 累积文本。 */
export function dispatchServerMessage(sink: DispatchSink, message: ServerMessage): void {
  const { handlers, turns } = sink;
  handlers.onMessage?.(message);

  switch (message.type) {
    case "chat.delta": {
      const payload = message.payload;
      const turn = turns.get(payload.turnId) ?? { text: "", cancelled: false };
      if (turn.cancelled) {
        return;
      }
      turn.text += payload.text;
      turns.set(payload.turnId, turn);
      handlers.onDelta?.({
        turnId: payload.turnId,
        chunk: payload.text,
        text: turn.text,
      });
      return;
    }
    case "chat.done": {
      const payload = message.payload;
      const turn = turns.get(payload.turnId);
      turns.delete(payload.turnId);
      if (turn?.cancelled) {
        // 取消后服务端可能仍有一帧 done 在途（WS 服务端约定取消后不发 done）；静默丢弃。
        return;
      }
      handlers.onDone?.({
        turnId: payload.turnId,
        messageId: payload.messageId,
        toolCalls: payload.toolCalls,
        text: turn?.text ?? "",
        finishReason: payload.finishReason ?? null,
      });
      return;
    }
    case "tool.status": {
      const payload = message.payload;
      handlers.onToolStatus?.({
        turnId: payload.turnId,
        tool: payload.tool,
        state: payload.state,
      });
      return;
    }
    case "emotion.update":
      handlers.onEmotion?.(message.payload);
      return;
    case "error": {
      const payload = message.payload;
      // cancelled 的 severity 是 info / fatal=false：取消不是致命错误。
      handlers.onError?.(describeWsError(payload.code, payload.message, payload.retryable));
      return;
    }
    case "memory.debug":
    case "world.snapshot":
    case "action.start":
      // 已通过 onMessage 透传；具体消费由 T4-8 / T6-3 / T6-4 接入。
      return;
    default:
      // 新增 S→C 消息而没接分支时编译期报错。
      assertNever(message);
  }
}
