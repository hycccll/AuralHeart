/**
 * 聊天状态定义（F2 / T2-5，T-S1 从 chatStore 拆出）。
 *
 * 只放类型：消息/回合的数据形状与 store 动作签名，不含实现。
 * 实现见 `../chatStore.ts`（actions）与 `./selectors.ts`（派生/格式化）。
 */
import type { WsErrorEvent, WsPhase } from "../../api/wsClient";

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

/** store 的纯数据字段。 */
export interface ChatDataState {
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
}

/** store 的动作签名（动作名与拆分前保持一致）。 */
export interface ChatActions {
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

export type ChatState = ChatDataState & ChatActions;
