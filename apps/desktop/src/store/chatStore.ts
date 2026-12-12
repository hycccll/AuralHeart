/**
 * 聊天状态（F2 / T2-5）。
 *
 * 只放 UI 状态与状态迁移，不碰网络：WS 连接、流式帧与错误映射都在
 * `src/chat/chatRuntime.ts`，那里调用本 store 的 action。
 *
 * 设计约束：
 * - `chat.send` 没有 ack，`turnId` 只能从首个 `chat.delta` 得知，因此先插入一条
 *   `status: "streaming"` 的助手占位消息，拿到 turnId 后回填；
 * - 单连接单会话，同一时刻只允许一个进行中的回合；
 * - 取消是“本地先停 + 协议通知”，服务端的 `error(cancelled)` 只作为非致命提示。
 */
import { create } from "zustand";

import type { WsErrorEvent, WsPhase } from "../api/wsClient";

export type ChatRole = "user" | "assistant";

export type ChatMessageStatus = "streaming" | "done" | "cancelled" | "error" | "interrupted";

export interface ChatMessage {
  id: string;
  role: ChatRole;
  text: string;
  status: ChatMessageStatus;
  createdAt: number;
  /** 服务端回合 ID；首个 chat.delta 前为 null */
  turnId: string | null;
  /** chat.done 给出的助手消息 ID */
  messageId: string | null;
  toolCalls: Record<string, unknown>[];
  /** chat.done 的上游 finish_reason；length 表示被截断 */
  finishReason: string | null;
  errorCode?: string | null;
  errorLabel?: string | null;
}

export interface BeginTurn {
  assistantId: string;
}

export interface RetryTurn extends BeginTurn {
  text: string;
}

/** 工具调用的最近状态；用于在聊天区显示「正在调用工具 …」。 */
export interface ToolActivity {
  turnId: string;
  tool: string;
  state: string;
}

/** 把 tool.status 的 state 翻成可读提示；未知状态原样显示。 */
export function describeToolActivity(activity: ToolActivity | null): string | null {
  if (!activity) {
    return null;
  }
  const state = activity.state.toLowerCase();
  if (state === "running" || state === "started") {
    return `正在调用工具 ${activity.tool}…`;
  }
  if (state === "succeeded" || state === "success" || state === "ok") {
    return `工具 ${activity.tool} 已完成`;
  }
  if (state === "failed" || state === "error") {
    return `工具 ${activity.tool} 调用失败，继续生成回复`;
  }
  return `工具 ${activity.tool}：${activity.state}`;
}

export interface ChatState {
  messages: ChatMessage[];
  /** WS 连接阶段，用于显示「已连接 / 重连中」 */
  phase: WsPhase;
  activeTurnId: string | null;
  /** 已发出 chat.send 但还没收到首个 delta（此时没有 turnId，不能按协议精确取消） */
  awaitingFirstDelta: boolean;
  /** 用户已点停止：拿到 turnId 后由 runtime 补发 chat.cancel */
  cancelRequested: boolean;
  /** 当前是否有进行中的助手回合 */
  streaming: boolean;
  /** 最近一次需要展示的错误（可读文案由 wsClient 的 describeWsError 提供） */
  error: WsErrorEvent | null;
  /** 非错误提示，例如“已取消本轮回复” */
  notice: string | null;
  /** 最近一次用户输入，用于「重试上一条」 */
  lastUserText: string | null;
  /** 最近一轮失败/取消/中断，界面据此显示重试按钮 */
  lastTurnFailed: boolean;
  /** 最近一条 tool.status（工具调用提示），回合结束清空 */
  toolActivity: ToolActivity | null;
  /** 本地消息 ID 计数，避免用随机数影响测试 */
  counter: number;

  setPhase(phase: WsPhase): void;
  beginTurn(text: string): BeginTurn | null;
  retryBegin(): RetryTurn | null;
  attachTurn(turnId: string): void;
  applyDelta(turnId: string, chunk: string): void;
  noteToolStatus(turnId: string, tool: string, state: string): void;
  finishTurn(
    turnId: string,
    info: { messageId: string; toolCalls: Record<string, unknown>[]; finishReason?: string | null },
  ): void;
  failCurrentTurn(error: WsErrorEvent): void;
  cancelCurrentTurn(): void;
  noteCancelled(): void;
  interruptCurrentTurn(): void;
  clearError(): void;
  reset(): void;
}

const INITIAL = {
  messages: [] as ChatMessage[],
  phase: "idle" as WsPhase,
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

/** 从尾部找当前进行中的助手消息。 */
function streamingIndex(messages: ChatMessage[]): number {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "assistant" && messages[index].status === "streaming") {
      return index;
    }
  }
  return -1;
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
