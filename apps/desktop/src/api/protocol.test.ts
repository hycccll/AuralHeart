import { describe, expect, expectTypeOf, it } from "vitest";

import {
  assertNever,
  isClientMessageType,
  isMessageType,
  isServerMessageType,
  parseIncoming,
  parseIncomingJson,
  parseOutgoing,
  sendMessage,
  type ChatCancelPayload,
  type ChatAccepted,
  type ChatDelta,
  type ChatDeltaPayload,
  type ChatSend,
  type ChatSendPayload,
  type ClientMessage,
  type ClientMessageType,
  type MessageType,
  type ProtocolMessage,
  type ServerMessage,
  type ServerMessageType,
  CLIENT_TO_SERVER_TYPES,
  MESSAGE_TYPES,
  SERVER_TO_CLIENT_TYPES,
} from "./protocol";

/**
 * 判别联合的穷尽性 + 收窄测试：switch 覆盖 S→C 全部 8 条消息，
 * default 走 assertNever —— 生成的联合漏一条消息就会编译失败。
 */
function summarizeServerMessage(message: ServerMessage): string {
  switch (message.type) {
    case "chat.accepted":
      return `${message.payload.kind ?? "reply"}:${message.payload.userMessageIds.length}`;
    case "chat.delta": {
      expectTypeOf(message.payload).toEqualTypeOf<ChatDeltaPayload>();
      return message.payload.text;
    }
    case "chat.done":
      return message.payload.messageId;
    case "tool.status":
      return `${message.payload.tool}:${message.payload.state}`;
    case "emotion.update":
      return message.payload.state.moodLabel;
    case "memory.debug":
      return [...message.payload.injectedIds, ...message.payload.suppressedIds].join(",");
    case "world.snapshot":
      return String(Object.keys(message.payload).length);
    case "action.start":
      return message.payload.actionId;
    case "error":
      return message.payload.code;
    default:
      return assertNever(message);
  }
}

describe("protocol 类型：按 type 收窄", () => {
  it("S→C 消息按 type 收窄到对应 payload", () => {
    const delta: ChatDelta = {
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "今天有点累，陪我说说话。" },
    };
    expect(summarizeServerMessage(delta)).toBe("今天有点累，陪我说说话。");
    expect(
      summarizeServerMessage({
        type: "error",
        payload: { code: "cancelled", message: "已取消", retryable: false },
      }),
    ).toBe("cancelled");
    const accepted: ChatAccepted = {
      type: "chat.accepted",
      payload: { turnId: "turn-1", userMessageIds: ["u1", "u2"] },
    };
    expect(summarizeServerMessage(accepted)).toBe("reply:2");
  });

  it("判别联合覆盖 schema 清单的全部消息（漏生成会编译失败）", () => {
    expectTypeOf<ProtocolMessage["type"]>().toEqualTypeOf<MessageType>();
    expectTypeOf<ClientMessage["type"]>().toEqualTypeOf<ClientMessageType>();
    expectTypeOf<ServerMessage["type"]>().toEqualTypeOf<ServerMessageType>();
    expectTypeOf(sendMessage("chat.send", { text: "hi" })).toEqualTypeOf<ChatSend>();
  });

  it("payload 与 type 绑定：缺字段/多字段/类型不符在编译期被拒绝", () => {
    // @ts-expect-error chat.send 的 payload 必填 text
    const missingText: ChatSendPayload = { attachments: null };
    const extraField: ChatDeltaPayload = {
      turnId: "turn-1",
      messageId: "msg-1",
      index: 0,
      text: "x",
      // @ts-expect-error chat.delta 的 payload 不接受协议未定字段（additionalProperties=false）
      debug: true,
    };
    // @ts-expect-error chat.cancel 的 turnId 必须是 string
    const wrongTurnId: ChatCancelPayload = { turnId: 1 };
    expect(missingText).toEqual({ attachments: null });
    expect(extraField).toEqual({
      turnId: "turn-1",
      messageId: "msg-1",
      index: 0,
      text: "x",
      debug: true,
    });
    expect(wrongTurnId).toEqual({ turnId: 1 });
    // @ts-expect-error sendMessage 的载荷同样受 type 约束（缺少 text）
    sendMessage("chat.send", { attachments: null });
  });
});

