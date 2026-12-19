import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { sessionWsUrl } from "./client";
import {
  ChatWsClient,
  DEFAULT_RECONNECT_POLICY,
  WsNotConnectedError,
  computeReconnectDelay,
  type ChatWsHandlers,
  type WsCloseEvent,
  type WsDeltaEvent,
  type WsAcceptedEvent,
  type WsDoneEvent,
  type WsErrorEvent,
  type WsInterruptedEvent,
  type WsOpenEvent,
  type WsSocketLike,
} from "./wsClient";

/** 可注入的假 WebSocket：不连真服务，测试自己驱动 open/message/close。 */
class FakeSocket implements WsSocketLike {
  static instances: FakeSocket[] = [];

  readyState = 0;
  readonly sent: string[] = [];
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(readonly url: string) {
    FakeSocket.instances.push(this);
  }

  send(data: string): void {
    if (this.readyState !== 1) {
      throw new Error("FakeSocket: send before open");
    }
    this.sent.push(data);
  }

  close(code = 1000, reason = ""): void {
    if (this.readyState === 3) {
      return;
    }
    this.readyState = 3;
    this.onclose?.({ code, reason, wasClean: code === 1000 });
  }

  /** 模拟服务端接受连接。 */
  open(): void {
    this.readyState = 1;
    this.onopen?.({});
  }

  /** 模拟收到一帧业务/传输消息。 */
  receive(frame: unknown): void {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }

  /** 模拟收到非文本/非法帧。 */
  receiveRaw(data: unknown): void {
    this.onmessage?.({ data });
  }

  /** 模拟网络断开（非手动关闭）。 */
  serverClose(code = 1006, reason = "network down"): void {
    this.readyState = 3;
    this.onclose?.({ code, reason, wasClean: false });
  }

  lastSentJson(): unknown {
    const last = this.sent.at(-1);
    return last === undefined ? undefined : JSON.parse(last);
  }
}

function socketAt(index: number): FakeSocket {
  const socket = FakeSocket.instances[index];
  expect(socket).toBeDefined();
  return socket;
}

function makeClient(handlers: ChatWsHandlers = {}): ChatWsClient {
  return new ChatWsClient({
    characterId: "lingxin",
    contextWindowTokens: 8192,
    url: "ws://127.0.0.1:8787/ws",
    factory: (url) => new FakeSocket(url),
    handlers,
    // 固定 0.5 让抖动因子 = 1，退避延时确定（400/800/...）。
    random: () => 0.5,
  });
}

function connectAndOpen(client: ChatWsClient): FakeSocket {
  client.connect();
  const socket = socketAt(FakeSocket.instances.length - 1);
  socket.open();
  return socket;
}

beforeEach(() => {
  FakeSocket.instances = [];
});

afterEach(() => {
  vi.useRealTimers();
});

describe("WS 地址", () => {
  it("单连接 /ws，不再带 sessionId 查询串", () => {
    const url = sessionWsUrl();

    expect(url.endsWith("/ws")).toBe(true);
    expect(url).not.toContain("sessionId");
    expect(url).not.toContain("/ws/session");
  });
});

describe("握手与连接状态", () => {
  it("连接后自动发送 session.open 握手", () => {
    const opens: WsOpenEvent[] = [];
    const client = makeClient({ onOpen: (event) => opens.push(event) });

    client.connect();
    expect(client.phase).toBe("connecting");

    const socket = socketAt(0);
    expect(socket.url).toBe("ws://127.0.0.1:8787/ws");
    socket.open();

    expect(client.phase).toBe("open");
    expect(socket.sent).toHaveLength(1);
    expect(JSON.parse(socket.sent[0])).toEqual({
      type: "session.open",
      payload: { characterId: "lingxin", contextWindowTokens: 8192 },
    });
    expect(opens).toEqual([{ reconnected: false, attempt: 0 }]);
  });

  it("未连接时发送同步抛错，不静默排队", () => {
    const client = makeClient();

    expect(() => client.sendChat("在吗")).toThrow(WsNotConnectedError);
    expect(client.phase).toBe("idle");
  });
});

