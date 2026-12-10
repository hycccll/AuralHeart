import { invoke } from "@tauri-apps/api/core";

import { checkHealth, type CoreHealth } from "./client";

/** Rust 侧 sidecar 状态（对应 src-tauri/src/sidecar/mod.rs 的 SidecarStatus）。 */
export type SidecarPhase = "starting" | "online" | "failed" | "stopped" | "disabled";

export interface SidecarStatus {
  phase: SidecarPhase;
  host: string;
  port: number;
  baseUrl: string;
  version: string | null;
  pid: number | null;
  message: string | null;
  logPath: string | null;
}

function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

/** 读取 Rust 侧状态；纯浏览器（只跑 Vite）时返回 null。 */
export async function getSidecarStatus(): Promise<SidecarStatus | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  try {
    return await invoke<SidecarStatus>("sidecar_status");
  } catch {
    return null;
  }
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

/**
 * 等待 core 可用：Tauri 里先看 Rust 状态（失败立即报可读原因），
 * 再用 /healthz 确认；浏览器直开时退化为纯 HTTP 轮询。
 */
export async function waitForCoreReady(
  timeoutMs = 25_000,
  intervalMs = 400,
): Promise<CoreHealth> {
  const deadline = Date.now() + timeoutMs;
  let lastStatus: SidecarStatus | null = null;
  let lastError: unknown = null;

  while (Date.now() < deadline) {
    const sidecar = await getSidecarStatus();
    if (sidecar) {
      lastStatus = sidecar;
      if (sidecar.phase === "failed" || sidecar.phase === "disabled") {
        throw new Error(sidecar.message ?? "sidecar 不可用");
      }
    }

    try {
      return await checkHealth(1200, sidecar?.baseUrl);
    } catch (error) {
      lastError = error;
    }

    await delay(intervalMs);
  }

  const detail = lastStatus?.message ? `（${lastStatus.message}）` : "";
  const last = lastError instanceof Error ? `：${lastError.message}` : "";
  throw new Error(`等待 core /healthz 超时${detail}${last}`);
}