describe("parseIncoming / parseOutgoing：运行时契约行为", () => {
  it("合法消息解析成功并保留判别字段", () => {
    const result = parseIncoming({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "在的" },
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.message.type).toBe("chat.delta");
    if (result.message.type !== "chat.delta") throw new Error("收窄失败");
    expect(result.message.payload.text).toBe("在的");
  });

  it("未知 type 返回 unknown_message 且路径指向 type", () => {
    const result = parseIncoming({ type: "session.list", payload: {} });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error.code).toBe("unknown_message");
    expect(result.error.path).toBe("type");
    expect(result.error.message).toContain("session.list");
  });

  it("缺 payload、缺必填字段返回 protocol_error 且带字段路径", () => {
    const missingPayload = parseIncoming({ type: "chat.delta" });
    expect(missingPayload.ok).toBe(false);
    if (missingPayload.ok) return;
    expect(missingPayload.error).toMatchObject({ code: "protocol_error", path: "payload" });

    const missingText = parseIncoming({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0 },
    });
    expect(missingText.ok).toBe(false);
    if (missingText.ok) return;
    expect(missingText.error.code).toBe("protocol_error");
    expect(missingText.error.path).toBe("payload.text");
    expect(missingText.error.message).toContain("缺失");
  });

  it("非对象输入与非法 JSON 返回 protocol_error", () => {
    expect(parseIncoming("chat.delta").ok).toBe(false);
    expect(parseIncoming(null).ok).toBe(false);
    const badJson = parseIncomingJson("{");
    expect(badJson.ok).toBe(false);
    if (badJson.ok) return;
    expect(badJson.error.code).toBe("protocol_error");
  });

  it("additionalProperties=false 时拒绝协议未定义字段", () => {
    const result = parseIncoming({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "x", debug: true },
    });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error.path).toBe("payload.debug");
  });

  it("透传载荷（additionalProperties=true）允许额外字段", () => {
    expect(
      parseIncoming({ type: "world.snapshot", payload: { time: "黄昏", location: "书桌" } }).ok,
    ).toBe(true);
  });

  it("嵌套对象、枚举与数值/长度约束按 schema 校验", () => {
    const missingFeelingField = parseIncoming({
      type: "emotion.update",
      payload: {
        state: { valence: 0.2, arousal: 0.3, energy: 0.4, closeness: 0.5, moodLabel: "平静" },
        feeling: { emotion: "安心", trust: 0.8, attachment: 0.7, security: 0.6 },
      },
    });
    expect(missingFeelingField.ok).toBe(false);
    if (missingFeelingField.ok) return;
    expect(missingFeelingField.error.path).toBe("payload.feeling.connection");

    const badErrorCode = parseIncoming({
      type: "error",
      payload: { code: "canceled", message: "拼写不在枚举内", retryable: false },
    });
    expect(badErrorCode.ok).toBe(false);
    if (badErrorCode.ok) return;
    expect(badErrorCode.error.path).toBe("payload.code");

    const emptyTurnId = parseOutgoing({ type: "chat.cancel", payload: { turnId: "" } });
    expect(emptyTurnId.ok).toBe(false);
    if (emptyTurnId.ok) return;
    expect(emptyTurnId.error.path).toBe("payload.turnId");

    const zeroBudget = parseOutgoing({
      type: "session.open",
      payload: { characterId: "character-1", contextWindowTokens: 0 },
    });
    expect(zeroBudget.ok).toBe(false);
    if (zeroBudget.ok) return;
    expect(zeroBudget.error.path).toBe("payload.contextWindowTokens");
  });

  it("chat.send.attachments 允许 null（可选字段）", () => {
    expect(
      parseOutgoing({ type: "chat.send", payload: { text: "你好", attachments: null } }).ok,
    ).toBe(true);
    expect(parseOutgoing({ type: "chat.send", payload: { text: "你好" } }).ok).toBe(true);
  });

  it("方向错误：C→S 消息按 S→C 解析被拒绝", () => {
    const result = parseIncoming({ type: "chat.send", payload: { text: "你好" } });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error.code).toBe("protocol_error");
    expect(result.error.message).toContain("方向错误");
    expect(
      parseOutgoing({
        type: "chat.delta",
        payload: { turnId: "t", messageId: "m", index: 0, text: "x" },
      }).ok,
    ).toBe(false);
  });
});

describe("sendMessage：类型安全的发送入口（纯函数）", () => {
  it("构造信封并省略 undefined 可选字段", () => {
    const message = sendMessage("chat.send", { text: "你好", attachments: undefined });
    expect(message).toEqual({ type: "chat.send", payload: { text: "你好" } });
  });

  it("透传载荷按 type 绑定，且能被 parseOutgoing 原样解析", () => {
    const message = sendMessage("memory.list", { limit: 20, cursor: "abc" });
    expect(message.payload).toEqual({ limit: 20, cursor: "abc" });
    expect(parseOutgoing(message)).toEqual({ ok: true, message });
  });

  it("往返一致：sendMessage → parseOutgoing", () => {
    const message = sendMessage("session.open", {
      characterId: "character-1",
      contextWindowTokens: 8192,
    });
    const parsed = parseOutgoing(message);
    expect(parsed.ok).toBe(true);
    if (!parsed.ok) return;
    expect(parsed.message).toEqual(message);
  });

  it("消息类型守卫与清单一致", () => {
    expect(MESSAGE_TYPES).toHaveLength(18);
    expect(CLIENT_TO_SERVER_TYPES).toHaveLength(9);
    expect(SERVER_TO_CLIENT_TYPES).toHaveLength(9);
    expect(isMessageType("chat.delta")).toBe(true);
    expect(isMessageType("session.list")).toBe(false);
    expect(isClientMessageType("chat.send")).toBe(true);
    expect(isClientMessageType("chat.delta")).toBe(false);
    expect(isServerMessageType("error")).toBe(true);
    expect(isServerMessageType("settings.get")).toBe(false);
  });
});
