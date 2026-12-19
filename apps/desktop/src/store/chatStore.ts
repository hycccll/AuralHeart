/**
 * 聊天 store（多条输入 + 多气泡）。
 *
 * - 用户消息在生成中也能发送；同一时刻仍只有一个回合在生成（服务端按连接串行）；
 * - `chat.accepted` 回填本批用户消息的 turnId / messageId；turn 不再靠首个 delta 才知道；
 * - 一条 assistant 消息 = 一个气泡：delta 带 messageId/index，新 messageId 就新开气泡；
 * - 收到 done 后如果还有排队未回的用户消息，streaming 保持 true，等下一批 accepted。
 */
import { create } from "zustand";

import type {
  ChatDataState,
  ChatMessage,
  ChatMessageStatus,
  ChatRole,
  ChatState,
  HistoryLoadingMode,
  TurnFinishInfo,
} from "./chat/types";

export { describeToolActivity } from "./chat/selectors";
export type {
  BeginTurn,
  ChatActions,
  ChatMessage,
  ChatMessageStatus,
  ChatRole,
  ChatState,
  HistoryLoadingMode,
  RetryTurn,
  ToolActivity,
  TurnFinishInfo,
} from "./chat/types";

const INITIAL: ChatDataState = {
  messages: [],
  phase: "idle",
  activeTurnId: null,
  awaitingFirstDelta: false,
  cancelRequested: false,
  streaming: false,
  error: null,
  notice: null,
  lastUserText: null,
  lastTurnFailed: false,
  toolActivity: null,
  counter: 0,
  historyLoaded: false,
  historyLoading: null,
  historyError: null,
  historyHasMore: false,
  historyCursor: null,
};

function now(): number {
  return Date.now();
}

function baseMessage(
  id: string,
  role: ChatRole,
  text: string,
  status: ChatMessageStatus,
): ChatMessage {
  return {
    id,
    role,
    text,
    status,
    createdAt: now(),
    turnId: null,
    messageId: null,
    bubbleIndex: null,
    toolCalls: [],
    finishReason: null,
    errorCode: null,
    errorLabel: null,
  };
}

/** 还有没被任何 accepted 认领的用户消息 → 服务端还会再来一轮。 */
function hasPendingUserMessages(messages: ChatMessage[]): boolean {
  return messages.some((message) => message.role === "user" && message.turnId === null);
}