describe("流式回调", () => {
  it("chat.accepted 先回调批次；不同 messageId 的 delta 各自累计", () => {
    const accepted: WsAcceptedEvent[] = [];
    const deltas: WsDeltaEvent[] = [];
    const client = makeClient({
      onAccepted: (event) => accepted.push(event),
      onDelta: (event) => deltas.push(event),
    });
    const socket = connectAndOpen(client);

    socket.receive({
      type: "chat.accepted",
      payload: { turnId: "turn-1", userMessageIds: ["u-1", "u-2"] },
    });
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "第一句" },
    });
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-2", index: 1, text: "第二句" },
    });

    expect(accepted).toEqual([{ turnId: "turn-1", userMessageIds: ["u-1", "u-2"], kind: "reply" }]);
    expect(deltas.map((event) => [event.messageId, event.index, event.text])).toEqual([
      ["msg-1", 0, "第一句"],
      ["msg-2", 1, "第二句"],
    ]);
  });

  it("同一 turnId 的 delta 按到达顺序拼接", () => {
    const deltas: WsDeltaEvent[] = [];
    const client = makeClient({ onDelta: (event) => deltas.push(event) });
    const socket = connectAndOpen(client);

    // 服务端在信封顶层附 traceId（不在 schema 内），客户端必须先摘掉再解析。
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "你" },
      traceId: "t1",
    });
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "好" },
      traceId: "t2",
    });
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-2", messageId: "msg-2", index: 0, text: "啊" },
      traceId: "t3",
    });

    expect(deltas).toEqual([
      { turnId: "turn-1", messageId: "msg-1", index: 0, chunk: "你", text: "你" },
      { turnId: "turn-1", messageId: "msg-1", index: 0, chunk: "好", text: "你好" },
      { turnId: "turn-2", messageId: "msg-2", index: 0, chunk: "啊", text: "啊" },
    ]);
    expect(client.getTurnText("turn-1")).toBe("你好");
    expect(client.getTurnText("turn-2")).toBe("啊");
  });

  it("chat.done 收尾，带累积文本 / messageId / toolCalls / finishReason", () => {
    const dones: WsDoneEvent[] = [];
    const client = makeClient({ onDone: (event) => dones.push(event) });
    const socket = connectAndOpen(client);

    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "早" },
    });
    socket.receive({
      type: "chat.done",
      payload: {
        turnId: "turn-1",
        messageId: "msg-1",
        messageIds: ["msg-1"],
        toolCalls: [{ name: "memory.search" }],
      },
    });
    // 后端可能省略 finishReason（None 时省略），客户端归一为 null。
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-2", messageId: "msg-2", index: 0, text: "长" },
    });
    socket.receive({
      type: "chat.done",
      payload: {
        turnId: "turn-2",
        messageId: "msg-2",
        messageIds: ["msg-2"],
        toolCalls: [],
        finishReason: "length",
      },
    });

    expect(dones).toEqual([
      {
        turnId: "turn-1",
        messageId: "msg-1",
        messageIds: ["msg-1"],
        toolCalls: [{ name: "memory.search" }],
        text: "早",
        finishReason: null,
      },
      {
        turnId: "turn-2",
        messageId: "msg-2",
        messageIds: ["msg-2"],
        toolCalls: [],
        text: "长",
        finishReason: "length",
      },
    ]);
    expect(client.getTurnText("turn-1")).toBeUndefined();
    expect(client.getTurnText("turn-2")).toBeUndefined();
  });

  it("tool.status 与 emotion.update 按类型分派", () => {
    const tools: string[] = [];
    const emotions: string[] = [];
    const messages: string[] = [];
    const client = makeClient({
      onToolStatus: (event) => tools.push(`${event.turnId}:${event.tool}:${event.state}`),
      onEmotion: (payload) => emotions.push(payload.state.moodLabel),
      onMessage: (message) => messages.push(message.type),
    });
    const socket = connectAndOpen(client);

    socket.receive({
      type: "tool.status",
      payload: { turnId: "turn-1", tool: "memory.search", state: "running" },
    });
    socket.receive({
      type: "emotion.update",
      payload: {
        state: {
          valence: 0.4,
          arousal: 0.2,
          energy: 0.6,
          closeness: 0.3,
          moodLabel: "warm",
        },
        feeling: {
          emotion: "warm",
          trust: 0.5,
          attachment: 0.4,
          security: 0.6,
          connection: 0.5,
        },
      },
    });

    expect(tools).toEqual(["turn-1:memory.search:running"]);
    expect(emotions).toEqual(["warm"]);
    expect(messages).toEqual(["tool.status", "emotion.update"]);
  });

  it("传输 ping 回 pong，pong 不触发业务回调", () => {
    const deltas: WsDeltaEvent[] = [];
    const errors: WsErrorEvent[] = [];
    const client = makeClient({
      onDelta: (event) => deltas.push(event),
      onError: (event) => errors.push(event),
    });
    const socket = connectAndOpen(client);
    const sentAfterHandshake = socket.sent.length;

    socket.receive({ type: "ping", traceId: "trace-ping" });
    expect(socket.lastSentJson()).toEqual({ type: "pong", traceId: "trace-ping" });
    expect(socket.sent).toHaveLength(sentAfterHandshake + 1);

    socket.receive({ type: "pong", traceId: "trace-pong" });
    expect(socket.sent).toHaveLength(sentAfterHandshake + 1);
    expect(deltas).toEqual([]);
    expect(errors).toEqual([]);
  });
});

