/**
 * 聊天运行时（F2 / T2-5）：把 `ChatWsClient` 的协议事件翻译成 `chatStore` 动作。
 *
 * 只在 UI 侧持有单例连接；组件卸载不主动断开，切到设置页再回来不会重连。
 * 真实模型链路（backend B1）合入后，这里不需要改：仍是 `chat.send` →
 * `chat.delta`… → `chat.done`。
 */
import {
  ChatWsClient,
  describeWsError,
  type WsCloseEvent,
  type WsDeltaEvent,
  type WsDoneEvent,
  type WsErrorEvent,
  type WsInterruptedEvent,
  type WsOpenEvent,
  type WsToolStatusEvent,
} from "../api/wsClient";
import { useChatStore } from "../store/chatStore";
import { DEFAULT_CONTEXT_WINDOW_TOKENS, settingsRepository } from "../settings/settings";

import { FeelingBlockFilter } from "./feelingFilter";

/** P0 单角色（与 backend 的 characterId 约定一致）。 */
export const CHAT_CHARACTER_ID = "lingxin";
/** 读不到设置时的兜底窗口（token）；正常路径取设置里的 context_window_tokens。 */
export const CHAT_CONTEXT_WINDOW_TOKENS = DEFAULT_CONTEXT_WINDOW_TOKENS;

let client: ChatWsClient | null = null;
let connectInFlight: Promise<void> | null = null;
/** 每个回合一个过滤器：delta 是增量，必须跨帧保持状态。 */
const filters = new Map<string, FeelingBlockFilter>();

function filterFor(turnId: string): FeelingBlockFilter {
  let filter = filters.get(turnId);
  if (!filter) {
    filter = new FeelingBlockFilter();
    filters.set(turnId, filter);
  }
  return filter;
}

function handleOpen(_event: WsOpenEvent): void {
  useChatStore.getState().setPhase("open");
}

function handleClose(event: WsCloseEvent): void {
  useChatStore.getState().setPhase(event.willReconnect ? "reconnecting" : "closed");
}

function handleDelta(event: WsDeltaEvent): void {
  const store = useChatStore.getState();
  if (store.cancelRequested) {
    // 取消时还不知道 turnId（chat.send 无 ack）：拿到首个 delta 后补发 chat.cancel。
    if (store.activeTurnId === null) {
      store.attachTurn(event.turnId);
      try {
        client?.cancel(event.turnId);
      } catch {
        // 连接已断：服务端会按断线清理回合，无需再发。
      }
    }
    return;
  }
  const visible = filterFor(event.turnId).push(event.chunk);
  store.applyDelta(event.turnId, visible);
}

function handleDone(event: WsDoneEvent): void {
  const filter = filters.get(event.turnId);
  const tail = filter ? filter.finish() : "";
  filters.delete(event.turnId);
  const store = useChatStore.getState();
  if (store.cancelRequested) {
    store.noteCancelled();
    return;
  }
  if (tail.length > 0) {
    store.applyDelta(event.turnId, tail);
  }
  store.finishTurn(event.turnId, {
    messageId: event.messageId,
    toolCalls: event.toolCalls,
    finishReason: event.finishReason,
  });
}

function handleInterrupt(_event: WsInterruptedEvent): void {
  filters.clear();
  useChatStore.getState().interruptCurrentTurn();
}

/**
 * 工具状态只做「正在调用工具 …」提示；工具结果由后端继续。
 * 注意 chat.delta.text 一律按正文（content）渲染，reasoning 不进入聊天区。
 */
function handleToolStatus(event: WsToolStatusEvent): void {
  useChatStore.getState().noteToolStatus(event.turnId, event.tool, event.state);
}

function handleError(event: WsErrorEvent): void {
  const store = useChatStore.getState();
  if (event.code === "cancelled") {
    // 取消不是错误：只提示，不弹错误横幅、不覆盖新一轮回合。
    store.noteCancelled();
    return;
  }
  if (event.code === "connection_lost") {
    // 连接状态由 onClose 驱动，这里不再重复报错。
    store.setPhase("reconnecting");
    return;
  }
  store.failCurrentTurn(event);
}

/** 幂等连接；已连接/连接中时什么都不做。 */
export function connectChat(): void {
  if (client !== null) {
    if (client.phase === "closed" || client.phase === "idle") {
      client.connect();
    }
    return;
  }
  if (connectInFlight !== null) {
    return;
  }
  const store = useChatStore.getState();
  store.setPhase("connecting");
  connectInFlight = openChatClient().finally(() => {
    connectInFlight = null;
  });
}

/** 先读一次设置里的上下文窗口，再建连接（读不到就用默认 256k 兜底）。 */
async function openChatClient(): Promise<void> {
  let contextWindowTokens = CHAT_CONTEXT_WINDOW_TOKENS;
  try {
    const snapshot = await settingsRepository.load();
    contextWindowTokens = snapshot.context_window_tokens;
  } catch {
    // 设置读不到不阻塞连接；窗口用默认值，具体错误由聊天/设置页展示。
  }
  if (client !== null) {
    return;
  }
  client = new ChatWsClient({
    characterId: CHAT_CHARACTER_ID,
    contextWindowTokens,
    handlers: {
      onOpen: handleOpen,
      onClose: handleClose,
      onDelta: handleDelta,
      onDone: handleDone,
      onInterrupted: handleInterrupt,
      onToolStatus: handleToolStatus,
      onError: handleError,
    },
  });
  client.connect();
}

function transmit(text: string): boolean {
  const store = useChatStore.getState();
  const active = client;
  if (active === null || !active.isOpen) {
    store.failCurrentTurn(
      describeWsError(
        "not_connected",
        "core 尚未连接，消息未发送；连接恢复后可点「重试上一条」",
        true,
      ),
    );
    return false;
  }
  try {
    active.sendChat(text);
    return true;
  } catch (error) {
    store.failCurrentTurn(
      describeWsError(
        "not_connected",
        `发送失败：${error instanceof Error ? error.message : String(error)}`,
        true,
      ),
    );
    return false;
  }
}

/** 发送一条用户消息；空文本或上一轮未结束返回 false。 */
export function sendChatMessage(text: string): boolean {
  const begun = useChatStore.getState().beginTurn(text);
  if (!begun) {
    return false;
  }
  return transmit(text.trim());
}

/** 重发最后一条用户消息（失败/取消/中断后可点）。 */
export function retryLastMessage(): boolean {
  const retry = useChatStore.getState().retryBegin();
  if (!retry) {
    return false;
  }
  return transmit(retry.text);
}

/**
 * 停止当前回合：本地立即停；已知 turnId 就立刻发 `chat.cancel`，
 * 否则等首个 delta 到达时补发（协议没有 chat.send ack 的已知缺口）。
 */
export function cancelCurrentTurn(): void {
  const store = useChatStore.getState();
  if (!store.streaming) {
    return;
  }
  const turnId = store.activeTurnId;
  store.cancelCurrentTurn();
  if (turnId !== null) {
    try {
      client?.cancel(turnId);
    } catch {
      // 连接已断：无需通知。
    }
  }
}
