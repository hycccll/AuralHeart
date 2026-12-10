/* global process */
/**
 * T1-4 端到端联调：用前端真实 WS 客户端（src/api/wsClient.ts）连接真实
 * FastAPI + WebSocket 服务（`scripts/e2e-chat.ps1` 用 `uv run uvicorn` 拉起）。
 *
 * 覆盖：
 * 1. `session.open` → `chat.send` → 多个 `chat.delta`（顺序、拼接）→ `chat.done`；
 * 2. `chat.send` 后立即 `chat.cancel`：流中断、`error(cancelled)`、之后无该 turn 的 delta/done；
 * 3. 失败路径：未 `session.open` 直接 `chat.send` → `protocol_error`；
 * 4. 失败路径：取消不存在的 turn → `error(not_found)`。
 *
 * 运行方式（脚本会设置 LIAOXIN_E2E_WS_URL 并起服务）：
 *   $env:LIAOXIN_E2E_WS_URL = "ws://127.0.0.1:8801/ws"
 *   npx vitest run --config vitest.e2e.config.ts
 *
 * 测试在 Node 侧运行，使用 Node 22+ 的全局 `WebSocket`；`LoggingSocket` 只做
 * 收发帧观测（记录 type/traceId），业务收发仍全部经过 `ChatWsClient`。
 */
import { readFileSync } from "node:fs";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { parseIncomingJson, type ServerMessage } from "../src/api/protocol";
import {
  ChatWsClient,
  type ChatWsHandlers,
  type WsCloseEvent,
  type WsDeltaEvent,
  type WsDoneEvent,
  type WsErrorEvent,
  type WsSocketLike,
} from "../src/api/wsClient";

const WS_URL = process.env.LIAOXIN_E2E_WS_URL?.trim() ?? "";
if (WS_URL.length === 0) {
  throw new Error(
    "缺少 LIAOXIN_E2E_WS_URL。请用 scripts/e2e-chat.ps1 运行，或手动设置成 ws://<host>:<port>/ws",
  );
}

const STREAM_TIMEOUT_MS = 15_000;

type Direction = "send" | "recv";

interface FrameLog {
  direction: Direction;
  at: number;
  type: string;
  /** 信封顶层 traceId；客户端业务帧不设置，服务端 S→C 帧必带。 */
  traceId: string | null;
  /** 原始 JSON 文本，供 parseIncomingJson 直接验证真实线上帧。 */
  text: string;
  raw: Record<string, unknown>;
}

interface Harness {
  client: ChatWsClient;
  frames: FrameLog[];
  waitOpen: Promise<void>;
}

const clients: ChatWsClient[] = [];

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function withTimeout<T>(promise: Promise<T>, ms: number, label: string): Promise<T> {
  return Promise.race([
    promise,
    new Promise<T>((_resolve, reject) => {
      setTimeout(() => reject(new Error(`${label} 超时（${ms}ms）`)), ms);
    }),
  ]);
}

function payloadOf(frame: FrameLog): Record<string, unknown> {
  const payload = frame.raw.payload;
  return typeof payload === "object" && payload !== null && !Array.isArray(payload)
    ? (payload as Record<string, unknown>)
    : {};
}

function payloadString(frame: FrameLog, key: string): string | null {
  const value = payloadOf(frame)[key];
  return typeof value === "string" ? value : null;
}

/**
 * 观测用 WebSocket 包装：把线上帧原样转交 `ChatWsClient`，只额外记录 type 与 traceId。
 * 不修改协议、不注入字段；发送帧没有 traceId 时如实打印“客户端未设置”。
 */
class LoggingSocket implements WsSocketLike {
  private readonly inner: WebSocket;
  private readonly frames: FrameLog[];
  private readonly dropSessionOpen: boolean;

  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(url: string, frames: FrameLog[], options: { dropSessionOpen?: boolean } = {}) {
    this.frames = frames;
    this.dropSessionOpen = options.dropSessionOpen ?? false;
    this.inner = new WebSocket(url);
    this.inner.onopen = (event) => this.onopen?.(event);
    this.inner.onmessage = (event) => {
      if (typeof event.data === "string") {
        this.record("recv", event.data);
      }
      this.onmessage?.({ data: event.data });
    };
    this.inner.onclose = (event) =>
      this.onclose?.({ code: event.code, reason: event.reason, wasClean: event.wasClean });
    this.inner.onerror = (event) => this.onerror?.(event);
  }

