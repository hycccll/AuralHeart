/** 协议类型守卫与穷尽性检查（T-S2 从 protocol.ts 拆出）。 */
import {
  CLIENT_TO_SERVER_TYPES,
  MESSAGE_TYPES,
  SERVER_TO_CLIENT_TYPES,
  type ClientMessageType,
  type MessageType,
  type ServerMessageType,
} from "../protocolTypes";

const MESSAGE_TYPE_SET: ReadonlySet<string> = new Set(MESSAGE_TYPES);
const CLIENT_TYPE_SET: ReadonlySet<string> = new Set(CLIENT_TO_SERVER_TYPES);
const SERVER_TYPE_SET: ReadonlySet<string> = new Set(SERVER_TO_CLIENT_TYPES);

/** 是否为协议清单内的消息类型。 */
export function isMessageType(value: unknown): value is MessageType {
  return typeof value === "string" && MESSAGE_TYPE_SET.has(value);
}

/** 是否为 C→S 消息类型。 */
export function isClientMessageType(value: unknown): value is ClientMessageType {
  return typeof value === "string" && CLIENT_TYPE_SET.has(value);
}

/** 是否为 S→C 消息类型。 */
export function isServerMessageType(value: unknown): value is ServerMessageType {
  return typeof value === "string" && SERVER_TYPE_SET.has(value);
}

/** 判别联合的穷尽性检查：switch/if 漏掉分支时编译期报错。 */
export function assertNever(value: never): never {
  throw new Error(`未处理的消息类型：${JSON.stringify(value)}`);
}