describe("取消", () => {
  it("cancel 发 chat.cancel，本地立即停止累积，cancelled 错误非致命", () => {
    const errors: WsErrorEvent[] = [];
    const dones: WsDoneEvent[] = [];
    const interrupted: WsInterruptedEvent[] = [];
    const deltas: WsDeltaEvent[] = [];
    const client = makeClient({
      onError: (event) => errors.push(event),
      onDone: (event) => dones.push(event),
      onInterrupted: (event) => interrupted.push(event),
      onDelta: (event) => deltas.push(event),
    });
    const socket = connectAndOpen(client);

    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "一" },
    });
    client.cancel("turn-1");

    expect(socket.lastSentJson()).toEqual({
      type: "chat.cancel",
      payload: { turnId: "turn-1" },
    });

    // 取消后仍在途的 delta：不再累积。
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "二" },
    });
    expect(client.getTurnText("turn-1")).toBe("一");
    expect(deltas.map((event) => event.text)).toEqual(["一"]);

    // 取消后仍在途的 done：不再收尾。
    socket.receive({
      type: "chat.done",
      payload: { turnId: "turn-1", messageId: "msg-1", messageIds: ["msg-1"], toolCalls: [] },
    });
    // 服务端对取消的确认：error(cancelled) 不是致命错误。
    socket.receive({
      type: "error",
      payload: { code: "cancelled", message: "回合 turn-1 已取消", retryable: false },
    });

    expect(client.getTurnText("turn-1")).toBeUndefined();
    expect(dones).toEqual([]);
    expect(interrupted).toEqual([]);
    expect(errors).toHaveLength(1);
    expect(errors[0]).toMatchObject({
      code: "cancelled",
      severity: "info",
      fatal: false,
      retryable: false,
    });
    expect(errors[0].label).toContain("取消");
  });
});

describe("错误映射", () => {
  it("按协议 error code 映射成可读状态（cancelled 非致命）", () => {
    const errors: WsErrorEvent[] = [];
    const client = makeClient({ onError: (event) => errors.push(event) });
    const socket = connectAndOpen(client);

    const cases = [
      ["protocol_error", "error", true],
      ["unknown_message", "error", true],
      ["model_unavailable", "warning", false],
      ["tool_timeout", "warning", false],
      ["cancelled", "info", false],
      ["internal_error", "error", true],
      ["not_found", "error", true],
      ["invalid_settings", "error", true],
      ["storage_error", "error", true],
    ] as const;

    for (const [code] of cases) {
      socket.receive({
        type: "error",
        payload: { code, message: `${code} 的可读说明`, retryable: false },
      });
    }

    expect(errors.map((event) => event.code)).toEqual(cases.map(([code]) => code));
    expect(errors.map((event) => event.severity)).toEqual(cases.map(([, severity]) => severity));
    expect(errors.map((event) => event.fatal)).toEqual(cases.map(([, , fatal]) => fatal));
    for (const [index, event] of errors.entries()) {
      expect(event.label.length).toBeGreaterThan(0);
      expect(event.message).toBe(`${cases[index][0]} 的可读说明`);
    }
  });

  it("非法帧只上报 protocol_error，不打断连接", () => {
    const errors: WsErrorEvent[] = [];
    const deltas: WsDeltaEvent[] = [];
    const client = makeClient({
      onError: (event) => errors.push(event),
      onDelta: (event) => deltas.push(event),
    });
    const socket = connectAndOpen(client);

    socket.receiveRaw("{不是 JSON");
    expect(errors).toHaveLength(1);
    expect(errors[0]).toMatchObject({ code: "protocol_error", severity: "error" });
    expect(client.phase).toBe("open");

    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "还在" },
    });
    expect(deltas).toEqual([
      { turnId: "turn-1", messageId: "msg-1", index: 0, chunk: "还在", text: "还在" },
    ]);
  });
});

