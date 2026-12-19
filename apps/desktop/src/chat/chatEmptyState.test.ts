import { describe, expect, it } from "vitest";

import { chatEmptyText, settingsChatState } from "./chatEmptyState";

const EMPTY = {
  base_url: "",
  model: "",
  tools_enabled: false,
  has_api_key: false,
  context_window_tokens: 262144,
  recent_turns: 8,
  proactive_enabled: false,
  proactive_idle_minutes: 180,
  proactive_daily_limit: 2,
  proactive_min_gap_minutes: 120,
  proactive_quiet_start: "23:00",
  proactive_quiet_end: "08:00",
  debug_enabled: false,
};

describe("settingsChatState", () => {
  it("base_url 与 model 都填了才算已配置", () => {
    expect(settingsChatState({ ...EMPTY, base_url: "http://127.0.0.1:1/v1", model: "m" })).toBe(
      "configured",
    );
    expect(settingsChatState({ ...EMPTY, base_url: "http://127.0.0.1:1/v1" })).toBe("missing");
    expect(settingsChatState({ ...EMPTY, model: "m" })).toBe("missing");
    expect(settingsChatState({ ...EMPTY, base_url: "   ", model: "m" })).toBe("missing");
  });

  it("空快照/读取失败按 unknown 处理", () => {
    expect(settingsChatState(null)).toBe("unknown");
  });
});

describe("chatEmptyText", () => {
  it("缺配置提示先去设置，已配置给中性开场", () => {
    expect(chatEmptyText("missing")).toBe("先在设置里填模型服务地址，然后就能开始聊天");
    expect(chatEmptyText("configured")).toBe("说点什么吧");
    expect(chatEmptyText("unknown")).toBe("说点什么吧");
  });
});
