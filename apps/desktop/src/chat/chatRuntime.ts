/**
 * 聊天运行时（F2 / T2-5）：把 `ChatWsClient` 的协议事件翻译成 `chatStore` 动作。
 *
 * 只在 UI 侧持有单例连接；组件卸载不主动断开，切到设置页再回来不会重连。
 * 流程：`chat.send`（可连发）→ `chat.accepted`（批次成立）→ 多条气泡的 `chat.delta`
 * → `chat.done`。气泡按 messageId 分别维护 feeling 过滤器。
 */
import {
  ChatWsClient,
  describeWsError,
  type WsAcceptedEvent,
  type WsCloseEvent,
  type WsDeltaEvent,
  type WsDoneEvent,
  type WsErrorEvent,
  type WsInterruptedEvent,
  type WsOpenEvent,
  type WsToolStatusEvent,
} from "../api/wsClient";
import type { EmotionUpdatePayload } from "../api/protocolTypes";
import type { ServerMessage } from "../api/protocol";
import { useAppStore, type Mood } from "../store/appStore";
import { useChatStore } from "../store/chatStore";
import { useWorldStore } from "../store/worldStore";
import { DEFAULT_CONTEXT_WINDOW_TOKENS, settingsRepository } from "../settings/settings";

import { FeelingBlockFilter } from "./feelingFilter";

/** P0 单角色（与 backend 的 characterId 约定一致）。 */
export const CHAT_CHARACTER_ID = "lingxin";
/** 读不到设置时的兜底窗口（token）；正常路径取设置里的 context_window_tokens。 */
export const CHAT_CONTEXT_WINDOW_TOKENS = DEFAULT_CONTEXT_WINDOW_TOKENS;

let client: ChatWsClient | null = null;
let connectInFlight: Promise<void> | null = null;
/** 每个气泡一个过滤器：delta 是增量，必须跨帧保持状态。 */
const filters = new Map<string, FeelingBlockFilter>();

function filterFor(messageId: string): FeelingBlockFilter {
  let filter = filters.get(messageId);
  if (!filter) {
    filter = new FeelingBlockFilter();
    filters.set(messageId, filter);
  }
  return filter;
}

function handleOpen(_event: WsOpenEvent): void {
  useChatStore.getState().setPhase("open");
}

function handleClose(event: WsCloseEvent): void {
  useChatStore.getState().setPhase(event.willReconnect ? "reconnecting" : "closed");
}

function handleAccepted(event: WsAcceptedEvent): void {
  const store = useChatStore.getState();
  store.attachTurn(event.turnId, event.userMessageIds);
  if (store.cancelRequested) {
    // 极少数“accepted 到之前就点了停止”的情况：拿到 turnId 立刻补发 chat.cancel。
    try {
      client?.cancel(event.turnId);
    } catch {
      // 连接已断：服务端会按断线清理回合。
    }
  }
}

function handleDelta(event: WsDeltaEvent): void {
  const store = useChatStore.getState();
  if (store.cancelRequested) {
    return;
  }
  const visible = filterFor(event.messageId).push(event.chunk);
  store.applyDelta(event.turnId, event.messageId, event.index, visible);
}

function handleDone(event: WsDoneEvent): void {
  const store = useChatStore.getState();
  const tails: { messageId: string; index: number; text: string }[] = [];
  for (const messageId of event.messageIds) {
    const filter = filters.get(messageId);
    const tail = filter ? filter.finish() : "";
    filters.delete(messageId);
    if (tail.length > 0) {
      const bubble = store.messages.find((message) => message.messageId === messageId);
      tails.push({ messageId, index: bubble?.bubbleIndex ?? 0, text: tail });
    }
  }
  if (store.cancelRequested) {
    store.noteCancelled();
    return;
  }
  for (const tail of tails) {
    useChatStore.getState().applyDelta(event.turnId, tail.messageId, tail.index, tail.text);
  }
  useChatStore.getState().finishTurn(event.turnId, {
    messageId: event.messageId,
    messageIds: event.messageIds,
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

function moodFromEmotion(emotion: string): Mood {
  const label = emotion.toLowerCase();
  if (
    /(joy|happy|warm|love|grateful|thank|trust|开心|高兴|温暖|感谢|喜欢|幸福|满足|亲近|欣慰|安心|踏实|暖|感动|释然|轻松|被理解|被接住|期待)/.test(
      label,
    )
  ) {
    return "warm";
  }
  if (/(curious|interest|好奇|兴趣)/.test(label)) return "curious";
  return "calm";
}

function handleEmotion(event: EmotionUpdatePayload): void {
  useAppStore.getState().setMood(moodFromEmotion(event.state.moodLabel));
}

/** world.snapshot / action.start 只更新 worldStore（房间是她自己的，前端不提供控制入口）。 */
function handleServerMessage(message: ServerMessage): void {
  if (message.type === "world.snapshot") {
    useWorldStore.getState().applySnapshot(message.payload);
  } else if (message.type === "action.start") {
    useWorldStore.getState().applyAction(message.payload as Record<string, unknown>);
  }
}

function handleError(event: WsErrorEvent): void {
  const store = useChatStore.getState();
  if (event.code === "cancelled") {
    // 取消不是错误：只提示，不弹错误横幅、不覆盖新一轮回合。
    filters.clear();
    store.noteCancelled();
    return;
  }
  if (event.code === "connection_lost") {
    // 连接状态由 onClose 驱动，这里不再重复报错。
    store.setPhase("reconnecting");
    return;
  }
  filters.clear();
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
      onAccepted: handleAccepted,
      onDelta: handleDelta,
      onDone: handleDone,
      onInterrupted: handleInterrupt,
      onToolStatus: handleToolStatus,
      onEmotion: handleEmotion,
      onMessage: handleServerMessage,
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