  get readyState(): number {
    return this.inner.readyState;
  }

  send(data: string): void {
    const frame = this.tryParse(data);
    if (frame !== null && this.dropSessionOpen && frame.type === "session.open") {
      console.log("[E2E] send DROPPED type=session.open（模拟未握手直接发业务消息）");
      return;
    }
    if (frame !== null) {
      this.record("send", data);
    }
    this.inner.send(data);
  }

  close(code = 1000, reason = ""): void {
    this.inner.close(code, reason);
  }

  private tryParse(data: string): { type: string } | null {
    try {
      const parsed: unknown = JSON.parse(data);
      if (typeof parsed === "object" && parsed !== null && "type" in parsed) {
        return parsed as { type: string };
      }
    } catch {
      // 非 JSON 帧由 ChatWsClient 统一报 protocol_error，这里只跳过记录。
    }
    return null;
  }

  private record(direction: Direction, data: string): void {
    let raw: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(data);
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        return;
      }
      raw = parsed as Record<string, unknown>;
    } catch {
      return;
    }
    const type = typeof raw.type === "string" ? raw.type : "(missing)";
    const traceId = typeof raw.traceId === "string" ? raw.traceId : null;
    this.frames.push({ direction, at: performance.now(), type, traceId, text: data, raw });
    const arrow = direction === "send" ? "→" : "←";
    const shownTraceId = traceId ?? (direction === "send" ? "客户端未设置" : "(缺失)");
    console.log(`[E2E] ${arrow} ${type} traceId=${shownTraceId}`);
  }
}

/** 纯脚本 WebSocket：把服务端编码器产出的真实 JSON 文本直接喂给 ChatWsClient 的帧处理。 */
class ScriptedSocket implements WsSocketLike {
  readyState = 0;
  readonly sent: string[] = [];
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  send(data: string): void {
    if (this.readyState !== 1) {
      throw new Error("ScriptedSocket: send before open");
    }
    this.sent.push(data);
  }

  close(): void {
    this.readyState = 3;
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.({});
  }

  receive(text: string): void {
    this.onmessage?.({ data: text });
  }
}

interface EncoderFrame {
  label: string;
  /** 服务端编码器产出的原始 JSON 字符串（保留顶层 traceId）。 */
  text: string;
  raw: Record<string, unknown>;
}

/** 读取 scripts/e2e-chat.ps1 用真实 encode_server_message 生成的服务端帧夹具。 */
function readEncoderFrames(): EncoderFrame[] {
  const file = process.env.LIAOXIN_E2E_ENCODER_FRAMES?.trim() ?? "";
  if (file.length === 0) {
    throw new Error("缺少 LIAOXIN_E2E_ENCODER_FRAMES（由 scripts/e2e-chat.ps1 生成）");
  }
  const content = readFileSync(file, "utf8").trim();
  return content
    .split(/\r?\n/)
    .filter((line) => line.length > 0)
    .map((line) => {
      const tab = line.indexOf("\t");
      if (tab <= 0) {
        throw new Error(`服务端编码器帧格式错误（期望 label<TAB>json）：${line}`);
      }
      const parsed: unknown = JSON.parse(line.slice(tab + 1));
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        throw new Error(`服务端编码器帧不是 JSON 对象：${line}`);
      }
      return {
        label: line.slice(0, tab),
        text: line.slice(tab + 1),
        raw: parsed as Record<string, unknown>,
      };
    });
}

function makeHarness(
  handlers: ChatWsHandlers,
  options: { dropSessionOpen?: boolean } = {},
): Harness {
  const frames: FrameLog[] = [];
  let resolveOpen: (() => void) | null = null;
  const waitOpen = new Promise<void>((resolve) => {
    resolveOpen = resolve;
  });

  const client = new ChatWsClient({
    characterId: "lingxin-e2e",
    contextWindowTokens: 8192,
    url: WS_URL,
    factory: (url) => new LoggingSocket(url, frames, options),
    handlers: {
      ...handlers,
      onOpen: (event) => {
        handlers.onOpen?.(event);
        resolveOpen?.();
      },
    },
  });
  clients.push(client);
  return { client, frames, waitOpen };
}

