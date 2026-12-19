import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useChatStore } from "../store/chatStore";

import {
  fetchHistory,
  loadEarlierHistory,
  loadInitialHistory,
  mapHistoryMessages,
  type HistoryMessageDto,
} from "./history";

function dto(index: number): HistoryMessageDto {
  return {
    id: `m-${index}`,
    role: index % 2 === 0 ? "assistant" : "user",
    content: `内容${index}`,
    createdAt: `2026-12-20T10:00:0${index}+00:00`,
    turnId: `turn-${Math.ceil(index / 2)}`,
    proactive: false,
  };
}

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => body,
  } as unknown as Response;
}

beforeEach(() => {
  useChatStore.getState().reset();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("mapHistoryMessages", () => {
  it("maps role/messageId/turnId and assigns assistant bubbleIndex per turn", () => {
    const mapped = mapHistoryMessages([
      dto(1),
      dto(2),
      { ...dto(3), content: "第二气泡", role: "assistant", turnId: "turn-1" },
      dto(4),
    ]);
    expect(mapped[0]).toMatchObject({
      id: "h-m-1",
      role: "user",
      messageId: "m-1",
      turnId: "turn-1",
      bubbleIndex: null,
      status: "done",
    });
    expect(mapped[1].bubbleIndex).toBe(0);
    expect(mapped[2].bubbleIndex).toBe(1); // 同一 turn 的第二条 assistant 气泡
    expect(mapped[3].bubbleIndex).toBe(0); // 新 turn 重新计数
    expect(mapped[0].proactive).toBe(false);
  });
});

describe("history loading", () => {
  it("loads the latest page, then prepends an earlier page using the cursor", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request) => {
      const url = String(input);
      if (url.includes("before=")) {
        return jsonResponse({
          sessionId: "lingxin",
          messages: [dto(2), dto(3)],
          hasMore: false,
          nextCursor: null,
        });
      }
      return jsonResponse({
        sessionId: "lingxin",
        messages: [dto(4), dto(5)],
        hasMore: true,
        nextCursor: 42,
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await loadInitialHistory();
    let state = useChatStore.getState();
    expect(state.historyLoaded).toBe(true);
    expect(state.historyHasMore).toBe(true);
    expect(state.historyCursor).toBe(42);
    expect(state.messages.map((message) => message.messageId)).toEqual(["m-4", "m-5"]);

    await loadEarlierHistory();
    state = useChatStore.getState();
    expect(state.messages.map((message) => message.messageId)).toEqual([
      "m-2",
      "m-3",
      "m-4",
      "m-5",
    ]);
    expect(state.historyHasMore).toBe(false);
    expect(state.historyCursor).toBeNull();
    expect(String(fetchMock.mock.calls[1][0])).toContain("before=42");
  });

  it("keeps local pending messages on initial load and dedupes earlier page by messageId", async () => {
    useChatStore.getState().beginTurn("本地刚发送");
    const localId = useChatStore.getState().messages[0].id;
    const fetchMock = vi.fn(async (input: string | URL | Request) => {
      const url = String(input);
      if (url.includes("before=")) {
        return jsonResponse({
          sessionId: "lingxin",
          messages: [dto(1), dto(2)],
          hasMore: false,
          nextCursor: null,
        });
      }
      return jsonResponse({
        sessionId: "lingxin",
        messages: [dto(3), dto(4)],
        hasMore: true,
        nextCursor: 10,
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await loadInitialHistory();
    let state = useChatStore.getState();
    expect(state.messages.map((message) => message.messageId)).toEqual(["m-3", "m-4", null]);
    expect(state.messages.at(-1)?.id).toBe(localId);

    await loadEarlierHistory();
    state = useChatStore.getState();
    expect(state.messages.map((message) => message.messageId)).toEqual([
      "m-1",
      "m-2",
      "m-3",
      "m-4",
      null,
    ]);
  });

  it("sets historyError and clears loading when the request fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: false, status: 500 }) as unknown as Response),
    );
    await loadInitialHistory();
    const state = useChatStore.getState();
    expect(state.historyLoaded).toBe(false);
    expect(state.historyLoading).toBeNull();
    expect(state.historyError).toContain("500");
  });
});

describe("fetchHistory", () => {
  it("passes session_id/limit/before query params", async () => {
    const fetchMock = vi.fn(async (_input: string | URL | Request) =>
      jsonResponse({ sessionId: "s", messages: [], hasMore: false, nextCursor: null }),
    );
    await fetchHistory({
      sessionId: "char-001",
      limit: 7,
      before: 99,
      baseUrl: "http://127.0.0.1:8787",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("session_id=char-001");
    expect(url).toContain("limit=7");
    expect(url).toContain("before=99");
  });
});
