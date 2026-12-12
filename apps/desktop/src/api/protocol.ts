/**
 * 协议运行时对外入口（T-S2 拆分后只做 re-export）。
 *
 * 类型与运行时 schema 描述来自生成的 `protocolTypes.ts`（勿手改）；帧解码/校验在
 * `./protocol/decode.ts`，类型守卫在 `./protocol/guards.ts`，C→S 构造在
 * `./protocol/encode.ts`。导出名与拆分前一致。
 */
export * from "./protocolTypes";
export type { ParseResult, ProtocolParseCode, ProtocolParseError } from "./protocol/decode";
export { parseIncoming, parseIncomingJson, parseMessage, parseOutgoing } from "./protocol/decode";
export {
  assertNever,
  isClientMessageType,
  isMessageType,
  isServerMessageType,
} from "./protocol/guards";
export { sendMessage } from "./protocol/encode";
