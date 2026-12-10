import { beforeEach, describe, expect, it } from "vitest";

import { MOOD_LABELS, useAppStore } from "./appStore";

/**
 * store 冒烟测试：为 T0-5 的 vitest 流水线提供一条真实用例，
 * 同时固定「打招呼会推进情绪轮换」这一前端骨架行为。
 */
describe("useAppStore.greet", () => {
  beforeEach(() => {
    useAppStore.setState({ mood: "calm", turns: 0, lastGreetingAt: null });
  });

  it("推进情绪轮换并累计打招呼次数", () => {
    useAppStore.getState().greet();

    const state = useAppStore.getState();
    expect(state.turns).toBe(1);
    expect(state.mood).toBe("warm");
    expect(state.lastGreetingAt).toBeTypeOf("number");
    expect(MOOD_LABELS[state.mood]).toBe("温和");
  });

  it("三轮后回到初始情绪", () => {
    const { greet } = useAppStore.getState();
    greet();
    greet();
    greet();

    expect(useAppStore.getState().mood).toBe("calm");
    expect(useAppStore.getState().turns).toBe(3);
  });
});