describe("自动重连", () => {
  it("退避按指数增长、有上限和抖动", () => {
    expect(computeReconnectDelay(1, DEFAULT_RECONNECT_POLICY, () => 0.5)).toBe(400);
    expect(computeReconnectDelay(2, DEFAULT_RECONNECT_POLICY, () => 0.5)).toBe(800);
    expect(computeReconnectDelay(3, DEFAULT_RECONNECT_POLICY, () => 0.5)).toBe(1600);
    expect(computeReconnectDelay(99, DEFAULT_RECONNECT_POLICY, () => 1)).toBe(10_000);
    // 初始在 300–500ms 区间内抖动。
    expect(computeReconnectDelay(1, DEFAULT_RECONNECT_POLICY, () => 0)).toBe(320);
    expect(computeReconnectDelay(1, DEFAULT_RECONNECT_POLICY, () => 1)).toBe(480);
  });

  it("断线后指数退避重连并自动重发 session.open，进行中的 turn 上报中断", () => {
    vi.useFakeTimers();
    const closes: WsCloseEvent[] = [];
    const interrupted: WsInterruptedEvent[] = [];
    const opens: WsOpenEvent[] = [];
    const client = makeClient({
      onClose: (event) => closes.push(event),
      onInterrupted: (event) => interrupted.push(event),
      onOpen: (event) => opens.push(event),
    });

    const first = connectAndOpen(client);
    first.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "在" },
    });
    expect(opens).toEqual([{ reconnected: false, attempt: 0 }]);

    first.serverClose(1006, "network down");
    expect(closes).toEqual([
      { code: 1006, reason: "network down", manual: false, willReconnect: true },
    ]);
    expect(interrupted).toEqual([
      { turnId: "turn-1", text: "在", reason: "disconnected", closeCode: 1006 },
    ]);
    expect(client.phase).toBe("reconnecting");
    expect(FakeSocket.instances).toHaveLength(1);

    // 第 1 次尝试：400ms 后建新连接；这次连接失败（未 open 又被断开）。
    vi.advanceTimersByTime(399);
    expect(FakeSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.instances).toHaveLength(2);

    const second = socketAt(1);
    second.serverClose(1006, "still down");
    // 第 2 次尝试：800ms。
    vi.advanceTimersByTime(799);
    expect(FakeSocket.instances).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.instances).toHaveLength(3);

    const third = socketAt(2);
    third.open();
    expect(JSON.parse(third.sent[0])).toEqual({
      type: "session.open",
      payload: { characterId: "lingxin", contextWindowTokens: 8192 },
    });
    expect(opens.at(-1)).toEqual({ reconnected: true, attempt: 2 });
    expect(client.phase).toBe("open");

    // 重连成功后尝试次数归零：再断线时又从 400ms 开始。
    third.serverClose(1006, "network down again");
    vi.advanceTimersByTime(400);
    expect(FakeSocket.instances).toHaveLength(4);
  });

  it("手动 close 不触发重连，并上报进行中的 turn", () => {
    vi.useFakeTimers();
    const closes: WsCloseEvent[] = [];
    const interrupted: WsInterruptedEvent[] = [];
    const client = makeClient({
      onClose: (event) => closes.push(event),
      onInterrupted: (event) => interrupted.push(event),
    });

    const socket = connectAndOpen(client);
    socket.receive({
      type: "chat.delta",
      payload: { turnId: "turn-1", messageId: "msg-1", index: 0, text: "半" },
    });

    client.close();
    expect(client.phase).toBe("closed");
    expect(closes).toEqual([
      { code: 1000, reason: "client closed", manual: true, willReconnect: false },
    ]);
    expect(interrupted).toEqual([
      { turnId: "turn-1", text: "半", reason: "closed", closeCode: 1000 },
    ]);

    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.instances).toHaveLength(1);

    client.close();
    expect(closes).toHaveLength(1);
  });
});
