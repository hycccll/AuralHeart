/** core 服务的 HTTP / WS 客户端骨架；T0-3 落地后再接真实协议。 */

export interface CoreHealth {
  status: string;
  version?: string;
}

const FALLBACK_BASE_URL = "http://127.0.0.1:8787";

/** core 服务地址，可用 VITE_CORE_BASE_URL 覆盖。 */
export function coreBaseUrl(): string {
  const configured = import.meta.env.VITE_CORE_BASE_URL?.trim();
  return (configured && configured.length > 0 ? configured : FALLBACK_BASE_URL).replace(/\/+$/, "");
}

/**
 * 会话 WS 地址：单连接 `/ws`（设计 §8）。
 *
 * 服务端只有 `/ws`，没有 `/ws/session?sessionId=`；P0 单会话，会话由连接上的
 * 首条 `session.open`（characterId / contextWindowTokens）建立。客户端见 `wsClient.ts`。
 */
export function sessionWsUrl(): string {
  const base = coreBaseUrl().replace(/^http/i, "ws");
  return `${base}/ws`;
}

/** 探测 core 的 /healthz；超时或非 2xx 一律抛错，由调用方决定降级表现。 */
export async function checkHealth(
  timeoutMs = 1500,
  baseUrl = coreBaseUrl(),
): Promise<CoreHealth> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${baseUrl.replace(/\/+$/, "")}/healthz`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error(`GET /healthz 返回 ${response.status}`);
    }
    return (await response.json()) as CoreHealth;
  } finally {
    window.clearTimeout(timer);
  }
}
