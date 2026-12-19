import { beforeEach, describe, expect, it } from "vitest";

import { describeWsError, type WsErrorEvent } from "../api/wsClient";
import { describeToolActivity, useChatStore } from "./chatStore";

function errorEvent(
  code: "model_unavailable" | "internal_error" = "model_unavailable",
): WsErrorEvent {
  return describeWsError(code, "测试错误", true);
}

const store = () => useChatStore.getState();

describe("useChatStore（多条输入 + 多气泡）", () => {
  beforeEach(() => {
    useChatStore.getState().reset();
  });

  it("发送只插入用户消息；生成中仍可继续发送", () => {
    const first = store().beginTurn("  你好  ");
    expect(first).not.toBeNull();
    expect(store().beginTurn("   ")).toBeNull();

    let state = store();
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0]).toMatchObject({
      role: "user",
      text: "你好",
      status: "done",
      turnId: null,
    });
    expect(state.streaming).toBe(true);
    expect(state.awaitingFirstDelta).toBe(true);

    const second = store().beginTurn("还在吗");
    expect(second).not.toBeNull();
    state = store();
    expect(state.messages.map((message) => message.text)).toEqual(["你好", "还在吗"]);
    expect(state.streaming).toBe(true);
    expect(state.lastUserText).toBe("还在吗");
  });

  it("chat.accepted 回填本批用户消息的 turnId 与 messageId", () => {
    store().beginTurn("第一条");
    store().beginTurn("第二条");
    store().attachTurn("turn-1", ["srv-1", "srv-2"]);

    const state = store();
    expect(state.messages.map((message) => message.messageId)).toEqual(["srv-1", "srv-2"]);
    expect(state.messages.every((message) => message.turnId === "turn-1")).toBe(true);
    expect(state.activeTurnId).toBe("turn-1");
    expect(state.awaitingFirstDelta).toBe(false);
    expect(state.streaming).toBe(true);
  });

  it("delta 按 messageId 开气泡；新气泡让上一条收尾；done 结束本轮", () => {
    store().beginTurn("你好");
    store().attachTurn("turn-1", ["u-1"]);
    store().applyDelta("turn-1", "msg-1", 0, "第一");
    store().applyDelta("turn-1", "msg-1", 0, "句");
    expect(store().messages).toHaveLength(2);
    expect(store().messages[1]).toMatchObject({
      role: "assistant",
      text: "第一句",
      status: "streaming",
      bubbleIndex: 0,
      messageId: "msg-1",
    });

    store().applyDelta("turn-1", "msg-2", 1, "第二句");
    let state = store();
    expect(state.messages).toHaveLength(3);
    expect(state.messages[1]).toMatchObject({ status: "done", text: "第一句" });
    expect(state.messages[2]).toMatchObject({
      text: "第二句",
      status: "streaming",
      bubbleIndex: 1,
      messageId: "msg-2",
    });

    store().finishTurn("turn-1", {
      messageId: "msg-2",
      messageIds: ["msg-1", "msg-2"],
      toolCalls: [{ name: "memory.search" }],
      finishReason: "stop",
    });
    state = store();
    expect(state.messages[1].status).toBe("done");
    expect(state.messages[1].toolCalls).toEqual([]);
    expect(state.messages[2]).toMatchObject({
      status: "done",
      finishReason: "stop",
      toolCalls: [{ name: "memory.search" }],
    });
    expect(state.streaming).toBe(false);
    expect(state.activeTurnId).toBeNull();
    expect(state.lastTurnFailed).toBe(false);
  });

  it("生成中再发：当前回合 done 后仍等待下一批 accepted", () => {
    store().beginTurn("第一条");
    store().attachTurn("turn-1", ["u-1"]);
    store().applyDelta("turn-1", "msg-1", 0, "回");
    store().beginTurn("第二条");
    expect(store().messages.at(-1)).toMatchObject({ role: "user", turnId: null });

    store().finishTurn("turn-1", { messageId: "msg-1", messageIds: ["msg-1"], toolCalls: [] });
    let state = store();
    expect(state.streaming).toBe(true);
    expect(state.awaitingFirstDelta).toBe(true);
    expect(state.activeTurnId).toBeNull();

    store().attachTurn("turn-2", ["u-2"]);
    state = store();
    expect(state.activeTurnId).toBe("turn-2");
    expect(state.messages.at(-1)).toMatchObject({ turnId: "turn-2", messageId: "u-2" });
    expect(state.awaitingFirstDelta).toBe(false);
  });

  it("空回复 done 也保留一个空气泡", () => {
    store().beginTurn("在吗");
    store().attachTurn("turn-1", ["u-1"]);
    store().finishTurn("turn-1", { messageId: "msg-empty", messageIds: [], toolCalls: [] });

    let state = store();
    expect(state.messages).toHaveLength(2);
    expect(state.messages[1]).toMatchObject({
      role: "assistant",
      text: "",
      status: "done",
      messageId: "msg-empty",
    });
    expect(state.streaming).toBe(false);
    state = store();
  });

  it("取消：有气泡标 cancelled；提前取消在 accepted 后仍会补发取消", () => {
    store().beginTurn("长故事");
    store().attachTurn("turn-1", ["u-1"]);
    store().applyDelta("turn-1", "msg-1", 0, "说到一半");
    store().cancelCurrentTurn();

    let state = store();
    expect(state.messages[1].status).toBe("cancelled");
    expect(state.cancelRequested).toBe(true);
    expect(state.streaming).toBe(false);
    store().noteCancelled();
    expect(store().cancelRequested).toBe(false);

    store().reset();
    store().beginTurn("还没 accepted 就取消");
    store().cancelCurrentTurn();
    expect(store().cancelRequested).toBe(true);
    store().attachTurn("turn-2", ["u-2"]);
    expect(store().activeTurnId).toBe("turn-2");
    expect(store().cancelRequested).toBe(true);
    store().noteCancelled();
    state = store();
    expect(state.cancelRequested).toBe(false);
    expect(state.streaming).toBe(false);
  });

  it("服务端 error 标记当前回合失败；没有气泡时给一个失败占位", () => {
    store().beginTurn("在吗");
    store().attachTurn("turn-1", ["u-1"]);
    store().applyDelta("turn-1", "msg-1", 0, "我在");
    store().failCurrentTurn(errorEvent("model_unavailable"));

    let state = store();
    expect(state.messages[1].status).toBe("error");
    expect(state.messages[1].text).toBe("我在");
    expect(state.messages[1].errorCode).toBe("model_unavailable");
    expect(state.error?.code).toBe("model_unavailable");
    expect(state.streaming).toBe(false);
    expect(state.lastTurnFailed).toBe(true);

    store().reset();
    store().beginTurn("还没回");
    store().attachTurn("turn-2", ["u-2"]);
    store().failCurrentTurn(errorEvent("model_unavailable"));
    state = store();
    expect(state.messages).toHaveLength(2);
    expect(state.messages[1]).toMatchObject({ role: "assistant", status: "error" });
  });

  it("重试复用最后一条用户消息，不重复插入用户气泡", () => {
    store().beginTurn("再说一次");
    store().attachTurn("turn-1", ["u-1"]);
    store().failCurrentTurn(errorEvent("internal_error"));

    const retry = store().retryBegin();
    expect(retry?.text).toBe("再说一次");

    const state = store();
    expect(state.messages.filter((message) => message.role === "user")).toHaveLength(1);
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0].turnId).toBeNull();
    expect(state.streaming).toBe(true);
    expect(state.awaitingFirstDelta).toBe(true);
    expect(state.error).toBeNull();
    expect(state.lastTurnFailed).toBe(false);
  });

  it("断线中断保留已收到文本并标记 interrupted", () => {
    store().beginTurn("断线测试");
    store().attachTurn("turn-1", ["u-1"]);
    store().applyDelta("turn-1", "msg-1", 0, "说到一半");
    store().interruptCurrentTurn();

    const state = store();
    expect(state.messages[1]).toMatchObject({ status: "interrupted", text: "说到一半" });
    expect(state.notice).toContain("连接中断");
    expect(state.lastTurnFailed).toBe(true);
    expect(state.streaming).toBe(false);
  });

  it("finishReason=length 时提示回复被截断", () => {
    store().beginTurn("写长一点");
    store().attachTurn("turn-len", ["u-1"]);
    store().applyDelta("turn-len", "msg-len", 0, "写到这里");
    store().finishTurn("turn-len", {
      messageId: "msg-len",
      messageIds: ["msg-len"],
      toolCalls: [],
      finishReason: "length",
    });

    let state = store();
    expect(state.messages[1].finishReason).toBe("length");
    expect(state.notice).toContain("已被截断");
    expect(state.lastTurnFailed).toBe(false);

    store().reset();
    store().beginTurn("正常");
    store().attachTurn("turn-ok", ["u-ok"]);
    store().applyDelta("turn-ok", "msg-ok", 0, "好的");
    store().finishTurn("turn-ok", {
      messageId: "msg-ok",
      messageIds: ["msg-ok"],
      toolCalls: [],
    });
    state = store();
    expect(state.messages[1].finishReason).toBeNull();
    expect(state.notice).toBeNull();
  });

  it("工具状态变成可读提示，回合结束后清空", () => {
    store().beginTurn("查一下记忆");
    store().attachTurn("turn-tool", ["u-tool"]);
    store().applyDelta("turn-tool", "msg-tool", 0, "我先想想");
    store().noteToolStatus("turn-tool", "memory.search", "running");
    expect(describeToolActivity(store().toolActivity)).toBe("正在调用工具 memory.search…");

    store().finishTurn("turn-tool", {
      messageId: "msg-tool",
      messageIds: ["msg-tool"],
      toolCalls: [],
    });
    expect(store().toolActivity).toBeNull();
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
    expect(store().retryBegin()).toBeNull();
  });
});
