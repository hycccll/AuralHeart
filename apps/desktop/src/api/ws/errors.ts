/**
 * WS 错误码 → 可读状态（T-S2 从 messages.ts 再拆出）。
 *
 * 只做协议/本地错误码到 UI 文案的映射，以及「未连接」错误类型；不碰帧解析。
 * 对外仍由 `../wsClient.ts` 统一 re-export，导出名与拆分前一致。
 */
import type { ErrorCode } from "../protocol";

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