export const useChatStore = create<ChatState>()((set, get) => ({
  ...INITIAL,

  setPhase: (phase) => set({ phase }),

  beginTurn: (text) => {
    const trimmed = text.trim();
    if (trimmed.length === 0) {
      return null;
    }
    const state = get();
    const counter = state.counter + 1;
    const user = baseMessage(`u-${counter}`, "user", trimmed, "done");
    const hasActiveTurn = state.activeTurnId !== null || state.awaitingFirstDelta;
    set({
      messages: [...state.messages, user],
      counter,
      streaming: true,
      awaitingFirstDelta: hasActiveTurn ? state.awaitingFirstDelta : true,
      error: null,
      notice: null,
      lastUserText: trimmed,
      lastTurnFailed: false,
    });
    return { userId: user.id };
  },

  retryBegin: () => {
    const state = get();
    if (state.streaming || state.lastUserText === null) {
      return null;
    }
    const messages = [...state.messages];
    // 去掉尾部失败/取消/中断的助手气泡；保留用户原话。
    while (
      messages.length > 0 &&
      messages[messages.length - 1].role === "assistant" &&
      messages[messages.length - 1].status !== "done"
    ) {
      messages.pop();
    }
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].role === "user") {
        messages[index] = { ...messages[index], turnId: null };
        break;
      }
    }
    set({
      messages,
      streaming: true,
      activeTurnId: null,
      awaitingFirstDelta: true,
      cancelRequested: false,
      error: null,
      notice: "重新发送上一条消息",
      lastTurnFailed: false,
      toolActivity: null,
    });
    return { text: state.lastUserText };
  },

  attachTurn: (turnId, userMessageIds = []) => {
    const state = get();
    const remaining = [...userMessageIds];
    const messages = state.messages.map((message) => {
      if (message.role === "user" && message.turnId === null && remaining.length > 0) {
        return { ...message, turnId, messageId: remaining.shift() ?? null };
      }
      return message;
    });
    set({
      messages,
      activeTurnId: turnId,
      awaitingFirstDelta: false,
      streaming: true,
    });
  },

  applyDelta: (turnId, messageId, index, chunk) => {
    if (chunk.length === 0) {
      return;
    }
    const state = get();
    const messages = [...state.messages];
    const found = messages.findIndex(
      (message) => message.role === "assistant" && message.messageId === messageId,
    );
    if (found >= 0) {
      messages[found] = {
        ...messages[found],
        text: messages[found].text + chunk,
        turnId,
        bubbleIndex: index,
        status: "streaming",
      };
    } else {
      // 新气泡开始 → 同一 turn 里还在 streaming 的上一条气泡收尾。
      for (let i = 0; i < messages.length; i += 1) {
        const message = messages[i];
        if (
          message.role === "assistant" &&
          message.turnId === turnId &&
          message.status === "streaming"
        ) {
          messages[i] = { ...message, status: "done" };
        }
      }
      messages.push({
        ...baseMessage(`a-${messageId}`, "assistant", chunk, "streaming"),
        turnId,
        messageId,
        bubbleIndex: index,
      });
    }
    set({
      messages,
      activeTurnId: turnId,
      awaitingFirstDelta: false,
      streaming: true,
    });
  },

  noteToolStatus: (turnId, tool, state) => {
    set({ toolActivity: { turnId, tool, state } });
  },

  finishTurn: (turnId, info: TurnFinishInfo) => {
    const state = get();
    const messages = [...state.messages];
    let lastStreaming = -1;
    for (let i = 0; i < messages.length; i += 1) {
      const message = messages[i];
      if (message.role !== "assistant" || message.turnId !== turnId) {
        continue;
      }
      if (message.status === "streaming") {
        lastStreaming = i;
        messages[i] = { ...message, status: "done" };
      }
    }
    const hasBubble = messages.some(
      (message) => message.role === "assistant" && message.turnId === turnId,
    );
    if (!hasBubble) {
      // 空回复也保留一个空气泡（界面显示“模型没有返回正文”），和旧行为一致。
      messages.push({
        ...baseMessage(`a-${info.messageId}`, "assistant", "", "done"),
        turnId,
        messageId: info.messageId,
        bubbleIndex: 0,
        toolCalls: [...info.toolCalls],
        finishReason: info.finishReason ?? null,
      });
    } else if (lastStreaming >= 0) {
      messages[lastStreaming] = {
        ...messages[lastStreaming],
        toolCalls: [...info.toolCalls],
        finishReason: info.finishReason ?? null,
      };
    }
    const pending = hasPendingUserMessages(messages);
    set({
      messages,
      streaming: pending,
      activeTurnId: null,
      awaitingFirstDelta: pending,
      cancelRequested: false,
      error: null,
      notice:
        info.finishReason === "length"
          ? "回复达到长度上限，已被截断（finish_reason=length）"
          : null,
      lastTurnFailed: false,
      toolActivity: null,
    });
  },

  failCurrentTurn: (error) => {
    const state = get();
    const messages = [...state.messages];
    let marked = false;
    let counter = state.counter;
    for (let i = 0; i < messages.length; i += 1) {
      const message = messages[i];
      if (message.role === "assistant" && message.status === "streaming") {
        messages[i] = {
          ...message,
          status: "error",
          errorCode: error.code,
          errorLabel: error.label,
        };
        marked = true;
      }
    }
    if (!marked && state.streaming) {
      counter += 1;
      messages.push({
        ...baseMessage(`a-error-${counter}`, "assistant", "", "error"),
        turnId: state.activeTurnId,
        errorCode: error.code,
        errorLabel: error.label,
      });
    }
    set({
      messages,
      counter,
      error,
      streaming: false,
      activeTurnId: null,
      awaitingFirstDelta: false,
      cancelRequested: false,
      lastTurnFailed: true,
      toolActivity: null,
    });
  },

  cancelCurrentTurn: () => {
    const state = get();
    if (!state.streaming && !state.awaitingFirstDelta) {
      return;
    }
    const messages = state.messages.map((message) =>
      message.role === "assistant" && message.status === "streaming"
        ? { ...message, status: "cancelled" as const }
        : message,
    );
    set({
      messages,
      streaming: false,
      cancelRequested: true,
      awaitingFirstDelta: false,
      activeTurnId: null,
      notice: "已取消本轮回复",
      lastTurnFailed: true,
      toolActivity: null,
    });
  },

  noteCancelled: () => {
    set({
      cancelRequested: false,
      notice: "已取消本轮回复",
      streaming: false,
      activeTurnId: null,
      awaitingFirstDelta: false,
      toolActivity: null,
    });
  },

  interruptCurrentTurn: () => {
    const state = get();
    const messages = state.messages.map((message) =>
      message.role === "assistant" && message.status === "streaming"
        ? { ...message, status: "interrupted" as const }
        : message,
    );
    set({
      messages,
      streaming: false,
      activeTurnId: null,
      awaitingFirstDelta: false,
      cancelRequested: false,
      notice: "连接中断，已保留收到的内容；重连后可点重试。",
      lastTurnFailed: true,
      toolActivity: null,
    });
  },

  clearError: () => set({ error: null }),

  beginHistoryLoad: (mode: HistoryLoadingMode) => set({ historyLoading: mode, historyError: null }),

  applyHistoryPage: (messages, hasMore, nextCursor, mode) => {
    const state = get();
    if (mode === "earlier") {
      const seen = new Set(
        state.messages
          .map((message) => message.messageId)
          .filter((messageId): messageId is string => messageId !== null),
      );
      const fresh = messages.filter(
        (message) => message.messageId === null || !seen.has(message.messageId),
      );
      set({
        messages: [...fresh, ...state.messages],
        historyLoaded: true,
        historyLoading: null,
        historyError: null,
        historyHasMore: hasMore,
        historyCursor: nextCursor,
      });
      return;
    }
    const historyIds = new Set(
      messages
        .map((message) => message.messageId)
        .filter((messageId): messageId is string => messageId !== null),
    );
    const local = state.messages.filter(
      (message) => message.messageId === null || !historyIds.has(message.messageId),
    );
    set({
      messages: [...messages, ...local],
      historyLoaded: true,
      historyLoading: null,
      historyError: null,
      historyHasMore: hasMore,
      historyCursor: nextCursor,
    });
  },

  failHistoryLoad: (message) => set({ historyLoading: null, historyError: message }),

  reset: () => set({ ...INITIAL }),
}));
