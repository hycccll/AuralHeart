/** C→S 消息构造（T-S2 从 protocol.ts 拆出）。 */
import type { ClientMessageOfType, ClientMessageType, ClientPayloadOfType } from "../protocolTypes";

function compactPayload<T extends object>(payload: T): T {
  const compacted: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    if (value !== undefined) compacted[key] = value;
  }
  return compacted as T;
}

/**
 * 构造 C→S 消息信封（纯函数，不发请求）。
 * type 与 payload 由编译器绑定：传错载荷字段会在编译期报错。
 * 值为 undefined 的可选字段会被省略，与后端「序列化时省略 null 可选字段」一致。
 */
export function sendMessage<T extends ClientMessageType>(
  type: T,
  payload: ClientPayloadOfType<T>,
): ClientMessageOfType<T> {
  // 编译器无法把泛型 T 与判别联合成员一一对应，此处在类型入口处收口一次（payload 已由参数类型约束）。
  return { type, payload: compactPayload(payload) } as unknown as ClientMessageOfType<T>;
}
