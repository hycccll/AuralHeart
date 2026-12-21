import { beforeEach, describe, expect, it } from "vitest";

import { INITIAL_WORLD_STATE, useWorldStore } from "./worldStore";

beforeEach(() => {
  useWorldStore.getState().reset();
});

describe("worldStore (澄音自己房间的只读镜像)", () => {
  it("starts with the lamp off", () => {
    const state = useWorldStore.getState();
    expect(state.lampOn).toBe(false);
    expect(state.actionSerial).toBe(0);
    expect(state.lastActionId).toBeNull();
    expect(INITIAL_WORLD_STATE.lampOn).toBe(false);
  });

  it("applies a world.snapshot from the server", () => {
    useWorldStore.getState().applySnapshot({
      lampOn: true,
      lampChangedAt: "2026-12-21T12:30:00+00:00",
      lampReason: "天黑了，书桌这边有点暗，把台灯打开吧",
      lampChangedBy: "tick",
      updatedAt: "2026-12-21T12:30:00+00:00",
    });
    const state = useWorldStore.getState();
    expect(state.lampOn).toBe(true);
    expect(state.lampChangedBy).toBe("tick");
    expect(state.lampReason).toContain("台灯");
    expect(state.lampChangedAt).toBe("2026-12-21T12:30:00+00:00");
    expect(state.actionSerial).toBe(0); // snapshot 不是一次新动作
  });

  it("applies a lamp action.start and bumps the action serial", () => {
    useWorldStore.getState().applyAction({
      actionId: "act-1",
      kind: "lamp",
      value: true,
      reason: "确实有点暗",
      source: "dialogue",
      at: "2026-12-21T14:00:00+00:00",
    });
    let state = useWorldStore.getState();
    expect(state.lampOn).toBe(true);
    expect(state.lastActionId).toBe("act-1");
    expect(state.lastActionKind).toBe("lamp");
    expect(state.actionSerial).toBe(1);
    expect(state.lampChangedBy).toBe("dialogue");

    useWorldStore.getState().applyAction({
      actionId: "act-2",
      kind: "lamp",
      value: false,
      reason: "夜深了",
      source: "tick",
      at: "2026-12-21T15:30:00+00:00",
    });
    state = useWorldStore.getState();
    expect(state.lampOn).toBe(false);
    expect(state.actionSerial).toBe(2);
    expect(state.lastActionId).toBe("act-2");
  });

  it("ignores unknown or malformed action payloads", () => {
    useWorldStore.getState().applyAction({ actionId: "x", kind: "curtain", value: true });
    useWorldStore.getState().applyAction({ actionId: "y", kind: "lamp", value: "yes" });
    const state = useWorldStore.getState();
    expect(state.lampOn).toBe(false);
    expect(state.actionSerial).toBe(0);
    expect(state.lastActionId).toBeNull();
  });

  it("snapshot after action keeps lastActionId/serial", () => {
    useWorldStore.getState().applyAction({
      actionId: "act-1",
      kind: "lamp",
      value: true,
      reason: "自己开的",
      source: "dialogue",
      at: "2026-12-21T14:00:00+00:00",
    });
    useWorldStore
      .getState()
      .applySnapshot({ lampOn: true, lampChangedAt: "x", lampChangedBy: "dialogue" });
    expect(useWorldStore.getState().lastActionId).toBe("act-1");
    expect(useWorldStore.getState().actionSerial).toBe(1);
  });
});