function firstErrorWaiter(): {
  promise: Promise<WsErrorEvent>;
  apply: (event: WsErrorEvent) => void;
} {
  let settle: ((event: WsErrorEvent) => void) | null = null;
  let settled = false;
  const promise = new Promise<WsErrorEvent>((resolve) => {
    settle = resolve;
  });
  return {
    promise,
    apply: (event) => {
      if (!settled) {
        settled = true;
        settle?.(event);
      }
    },
  };
}

beforeEach(() => {
  console.log(`[E2E] ---- 连接 ${WS_URL} ----`);
});

afterEach(() => {
  while (clients.length > 0) {
    clients.pop()?.close();
  }
});

describe("T1-4 端到端聊天链路（真实 WS 服务）", () => {
  it("session.open → chat.send → 多个 chat.delta（顺序/拼接）→ chat.done", async () => {
    const text = "你好呀，今天想和你聊聊最近发生的小事，顺便确认流式回显的顺序。";
    const deltas: WsDeltaEvent[] = [];
    const messages: ServerMessage[] = [];
    const errors: WsErrorEvent[] = [];
    let resolveDone: ((event: WsDoneEvent) => void) | null = null;
    const donePromise = new Promise<WsDoneEvent>((resolve) => {
      resolveDone = resolve;
    });
    const errorWaiter = firstErrorWaiter();

    const { client, frames, waitOpen } = makeHarness({
      onDelta: (event) => deltas.push(event),
      onDone: (event) => resolveDone?.(event),
      onMessage: (message) => messages.push(message),
      onError: (event) => {
        errors.push(event);
        errorWaiter.apply(event);
      },
    });

    client.connect();
    await withTimeout(waitOpen, 5000, "连接并发送 session.open");
    console.log("[E2E] session.open 已发送（协议无成功 ack，以未收到 error 为成功）");

    const sendAt = performance.now();
    client.sendChat(text);
    const done = await withTimeout(donePromise, STREAM_TIMEOUT_MS, "chat.done");

    const recvChatFrames = frames.filter(
      (frame) =>
        frame.direction === "recv" && (frame.type === "chat.delta" || frame.type === "chat.done"),
    );
    const traceIds = new Set(recvChatFrames.map((frame) => frame.traceId));
    const deltaFrames = recvChatFrames.filter((frame) => frame.type === "chat.delta");
    const doneFrame = recvChatFrames.find((frame) => frame.type === "chat.done");
    expect(doneFrame).toBeDefined();
    const firstDeltaAt = deltaFrames[0]?.at ?? sendAt;
    const chunks = deltas.map((event) => event.chunk);

    expect(deltas.length).toBeGreaterThanOrEqual(2);
    expect(deltas.length).toBeLessThanOrEqual(3);
    expect(chunks.every((chunk) => chunk.length > 0)).toBe(true);
    expect(chunks.join("")).toBe(text);
    expect(done.text).toBe(text);
    expect(new Set(deltas.map((event) => event.turnId))).toEqual(new Set([done.turnId]));
    expect(done.turnId.length).toBeGreaterThan(0);
    expect(done.messageId.length).toBeGreaterThan(0);
    expect(done.toolCalls).toEqual([]);
    // 同一 turn 的 delta/done 共用 chat.send 的 traceId（T1-2 约定），且都在信封顶层。
    expect(traceIds.size).toBe(1);
    expect([...traceIds][0]).toBeTruthy();
    expect(deltaFrames.every((frame) => payloadString(frame, "turnId") === done.turnId)).toBe(true);

    // 跨端：uvicorn 实际发出的原始 JSON（encode_server_message 产物）经 ChatWsClient
    // 的帧处理（先摘信封顶层 traceId 再 parseIncoming）全部解析并分发成功。
    expect(messages.length).toBe(recvChatFrames.length);
    expect(messages.map((message) => message.type)).toEqual(
      recvChatFrames.map((frame) => frame.type),
    );
    expect(messages.every((message) => !("traceId" in message))).toBe(true);
    expect(errors).toEqual([]);

    const totalLatencyMs = Math.round((doneFrame?.at ?? performance.now()) - sendAt);
    const firstDeltaMs = Math.round(firstDeltaAt - sendAt);
    console.log(
      `[E2E] PASS stream turnId=${done.turnId} messageId=${done.messageId} ` +
        `deltas=${deltas.length} chunks=${JSON.stringify(chunks)} ` +
        `traceId=${[...traceIds][0]} firstDeltaMs=${firstDeltaMs} totalMs=${totalLatencyMs}`,
    );
  });

  it("chat.send 后立即 chat.cancel：流中断、error(cancelled)，之后不再有该 turn 的 delta/done", async () => {
    const text = "这一段回复会在中途被取消，用来验证取消语义不会继续输出。";
    const deltas: WsDeltaEvent[] = [];
    let resolveFirstDelta: ((event: WsDeltaEvent) => void) | null = null;
    const firstDeltaPromise = new Promise<WsDeltaEvent>((resolve) => {
      resolveFirstDelta = resolve;
    });
    let doneSeen = false;
    const errorWaiter = firstErrorWaiter();
    const allErrors: WsErrorEvent[] = [];
    let cancelledError: WsErrorEvent | null = null;

    const { client, frames, waitOpen } = makeHarness({
      onDelta: (event) => {
        deltas.push(event);
        if (deltas.length === 1) {
          resolveFirstDelta?.(event);
        }
      },
      onDone: () => {
        doneSeen = true;
      },
      onError: (event) => {
        allErrors.push(event);
        if (event.code === "cancelled") {
          cancelledError = event;
          errorWaiter.apply(event);
        }
      },
    });

    client.connect();
    await withTimeout(waitOpen, 5000, "连接并发送 session.open");

    const sendAt = performance.now();
    client.sendChat(text);
    const firstDelta = await withTimeout(firstDeltaPromise, STREAM_TIMEOUT_MS, "首个 chat.delta");
    const cancelSentAt = performance.now();
    client.cancel(firstDelta.turnId);

    const cancelled = await withTimeout(errorWaiter.promise, STREAM_TIMEOUT_MS, "error(cancelled)");
    expect(cancelledError).not.toBeNull();
    expect(cancelled.severity).toBe("info");
    expect(cancelled.fatal).toBe(false);
    expect(cancelled.message).toContain(firstDelta.turnId);

    // 服务端取消是异步处理的：在途 delta 可能先于 error 到达；
    // 断言 error(cancelled) 之后不再出现本 turn 的 delta/done。
    const errorFrame = frames.find((frame) => frame.direction === "recv" && frame.type === "error");
    expect(errorFrame).toBeDefined();
    await sleep(400); // 覆盖数个 50ms 服务端分片间隔，确认流确实停了

    const afterCancel = frames.filter(
      (frame) =>
        frame.at > cancelSentAt &&
        frame.direction === "recv" &&
        (frame.type === "chat.delta" || frame.type === "chat.done") &&
        payloadString(frame, "turnId") === firstDelta.turnId,
    );
    const afterError = frames.filter(
      (frame) =>
        frame.at > (errorFrame?.at ?? cancelSentAt) &&
        frame.direction === "recv" &&
        (frame.type === "chat.delta" || frame.type === "chat.done"),
    );

    expect(doneSeen).toBe(false);
    expect(afterError).toEqual([]);
    expect(afterCancel.length).toBeLessThanOrEqual(1); // 至多一帧在途 delta
    expect(cancelled.code).toBe("cancelled");
    // 服务端 error 帧（顶层 traceId）走业务错误分支，不能被前端误报成 protocol_error。
    expect(allErrors.map((event) => event.code)).toEqual(["cancelled"]);
    expect(allErrors.some((event) => event.code === "protocol_error")).toBe(false);

    console.log(
      `[E2E] PASS cancel turnId=${firstDelta.turnId} deltasBeforeCancel=${deltas.length} ` +
        `chunksBeforeCancel=${JSON.stringify(deltas.map((event) => event.chunk))} ` +
        `cancelErrorCode=${cancelled.code} errorTraceId=${errorFrame?.traceId ?? "(缺失)"} ` +
        `afterErrorFrames=${afterError.length} doneSeen=${doneSeen} ` +
        `cancelRttMs=${Math.round((errorFrame?.at ?? cancelSentAt) - cancelSentAt)} ` +
        `totalMs=${Math.round(performance.now() - sendAt)}`,
    );
  });

  it("未 session.open 直接 chat.send：收到明确 protocol_error", async () => {
    const errorWaiter = firstErrorWaiter();
    // 用包装层丢弃客户端自动发出的 session.open，模拟“握手前发业务消息”；
    // chat.send 仍由真实 ChatWsClient 构造并发送。
    const { client, waitOpen } = makeHarness(
      {
        onError: (event) => errorWaiter.apply(event),
      },
      { dropSessionOpen: true },
    );

    client.connect();
    await withTimeout(waitOpen, 5000, "连接（session.open 被丢弃）");
    client.sendChat("我没有先握手");

    const error = await withTimeout(
      errorWaiter.promise,
      STREAM_TIMEOUT_MS,
      "error(protocol_error)",
    );
    expect(error.code).toBe("protocol_error");
    expect(error.message).toContain("session.open");
    expect(error.severity).toBe("error");
    expect(error.fatal).toBe(true);

    console.log(
      `[E2E] PASS no-handshake code=${error.code} traceId=(服务端生成) message=${error.message}`,
    );
  });

  it("取消不存在的 turn：收到 error(not_found)", async () => {
    const missingTurnId = "turn-e2e-missing";
    const errorWaiter = firstErrorWaiter();
    const { client, waitOpen } = makeHarness({
      onError: (event) => errorWaiter.apply(event),
    });

    client.connect();
    await withTimeout(waitOpen, 5000, "连接并发送 session.open");
    client.cancel(missingTurnId);

    const error = await withTimeout(errorWaiter.promise, STREAM_TIMEOUT_MS, "error(not_found)");
    expect(error.code).toBe("not_found");
    expect(error.message).toContain(missingTurnId);

    console.log(`[E2E] PASS cancel-missing code=${error.code} message=${error.message}`);
  });

  it("真实服务端编码器帧（顶层 traceId）→ 前端解析/分发：业务正确、error 不误报 protocol_error", () => {
    const encoderFrames = readEncoderFrames();
    const byLabel = new Map(encoderFrames.map((frame) => [frame.label, frame]));
    expect([...byLabel.keys()]).toEqual(["chat.delta", "chat.done", "error"]);

    for (const frame of encoderFrames) {
      // 服务端编码器把 traceId 放在信封顶层，payload 内没有 traceId。
      expect(typeof frame.raw.traceId).toBe("string");
      expect(frame.raw.traceId).not.toBe("");
      const payload = frame.raw.payload;
      expect(typeof payload).toBe("object");
      expect(payload).not.toBeNull();
      expect((payload as Record<string, unknown>).traceId).toBeUndefined();

      // parseIncomingJson 只做 schema 校验（传输层 traceId 由 ChatWsClient 先摘除）；
      // 摘掉 traceId 后，同一编码器产物应能通过前端 schema 校验。
      const wire = { ...frame.raw };
      delete wire.traceId;
      const parsed = parseIncomingJson(JSON.stringify(wire));
      expect(parsed.ok).toBe(true);
      if (!parsed.ok) {
        throw new Error(`服务端编码器帧被前端拒绝：${parsed.error.message}`);
      }
      expect(parsed.message.type).toBe(frame.label);
      expect("traceId" in parsed.message).toBe(false);
    }

    // 把同一批真实编码器产物喂给 ChatWsClient 的帧处理，验证业务分发与错误分支。
    const socket = new ScriptedSocket();
    const deltas: WsDeltaEvent[] = [];
    const messages: ServerMessage[] = [];
    const errors: WsErrorEvent[] = [];
    let done: WsDoneEvent | null = null;
    const client = new ChatWsClient({
      characterId: "lingxin-e2e",
      contextWindowTokens: 8192,
      url: WS_URL,
      factory: () => socket,
      handlers: {
        onDelta: (event) => deltas.push(event),
        onDone: (event) => {
          done = event;
        },
        onError: (event) => errors.push(event),
        onMessage: (message) => messages.push(message),
      },
    });
    clients.push(client);
    client.connect();
    socket.open();
    for (const frame of encoderFrames) {
      socket.receive(frame.text);
    }

    expect(deltas.map((event) => event.chunk)).toEqual(["编码器帧"]);
    // 赋值发生在同步回调里，TS 控制流看不到，这里显式取当前值。
    const doneEvent = done as WsDoneEvent | null;
    expect(doneEvent).not.toBeNull();
    expect(doneEvent?.turnId).toBe("turn-e2e-encoder");
    expect(doneEvent?.messageId).toBe("msg-e2e-encoder");
    expect(doneEvent?.text).toBe("编码器帧");
    expect(errors.length).toBe(1);
    expect(errors[0].code).toBe("not_found");
    expect(errors[0].severity).toBe("error");
    expect(errors.some((event) => event.code === "protocol_error")).toBe(false);
    expect(messages.length).toBe(encoderFrames.length);
    expect(messages.every((message) => !("traceId" in message))).toBe(true);

    console.log(
      `[E2E] PASS encoder-frames count=${encoderFrames.length} ` +
        `traceIds=${encoderFrames.map((frame) => String(frame.raw.traceId)).join(",")} ` +
        `businessDispatch=chat.delta+chat.done errorCode=${errors[0].code} protocolError=false`,
    );
  });

  it(
    "心跳：真实服务端 ping → 前端 pong，超过 60s 静默窗口不断开且仍可聊天",
    { timeout: 120_000 },
    async () => {
      const errors: WsErrorEvent[] = [];
      let close: WsCloseEvent | null = null;
      let resolveDone: ((event: WsDoneEvent) => void) | null = null;
      const donePromise = new Promise<WsDoneEvent>((resolve) => {
        resolveDone = resolve;
      });

      const { client, frames, waitOpen } = makeHarness({
        onClose: (event) => {
          close = event;
        },
        onError: (event) => errors.push(event),
        onDone: (event) => resolveDone?.(event),
      });

      client.connect();
      await withTimeout(waitOpen, 5000, "连接并发送 session.open");
      const connectedAt = performance.now();
      // 服务端默认 heartbeat_interval_s=20、heartbeat_timeout_s=60；
      // 等 66s 覆盖 3 次服务端 ping。若前端不回 pong，服务端会在约 60s 静默后 close(1001)。
      await sleep(66_000);
      const elapsedMs = Math.round(performance.now() - connectedAt);
      const pings = frames.filter((frame) => frame.direction === "recv" && frame.type === "ping");
      const pongs = frames.filter((frame) => frame.direction === "send" && frame.type === "pong");

      expect(close).toBeNull();
      expect(client.phase).toBe("open");
      expect(errors).toEqual([]);
      expect(pings.length).toBeGreaterThanOrEqual(3);
      expect(pongs.length).toBeGreaterThanOrEqual(3);
      for (const pong of pongs) {
        expect(pong.traceId).toBeTruthy();
        expect(pings.some((ping) => ping.traceId === pong.traceId)).toBe(true);
      }

      // 连接不仅没断，还能继续走完整聊天链路。
      client.sendChat("心跳之后仍然可用");
      const done = await withTimeout(donePromise, 10_000, "心跳后的 chat.done");
      expect(done.text).toBe("心跳之后仍然可用");

      console.log(
        `[E2E] PASS heartbeat elapsedMs=${elapsedMs} pings=${pings.length} pongs=${pongs.length} ` +
          `matchedTraceIds=${pongs.length} stillOpen=${client.phase} ` +
          `postHeartbeatDone=${done.text === "心跳之后仍然可用"}`,
      );
    },
  );
});
