/**
 * 聊天状态定义（多条输入 + 多气泡）。
 *
 * - 用户消息随时可发（包括助手还在生成时），不再因 streaming 被挡住；
 * - 一个 turn 可以有 0..N 条助手气泡，按 messageId 区分；
 * - 服务端 `chat.accepted` 给出 turnId 与 userMessageIds；不再靠首个 delta 才知道 turnId。
 */
import type { WsErrorEvent, WsPhase } from "../../api/wsClient";

export type ChatRole = "user" | "assistant";

export type ChatMessageStatus = "streaming" | "done" | "cancelled" | "error" | "interrupted";
export type HistoryLoadingMode = "initial" | "earlier";

export interface ChatMessage {
  id: string;
  role: ChatRole;
  text: string;
  status: ChatMessageStatus;
  createdAt: number;
  /** 服务端回合 ID；用户消息在 chat.accepted 回填，助手气泡来自 delta */
  turnId: string | null;
  /** 助手气泡的服务端消息 ID；用户消息在 chat.accepted 回填 */
  messageId: string | null;
  /** 助手气泡在本轮里的序号（0 起）；用户消息为 null */
  bubbleIndex: number | null;
  toolCalls: Record<string, unknown>[];
  /** chat.done 的上游 finish_reason；length 表示被截断 */
  finishReason: string | null;
  errorCode?: string | null;
  errorLabel?: string | null;
  proactive?: boolean;
}

export interface BeginTurn {
  userId: string;
}

export interface RetryTurn {
  text: string;
}

/** 工具调用的最近状态；用于在聊天区显示「正在调用工具 …」。 */
export interface ToolActivity {
  turnId: string;
  tool: string;
  state: string;
}

export interface TurnFinishInfo {
  messageId: string;
  messageIds?: string[];
  toolCalls: Record<string, unknown>[];
  finishReason?: string | null;
}

/** store 的纯数据字段。 */
export interface ChatDataState {
  messages: ChatMessage[];
  /** WS 连接阶段，用于显示「已连接 / 重连中」 */
  phase: WsPhase;
  /** 正在生成（或已接受）的回合；等 accepted 前为 null */
  activeTurnId: string | null;
  /** 消息已发、当前批次的 chat.accepted 还没到 */
  awaitingFirstDelta: boolean;
  /** 用户已点停止；拿到 accepted/turnId 后由 runtime 补发 chat.cancel */
  cancelRequested: boolean;
  /** 是否有回复在等待/进行中（用户仍可继续发消息） */
  streaming: boolean;
  /** 最近一次需要展示的错误 */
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
  /** 首屏历史已成功应用（用于区分首次/更早加载失败） */
  historyLoaded: boolean;
  /** 历史请求进行中：首次或更早一页 */
  historyLoading: HistoryLoadingMode | null;
  /** 最近一次历史加载失败文案 */
  historyError: string | null;
  historyHasMore: boolean;
  /** 下一页（更早）游标：服务端页内最早消息 rowid */
  historyCursor: number | null;
}

/** store 的动作签名。 */
export interface ChatActions {
  setPhase(phase: WsPhase): void;
  beginTurn(text: string): BeginTurn | null;
  retryBegin(): RetryTurn | null;
  /** chat.accepted：回填本批用户消息的 turnId/messageId，并记下当前 turn */
  attachTurn(turnId: string, userMessageIds?: string[]): void;
  /** 助手气泡增量：同一 messageId 追加，不同 messageId 新开气泡 */
  applyDelta(turnId: string, messageId: string, index: number, chunk: string): void;
  noteToolStatus(turnId: string, tool: string, state: string): void;
  finishTurn(turnId: string, info: TurnFinishInfo): void;
  failCurrentTurn(error: WsErrorEvent): void;
  cancelCurrentTurn(): void;
  noteCancelled(): void;
  interruptCurrentTurn(): void;
  clearError(): void;
  beginHistoryLoad(mode: HistoryLoadingMode): void;
  applyHistoryPage(
    messages: ChatMessage[],
    hasMore: boolean,
    nextCursor: number | null,
    mode: HistoryLoadingMode,
  ): void;
  failHistoryLoad(message: string): void;
  reset(): void;
}

export type ChatState = ChatDataState & ChatActions;
