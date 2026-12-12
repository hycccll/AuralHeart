import { beforeEach, describe, expect, it } from "vitest";

import { describeWsError, type WsErrorEvent } from "../api/wsClient";
import { describeToolActivity, useChatStore } from "./chatStore";

function errorEvent(
  code: "model_unavailable" | "internal_error" = "model_unavailable",
): WsErrorEvent {
  return describeWsError(code, "测试错误", true);
}

describe("useChatStore", () => {
  beforeEach(() => {
    useChatStore.getState().reset();
  });

  it("发送时先插入用户消息与流式助手占位", () => {
    const begun = useChatStore.getState().beginTurn("  你好  ");
    expect(begun).not.toBeNull();

    const state = useChatStore.getState();
    expect(state.messages).toHaveLength(2);
    expect(state.messages[0]).toMatchObject({ role: "user", text: "你好", status: "done" });
    expect(state.messages[1]).toMatchObject({ role: "assistant", text: "", status: "streaming" });
    expect(state.streaming).toBe(true);
    expect(state.awaitingFirstDelta).toBe(true);
    expect(state.lastUserText).toBe("你好");
  });

  it("拒绝空文本与并发回合", () => {
    expect(useChatStore.getState().beginTurn("   ")).toBeNull();
    useChatStore.getState().beginTurn("第一条");
    expect(useChatStore.getState().beginTurn("第二条")).toBeNull();
  });

  it("delta 累积文本并回填 turnId，done 收尾", () => {
    useChatStore.getState().beginTurn("你好");
    useChatStore.getState().applyDelta("turn-1", "你");
    useChatStore.getState().applyDelta("turn-1", "好呀");

    let state = useChatStore.getState();
    const assistant = state.messages[1];
    expect(assistant.text).toBe("你好呀");
    expect(assistant.turnId).toBe("turn-1");
    expect(state.activeTurnId).toBe("turn-1");
    expect(state.awaitingFirstDelta).toBe(false);

    state.finishTurn("turn-1", { messageId: "msg-1", toolCalls: [{ tool: "memory.search" }] });
    state = useChatStore.getState();
    expect(state.messages[1]).toMatchObject({
      status: "done",
      messageId: "msg-1",
      text: "你好呀",
    });
    expect(state.messages[1].toolCalls).toHaveLength(1);
    expect(state.streaming).toBe(false);
    expect(state.activeTurnId).toBeNull();
    expect(state.lastTurnFailed).toBe(false);
  });

  it("取消：本地立即停，拿到首个 delta 后只回填 turnId 不再追加文本", () => {
    useChatStore.getState().beginTurn("讲个长故事");
    useChatStore.getState().cancelCurrentTurn();

    let state = useChatStore.getState();
    expect(state.messages[1].status).toBe("cancelled");
    expect(state.cancelRequested).toBe(true);
    expect(state.streaming).toBe(false);

    useChatStore.getState().attachTurn("turn-late");
    state = useChatStore.getState();
    expect(state.activeTurnId).toBe("turn-late");
    expect(state.messages[1].text).toBe("");
    expect(state.messages[1].status).toBe("cancelled");

    useChatStore.getState().noteCancelled();
    expect(useChatStore.getState().cancelRequested).toBe(false);
  });

  it("服务端 error 标记当前回合失败并保留可读错误", () => {
    useChatStore.getState().beginTurn("在吗");
    useChatStore.getState().applyDelta("turn-2", "我在");
    useChatStore.getState().failCurrentTurn(errorEvent("model_unavailable"));

    const state = useChatStore.getState();
    expect(state.messages[1].status).toBe("error");
    expect(state.messages[1].text).toBe("我在");
    expect(state.messages[1].errorCode).toBe("model_unavailable");
    expect(state.error?.code).toBe("model_unavailable");
    expect(state.error?.label).toContain("模型不可用");
    expect(state.streaming).toBe(false);
    expect(state.lastTurnFailed).toBe(true);
  });

  it("重试复用最后一条用户消息，不重复插入用户气泡", () => {
    useChatStore.getState().beginTurn("再说一次");
    useChatStore.getState().failCurrentTurn(errorEvent("internal_error"));

    const retry = useChatStore.getState().retryBegin();
    expect(retry?.text).toBe("再说一次");

    const state = useChatStore.getState();
    expect(state.messages.filter((message) => message.role === "user")).toHaveLength(1);
    expect(state.messages).toHaveLength(2);
    expect(state.messages[1].status).toBe("streaming");
    expect(state.error).toBeNull();
    expect(state.lastTurnFailed).toBe(false);
  });

  it("断线中断保留已收到文本并标记 interrupted", () => {
    useChatStore.getState().beginTurn("断线测试");
    useChatStore.getState().applyDelta("turn-3", "说到一半");
    useChatStore.getState().interruptCurrentTurn();

    const state = useChatStore.getState();
    expect(state.messages[1]).toMatchObject({ status: "interrupted", text: "说到一半" });
    expect(state.notice).toContain("连接中断");
    expect(state.lastTurnFailed).toBe(true);
    expect(state.streaming).toBe(false);
  });

  it("finishReason=length 时提示回复被截断", () => {
    useChatStore.getState().beginTurn("写长一点");
    useChatStore.getState().applyDelta("turn-len", "写到这里");
    useChatStore
      .getState()
      .finishTurn("turn-len", { messageId: "msg-len", toolCalls: [], finishReason: "length" });

    const state = useChatStore.getState();
    expect(state.messages[1].finishReason).toBe("length");
    expect(state.notice).toContain("已被截断");
    expect(state.lastTurnFailed).toBe(false);
  });

  it("finishReason 缺省为 null，正常结束无截断提示", () => {
    useChatStore.getState().beginTurn("正常");
    useChatStore.getState().applyDelta("turn-ok", "好的");
    useChatStore.getState().finishTurn("turn-ok", { messageId: "msg-ok", toolCalls: [] });

    const state = useChatStore.getState();
    expect(state.messages[1].finishReason).toBeNull();
    expect(state.notice).toBeNull();
  });

  it("取消后迟到的 done 不覆盖最终状态", () => {
    useChatStore.getState().beginTurn("取消后 done");
    useChatStore.getState().cancelCurrentTurn();
    useChatStore.getState().finishTurn("turn-4", { messageId: "msg-late", toolCalls: [] });

    const state = useChatStore.getState();
    expect(state.messages[1].status).toBe("cancelled");
    expect(state.messages[1].messageId).toBeNull();
    expect(state.streaming).toBe(false);
  });

  it("工具状态变成可读提示，回合结束后清空", () => {
    useChatStore.getState().beginTurn("查一下记忆");
    useChatStore.getState().applyDelta("turn-tool", "我先想想");
    useChatStore.getState().noteToolStatus("turn-tool", "memory.search", "running");

    expect(describeToolActivity(useChatStore.getState().toolActivity)).toBe(
      "正在调用工具 memory.search…",
    );

    useChatStore.getState().finishTurn("turn-tool", { messageId: "msg-tool", toolCalls: [] });
    expect(useChatStore.getState().toolActivity).toBeNull();
  });

  it("工具状态映射覆盖运行/成功/失败/未知", () => {
    expect(describeToolActivity(null)).toBeNull();
    expect(describeToolActivity({ turnId: "t", tool: "a", state: "running" })).toBe(
      "正在调用工具 a…",
    );
    expect(describeToolActivity({ turnId: "t", tool: "a", state: "succeeded" })).toBe(
      "工具 a 已完成",
    );
    expect(describeToolActivity({ turnId: "t", tool: "a", state: "failed" })).toBe(
      "工具 a 调用失败，继续生成回复",
    );
    expect(describeToolActivity({ turnId: "t", tool: "a", state: "queued" })).toBe(
      "工具 a：queued",
    );
  });

  it("重试在没有历史输入时返回 null", () => {
    expect(useChatStore.getState().retryBegin()).toBeNull();
  });
});
