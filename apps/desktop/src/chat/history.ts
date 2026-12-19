/**
 * 聊天历史分页：HTTP 拉取最近若干轮 / 更早一页，映射为 ChatMessage 并写入 chatStore。
 *
 * 分页以 turn 为单位（服务端保证不切半轮）；cursor 是服务端给的 rowid。
 * 初始加载完成前用户已经发送的本地消息会保留在历史之后。
 */
import { coreBaseUrl } from "../api/client";
import type { ChatMessage } from "../store/chat/types";
import { useChatStore } from "../store/chatStore";

import { CHAT_CHARACTER_ID } from "./chatRuntime";

export const HISTORY_PAGE_TURNS = 12;

export interface HistoryMessageDto {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt: string;
  turnId: string | null;
  proactive: boolean;
}

export interface HistoryPageDto {
  sessionId: string;
  messages: HistoryMessageDto[];
  hasMore: boolean;
  nextCursor: number | null;
}

export interface FetchHistoryOptions {
  sessionId?: string;
  limit?: number;
  before?: number | null;
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

export async function fetchHistory(options: FetchHistoryOptions = {}): Promise<HistoryPageDto> {
  const {
    sessionId = CHAT_CHARACTER_ID,
    limit = HISTORY_PAGE_TURNS,
    before = null,
    baseUrl = coreBaseUrl(),
    fetchImpl = fetch,
  } = options;
  const params = new URLSearchParams({
    session_id: sessionId,
    limit: String(limit),
  });
  if (before !== null) {
    params.set("before", String(before));
  }
  const response = await fetchImpl(`${baseUrl.replace(/\/+$/, "")}/history?${params.toString()}`, {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(`GET /history 返回 ${response.status}`);
  }
  const body = (await response.json()) as HistoryPageDto;
  if (!Array.isArray(body.messages)) {
    throw new Error("历史接口返回格式不正确");
  }
  return body;
}

export function mapHistoryMessages(messages: HistoryMessageDto[]): ChatMessage[] {
  const assistantPerTurn = new Map<string, number>();
  return messages.map((message) => {
    const role = message.role === "assistant" ? "assistant" : "user";
    let bubbleIndex: number | null = null;
    if (role === "assistant") {
      const key = message.turnId ?? `message:${message.id}`;
      bubbleIndex = assistantPerTurn.get(key) ?? 0;
      assistantPerTurn.set(key, bubbleIndex + 1);
    }
    const timestamp = Date.parse(message.createdAt);
    return {
      id: `h-${message.id}`,
      role,
      text: message.content,
      status: "done",
      createdAt: Number.isFinite(timestamp) ? timestamp : 0,
      turnId: message.turnId,
      messageId: message.id,
      bubbleIndex,
      toolCalls: [],
      finishReason: null,
      errorCode: null,
      errorLabel: null,
      proactive: message.proactive,
    };
  });
}

function historyErrorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 进入应用时加载首屏历史；已加载或正在加载则忽略。 */
export async function loadInitialHistory(): Promise<void> {
  const state = useChatStore.getState();
  if (state.historyLoaded || state.historyLoading !== null) {
    return;
  }
  state.beginHistoryLoad("initial");
  try {
    const page = await fetchHistory();
    useChatStore
      .getState()
      .applyHistoryPage(
        mapHistoryMessages(page.messages),
        page.hasMore,
        page.nextCursor,
        "initial",
      );
  } catch (error) {
    useChatStore.getState().failHistoryLoad(historyErrorText(error));
  }
}

/** 加载更早一页；没有更多/正在加载则忽略。 */
export async function loadEarlierHistory(): Promise<void> {
  const state = useChatStore.getState();
  if (state.historyLoading !== null || !state.historyHasMore || state.historyCursor === null) {
    return;
  }
  const cursor = state.historyCursor;
  state.beginHistoryLoad("earlier");
  try {
    const page = await fetchHistory({ before: cursor });
    useChatStore
      .getState()
      .applyHistoryPage(
        mapHistoryMessages(page.messages),
        page.hasMore,
        page.nextCursor,
        "earlier",
      );
  } catch (error) {
    useChatStore.getState().failHistoryLoad(historyErrorText(error));
  }
}
