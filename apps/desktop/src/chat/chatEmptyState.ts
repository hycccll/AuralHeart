/**
 * 聊天空态文案（T2-6 之后聊天已接真实模型，旧桩文案已删除）。
 *
 * 只根据 `GET /settings` 是否已填写 base_url/model 分两种文案；网络失败按
 * unknown 处理（中性文案，不误报“先填设置”）。
 */
import type { SettingsSnapshot } from "../settings/settings";

export type ChatSettingsState = "configured" | "missing" | "unknown";

export function settingsChatState(snapshot: SettingsSnapshot | null): ChatSettingsState {
  if (snapshot === null) {
    return "unknown";
  }
  return snapshot.base_url.trim().length > 0 && snapshot.model.trim().length > 0
    ? "configured"
    : "missing";
}

export function chatEmptyText(state: ChatSettingsState): string {
  if (state === "missing") {
    return "先在设置里填模型服务地址，然后就能开始聊天";
  }
  return "说点什么吧";
}
