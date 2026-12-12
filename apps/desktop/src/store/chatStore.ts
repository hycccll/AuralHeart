/**
 * 聊天 store 组合入口（F2 / T2-5，T-S1 从单文件拆出）。
 *
 * 拆分口径：状态定义在 `./chat/types.ts`，派生/格式化在 `./chat/selectors.ts`；
 * 本文件只保留初始状态、消息工厂与 actions。对外 API（`useChatStore`、动作名、
 * 状态字段、`describeToolActivity` 等导出）与拆分前一致。
 *
 * 设计约束（未变）：
 * - `chat.send` 没有 ack，`turnId` 只能从首个 `chat.delta` 得知，因此先插入一条
 *   `status: "streaming"` 的助手占位消息，拿到 turnId 后回填；
 * - 单连接单会话，同一时刻只允许一个进行中的回合；
 * - 取消是“本地先停 + 协议通知”，服务端的 `error(cancelled)` 只作为非致命提示。
 */
import { create } from "zustand";

import { streamingIndex } from "./chat/selectors";
import type {
  ChatDataState,
  ChatMessage,
  ChatMessageStatus,
  ChatRole,
  ChatState,
} from "./chat/types";

// 对外保持拆分前的导出面：类型与 describeToolActivity 仍从 chatStore 可取。
export { describeToolActivity } from "./chat/selectors";
export type {
  BeginTurn,
  ChatActions,
  ChatMessage,
  ChatMessageStatus,
  ChatRole,
  ChatState,
  RetryTurn,
  ToolActivity,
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
};

function now(): number {
  return Date.now();
}

function newMessage(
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
    toolCalls: [],
    finishReason: null,
    errorCode: null,
    errorLabel: null,
  };
}

export const useChatStore = create<ChatState>()((set, get) => ({
  ...INITIAL,

  setPhase: (phase) => set({ phase }),

  beginTurn: (text) => {
    const trimmed = text.trim();
    const state = get();
    if (trimmed.length === 0 || state.streaming) {
      return null;
    }
    const counter = state.counter + 1;
    const user = newMessage(`u-${counter}`, "user", trimmed, "done");
    const assistant = newMessage(`a-${counter}`, "assistant", "", "streaming");
    set({
      messages: [...state.messages, user, assistant],
      counter,
      streaming: true,
      activeTurnId: null,
      awaitingFirstDelta: true,
      cancelRequested: false,
      error: null,
      notice: null,
      lastUserText: trimmed,
      lastTurnFailed: false,
      toolActivity: null,
    });
    return { assistantId: assistant.id };
  },

  retryBegin: () => {
    const state = get();
    if (state.streaming || state.lastUserText === null) {
      return null;
    }
    // 去掉尾部失败/取消/中断的助手消息（保留最后一条用户消息），再插一条新占位。
    const messages = [...state.messages];
    while (messages.length > 0) {
      const tail = messages[messages.length - 1];
      if (tail.role === "assistant" && tail.status !== "done") {
        messages.pop();
        continue;
      }
      break;
    }
    const counter = state.counter + 1;
    const assistant = newMessage(`a-${counter}`, "assistant", "", "streaming");
    set({
      messages: [...messages, assistant],
      counter,
      streaming: true,
      activeTurnId: null,
      awaitingFirstDelta: true,
      cancelRequested: false,
      error: null,
      notice: "重新发送上一条消息",
      lastTurnFailed: false,
      toolActivity: null,
    });
    return { assistantId: assistant.id, text: state.lastUserText };
  },

  attachTurn: (turnId) => {
    const state = get();
    if (state.activeTurnId === turnId) {
      return;
    }
    const messages = state.messages.map((message) =>
      message.role === "assistant" && message.status === "streaming" && message.turnId === null
        ? { ...message, turnId }
        : message,
    );
    set({ messages, activeTurnId: turnId, awaitingFirstDelta: false });
  },

  applyDelta: (turnId, chunk) => {
    if (chunk.length === 0) {
      return;
    }
    const state = get();
    const index = streamingIndex(state.messages);
    if (index < 0) {
      return;
    }
    const messages = [...state.messages];
    const current = messages[index];
    messages[index] = {
      ...current,
      text: current.text + chunk,
      turnId: current.turnId ?? turnId,
    };
    set({
      messages,
      activeTurnId: turnId,
      awaitingFirstDelta: false,
    });
  },

  noteToolStatus: (turnId, tool, state) => {
    set({ toolActivity: { turnId, tool, state } });
  },

  finishTurn: (turnId, info) => {
    const state = get();
    const index = streamingIndex(state.messages);
    if (index < 0) {
      // 已取消/已失败的回合可能仍收到 done：不覆盖本地最终状态。
      set({ streaming: false, awaitingFirstDelta: false, activeTurnId: null, toolActivity: null });
      return;
    }
    const messages = [...state.messages];
    messages[index] = {
      ...messages[index],
      status: "done",
      turnId: messages[index].turnId ?? turnId,
      messageId: info.messageId,
      toolCalls: [...info.toolCalls],
      finishReason: info.finishReason ?? null,
      errorCode: null,
      errorLabel: null,
    };
    set({
      messages,
      streaming: false,
      activeTurnId: null,
      awaitingFirstDelta: false,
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
    const index = streamingIndex(state.messages);
    const messages = [...state.messages];
    if (index >= 0) {
      messages[index] = {
        ...messages[index],
        status: "error",
        errorCode: error.code,
        errorLabel: error.label,
      };
    }
    set({
      messages,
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
    const index = streamingIndex(state.messages);
    if (index < 0) {
      return;
    }
    const messages = [...state.messages];
    messages[index] = { ...messages[index], status: "cancelled" };
    set({
      messages,
      streaming: false,
      cancelRequested: true,
      awaitingFirstDelta: false,
      notice: "已取消本轮回复",
      lastTurnFailed: true,
      toolActivity: null,
    });
  },

  noteCancelled: () => {
    // 服务端 error(cancelled)：可能是本地已取消回合的确认，不覆盖新一轮回合。
    set({ cancelRequested: false, notice: "已取消本轮回复" });
  },

  interruptCurrentTurn: () => {
    const state = get();
    const index = streamingIndex(state.messages);
    const messages = [...state.messages];
    if (index >= 0) {
      messages[index] = { ...messages[index], status: "interrupted" };
    }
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

  reset: () => set({ ...INITIAL }),
}));
