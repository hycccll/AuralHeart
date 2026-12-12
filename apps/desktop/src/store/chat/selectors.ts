/**
 * 聊天状态派生/格式化（T-S1 从 chatStore 拆出）。
 *
 * 纯函数、不依赖 zustand，方便单测与在组件里直接调用。
 */
import type { ChatMessage, ToolActivity } from "./types";

/** 从尾部找当前进行中的助手消息。 */
export function streamingIndex(messages: ChatMessage[]): number {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "assistant" && messages[index].status === "streaming") {
      return index;
    }
  }
  return -1;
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
