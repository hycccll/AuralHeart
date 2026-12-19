/** 窗口大小设置：本机 localStorage 记忆 + Tauri setSize。只影响窗口，不改后端设置。 */

export interface WindowSize {
  width: number;
  height: number;
}

export const WINDOW_SIZE_STORAGE_KEY = "auralheart.window-size.v1";
export const MIN_WINDOW_SIZE: WindowSize = { width: 880, height: 600 };
export const MAX_WINDOW_SIZE: WindowSize = { width: 2560, height: 1600 };

export const WINDOW_SIZE_PRESETS: { label: string; width: number; height: number }[] = [
  { label: "紧凑", width: 1100, height: 720 },
  { label: "标准", width: 1280, height: 800 },
  { label: "舒适", width: 1440, height: 900 },
  { label: "宽屏", width: 1600, height: 900 },
  { label: "全高清", width: 1920, height: 1080 },
];

/** 校验并规整输入；非法（非整数/超出允许范围）返回 null。 */
export function normalizeWindowSize(width: number, height: number): WindowSize | null {
  if (!Number.isFinite(width) || !Number.isFinite(height)) {
    return null;
  }
  const next = { width: Math.round(width), height: Math.round(height) };
  if (
    next.width < MIN_WINDOW_SIZE.width ||
    next.width > MAX_WINDOW_SIZE.width ||
    next.height < MIN_WINDOW_SIZE.height ||
    next.height > MAX_WINDOW_SIZE.height
  ) {
    return null;
  }
  return next;
}

export function readSavedWindowSize(storage: Pick<Storage, "getItem"> | null): WindowSize | null {
  if (storage === null) {
    return null;
  }
  try {
    const raw = storage.getItem(WINDOW_SIZE_STORAGE_KEY);
    if (raw === null) {
      return null;
    }
    const parsed = JSON.parse(raw) as { width?: unknown; height?: unknown };
    if (typeof parsed.width !== "number" || typeof parsed.height !== "number") {
      return null;
    }
    return normalizeWindowSize(parsed.width, parsed.height);
  } catch {
    return null;
  }
}

function defaultStorage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

export function saveWindowSize(size: WindowSize, storage = defaultStorage()): void {
  try {
    storage?.setItem(WINDOW_SIZE_STORAGE_KEY, JSON.stringify(size));
  } catch {
    // 本地记忆失败不影响本次窗口调整。
  }
}

/** 通过 Tauri 设置逻辑像素大小（WebView2 的缩放由系统 DPI 处理）。 */
export async function applyWindowSize(size: WindowSize): Promise<WindowSize> {
  const next = normalizeWindowSize(size.width, size.height);
  if (next === null) {
    throw new Error(
      `窗口大小需在 ${MIN_WINDOW_SIZE.width}×${MIN_WINDOW_SIZE.height} – ` +
        `${MAX_WINDOW_SIZE.width}×${MAX_WINDOW_SIZE.height} 之间`,
    );
  }
  const { LogicalSize, getCurrentWindow } = await import("@tauri-apps/api/window");
  await getCurrentWindow().setSize(new LogicalSize(next.width, next.height));
  saveWindowSize(next);
  return next;
}

/** 应用启动时恢复上次窗口大小；非 Tauri 环境或失败时静默忽略。 */
export async function applySavedWindowSize(): Promise<void> {
  const saved = readSavedWindowSize(defaultStorage());
  if (saved === null) {
    return;
  }
  try {
    const { LogicalSize, getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().setSize(new LogicalSize(saved.width, saved.height));
  } catch {
    // 浏览器 / 测试环境没有 Tauri window；默认窗口大小仍可用。
  }
}
