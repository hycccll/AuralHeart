/**
 * WS 连接面与重连策略（T-S2 从 wsClient.ts 拆出）。
 *
 * 只放「连接所需的最小 WebSocket 面、退避策略、连接状态、客户端构造参数」；
 * 生命周期方法仍在 `../wsClient.ts` 的 `ChatWsClient` 上，对外 API 不变。
 */
import type { ChatWsHandlers } from "./messages";

/** `WebSocket.OPEN`；不直接引用 DOM 常量，便于测试注入假实现。 */
export const WS_OPEN = 1;

/**
 * 客户端只需要的最小 WebSocket 面。
 * 测试用可注入的假实现替换真实 `WebSocket`，因此不依赖 DOM 的 `MessageEvent` 等类型。
 */
export interface WsSocketLike {
  readonly readyState: number;
  send(data: string): void;
  close(code?: number, reason?: string): void;
  onopen: ((event: unknown) => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null;
  onerror: ((event: unknown) => void) | null;
}

/** 建立一条连接；测试注入假工厂，生产默认用浏览器 `WebSocket`。 */
export type WsSocketFactory = (url: string) => WsSocketLike;

// DOM 的 `WebSocket` 回调参数比上面的最小面更具体；只在这一处做一次收窄断言。
export const browserSocketFactory: WsSocketFactory = (url) =>
  new WebSocket(url) as unknown as WsSocketLike;

/** 退避参数：延时 = clamp(base · 2^(attempt-1)) × (1 ± jitterRatio)。 */
export interface ReconnectPolicy {
  baseDelayMs: number;
  maxDelayMs: number;
  jitterRatio: number;
}

export const DEFAULT_RECONNECT_POLICY: ReconnectPolicy = Object.freeze({
  baseDelayMs: 400,
  maxDelayMs: 10_000,
  jitterRatio: 0.2,
});

/**
 * 第 `attempt` 次重连前的等待时间（纯函数，便于单测）。
 * `random` 返回 [0,1)；0.5 表示不加抖动。
 */
export function computeReconnectDelay(
  attempt: number,
  policy: ReconnectPolicy = DEFAULT_RECONNECT_POLICY,
  random: () => number = Math.random,
): number {
  if (!Number.isFinite(attempt) || attempt < 1) {
    return policy.baseDelayMs;
  }
  const nominal = Math.min(policy.maxDelayMs, policy.baseDelayMs * 2 ** (attempt - 1));
  const jitter = 1 + (random() * 2 - 1) * policy.jitterRatio;
  return Math.max(1, Math.min(policy.maxDelayMs, Math.round(nominal * jitter)));
}

/** 连接状态机；`reconnecting` 期间可调用 `close()` 放弃重连。 */
export type WsPhase = "idle" | "connecting" | "open" | "reconnecting" | "closed";

export interface ChatWsClientOptions {
  characterId: string;
  contextWindowTokens: number;
  /** 默认 `sessionWsUrl()`；测试可显式传假地址 */
  url?: string;
  /** 默认浏览器 WebSocket；测试注入假实现 */
  factory?: WsSocketFactory;
  reconnect?: Partial<ReconnectPolicy>;
  /** 抖动随机源；测试固定为 0.5 可得到确定延时 */
  random?: () => number;
  handlers?: ChatWsHandlers;
}
