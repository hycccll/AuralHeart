import { describe, expect, it } from "vitest";

import {
  buildSettingsPatch,
  createHttpSettingsRepository,
  DEFAULT_MODEL_SETTINGS,
  describeSettingsError,
  isValidBaseUrl,
  normalizeSnapshot,
  SettingsRequestError,
  validateModelSettings,
  type FetchLike,
  type ModelSettings,
} from "./settings";

const VALID: ModelSettings = {
  ...DEFAULT_MODEL_SETTINGS,
  base_url: "https://example.com/v1",
  model: "demo-model",
  tools_enabled: true,
};

const SNAPSHOT = {
  ...VALID,
  has_api_key: true,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface RecordedCall {
  url: string;
  init?: RequestInit;
}

function fakeFetch(response: Response | Error): { calls: RecordedCall[]; fetchImpl: FetchLike } {
  const calls: RecordedCall[] = [];
  const fetchImpl: FetchLike = (url, init) => {
    calls.push({ url, init });
    if (response instanceof Error) {
      return Promise.reject(response);
    }
    return Promise.resolve(response.clone());
  };
  return { calls, fetchImpl };
}

describe("默认值", () => {
  it("默认配置全部留空，不写死任何地址或模型名（占位只在 UI 文案里）", () => {
    expect(DEFAULT_MODEL_SETTINGS.base_url).toBe("");
    expect(DEFAULT_MODEL_SETTINGS.model).toBe("");
    expect(DEFAULT_MODEL_SETTINGS.tools_enabled).toBe(false);
    expect(DEFAULT_MODEL_SETTINGS.context_window_tokens).toBe(262144);
    expect(DEFAULT_MODEL_SETTINGS.recent_turns).toBe(8);
    expect(DEFAULT_MODEL_SETTINGS.proactive_enabled).toBe(false);
    expect(DEFAULT_MODEL_SETTINGS.proactive_idle_minutes).toBe(180);
    expect(DEFAULT_MODEL_SETTINGS.proactive_daily_limit).toBe(2);
    expect(DEFAULT_MODEL_SETTINGS.proactive_min_gap_minutes).toBe(120);
    expect(DEFAULT_MODEL_SETTINGS.proactive_quiet_start).toBe("23:00");
    expect(DEFAULT_MODEL_SETTINGS.proactive_quiet_end).toBe("08:00");
    expect(DEFAULT_MODEL_SETTINGS.debug_enabled).toBe(false);
  });
});

describe("isValidBaseUrl", () => {
  it("接受 http 与 https 的绝对地址", () => {
    expect(isValidBaseUrl("http://127.0.0.1:47831/v1")).toBe(true);
    expect(isValidBaseUrl("https://example.com/v1")).toBe(true);
    expect(isValidBaseUrl("  https://example.com  ")).toBe(true);
  });

  it("拒绝缺少协议、非 http(s) 或畸形地址", () => {
    expect(isValidBaseUrl("")).toBe(false);
    expect(isValidBaseUrl("example.com/v1")).toBe(false);
    expect(isValidBaseUrl("ftp://example.com")).toBe(false);
    expect(isValidBaseUrl("http://")).toBe(false);
    expect(isValidBaseUrl("ht tp://example.com")).toBe(false);
  });
});

describe("validateModelSettings", () => {
  it("完整合法配置不报错", () => {
    expect(validateModelSettings(VALID)).toEqual({});
  });

  it("base_url 与 model 缺失/非法时给出字段级提示", () => {
    const errors = validateModelSettings({ ...DEFAULT_MODEL_SETTINGS });
    expect(errors.base_url).toContain("请先在设置页填写");
    expect(errors.model).toContain("请先在设置页填写");

    const badUrl = validateModelSettings({ ...VALID, base_url: "example.com" });
    expect(badUrl.base_url).toContain("http(s)://");
    expect(badUrl.model).toBeUndefined();

    const badWindow = validateModelSettings({ ...VALID, context_window_tokens: 512 });
    expect(badWindow.context_window_tokens).toContain("上下文窗口");
    expect(
      validateModelSettings({ ...VALID, context_window_tokens: 2000001 }).context_window_tokens,
    ).toBeDefined();
    expect(validateModelSettings({ ...VALID, context_window_tokens: 1_048_576 })).toEqual({});
    expect(validateModelSettings({ ...VALID, recent_turns: 51 }).recent_turns).toContain(
      "最近对话轮数",
    );
    expect(validateModelSettings({ ...VALID, recent_turns: -1 }).recent_turns).toBeDefined();
    expect(validateModelSettings({ ...VALID, recent_turns: 0 })).toEqual({});
    expect(
      validateModelSettings({ ...VALID, proactive_idle_minutes: 0 }).proactive_idle_minutes,
    ).toBeDefined();
    expect(
      validateModelSettings({ ...VALID, proactive_daily_limit: 21 }).proactive_daily_limit,
    ).toBeDefined();
    expect(validateModelSettings({ ...VALID, proactive_daily_limit: 0 })).toEqual({});
    expect(
      validateModelSettings({ ...VALID, proactive_quiet_start: "25:00" }).proactive_quiet_start,
    ).toBeDefined();
    expect(validateModelSettings({ ...VALID, proactive_quiet_end: "8:00" })).toEqual({});
  });
});

describe("normalizeSnapshot", () => {
  it("规整 GET/PATCH 响应，has_api_key 只认真布尔", () => {
    expect(normalizeSnapshot(SNAPSHOT)).toEqual(SNAPSHOT);
    expect(normalizeSnapshot({ ...SNAPSHOT, has_api_key: "yes" })).toEqual({
      ...SNAPSHOT,
      has_api_key: false,
    });
    expect(normalizeSnapshot({ base_url: 1, model: null, tools_enabled: "true" })).toEqual({
      ...DEFAULT_MODEL_SETTINGS,
      base_url: "",
      model: "",
      tools_enabled: false,
      has_api_key: false,
    });
    expect(
      normalizeSnapshot({ ...SNAPSHOT, context_window_tokens: 1_048_576 }).context_window_tokens,
    ).toBe(1048576);
    expect(
      normalizeSnapshot({ ...SNAPSHOT, context_window_tokens: 12 }).context_window_tokens,
    ).toBe(262144);
    expect(normalizeSnapshot(null)).toEqual({
      ...DEFAULT_MODEL_SETTINGS,
      has_api_key: false,
    });
    expect(normalizeSnapshot({ ...SNAPSHOT, recent_turns: 12 }).recent_turns).toBe(12);
    expect(normalizeSnapshot({ ...SNAPSHOT, recent_turns: 999 }).recent_turns).toBe(8);
    expect(normalizeSnapshot({ ...SNAPSHOT, proactive_enabled: "yes" }).proactive_enabled).toBe(
      false,
    );
    expect(
      normalizeSnapshot({ ...SNAPSHOT, proactive_quiet_start: "bad" }).proactive_quiet_start,
    ).toBe("23:00");
  });
});

describe("buildSettingsPatch", () => {
  it("空密钥/纯空白不发送 api_key（表示不修改服务端原密钥）", () => {
    const empty = buildSettingsPatch(VALID, "");
    expect("api_key" in empty).toBe(false);
    const blank = buildSettingsPatch(VALID, "   ");
    expect("api_key" in blank).toBe(false);
  });

  it("输入新密钥时发送去空白的 api_key", () => {
    const patch = buildSettingsPatch(VALID, "  dummy-key  ");
    expect(patch.api_key).toBe("dummy-key");
  });

  it("url/model 去首尾空白，tools_enabled 原样透传", () => {
    const patch = buildSettingsPatch(
      {
        ...VALID,
        base_url: "  https://example.com/v1  ",
        model: " demo-model ",
      },
      "",
    );
    expect(patch.base_url).toBe("https://example.com/v1");
    expect(patch.model).toBe("demo-model");
    expect(patch.tools_enabled).toBe(true);
  });
});

describe("HTTP 设置仓库", () => {
  it("load 走 GET /settings 并规整快照（不含 api_key 明文）", async () => {
    const { calls, fetchImpl } = fakeFetch(jsonResponse(SNAPSHOT));
    const repository = createHttpSettingsRepository("http://127.0.0.1:8787", fetchImpl);

    const snapshot = await repository.load();

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("http://127.0.0.1:8787/settings");
    expect(calls[0].init?.method).toBe("GET");
    expect(snapshot).toEqual(SNAPSHOT);
    expect("api_key" in snapshot).toBe(false);
  });

  it("save 走 PATCH /settings，body 只含传入字段", async () => {
    const { calls, fetchImpl } = fakeFetch(jsonResponse({ ...SNAPSHOT, has_api_key: false }));
    const repository = createHttpSettingsRepository("http://127.0.0.1:8787/", fetchImpl);

    await repository.save(buildSettingsPatch(VALID, ""));

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("http://127.0.0.1:8787/settings");
    expect(calls[0].init?.method).toBe("PATCH");
    const body = JSON.parse(String(calls[0].init?.body)) as Record<string, unknown>;
    expect(body).toEqual({
      base_url: "https://example.com/v1",
      model: "demo-model",
      tools_enabled: true,
      context_window_tokens: 262144,
      recent_turns: 8,
      proactive_enabled: false,
      proactive_idle_minutes: 180,
      proactive_daily_limit: 2,
      proactive_min_gap_minutes: 120,
      proactive_quiet_start: "23:00",
      proactive_quiet_end: "08:00",
      debug_enabled: false,
    });
    expect("api_key" in body).toBe(false);
  });

  it("输入新密钥时 PATCH body 带上 api_key", async () => {
    const { calls, fetchImpl } = fakeFetch(jsonResponse(SNAPSHOT));
    const repository = createHttpSettingsRepository("http://127.0.0.1:8787", fetchImpl);

    await repository.save(buildSettingsPatch(VALID, "dummy-key"));

    const body = JSON.parse(String(calls[0].init?.body)) as Record<string, unknown>;
    expect(body.api_key).toBe("dummy-key");
  });

  it("422 invalid_settings 转成带错误码的可读异常", async () => {
    const { fetchImpl } = fakeFetch(
      jsonResponse(
        { code: "invalid_settings", message: "base_url 必须以 http:// 或 https:// 开头" },
        422,
      ),
    );
    const repository = createHttpSettingsRepository("http://127.0.0.1:8787", fetchImpl);

    await expect(repository.save(buildSettingsPatch(VALID, ""))).rejects.toMatchObject({
      name: "SettingsRequestError",
      code: "invalid_settings",
      message: "base_url 必须以 http:// 或 https:// 开头",
    });
  });

  it("500 storage_error 也保留服务端文案", async () => {
    const { fetchImpl } = fakeFetch(
      jsonResponse({ code: "storage_error", message: "设置读写失败，请稍后重试" }, 500),
    );
    const repository = createHttpSettingsRepository("http://127.0.0.1:8787", fetchImpl);

    await expect(repository.load()).rejects.toMatchObject({
      code: "storage_error",
      message: "设置读写失败，请稍后重试",
    });
  });

  it("网络失败给出可读的无法连接提示", async () => {
    const { fetchImpl } = fakeFetch(new Error("Failed to fetch"));
    const repository = createHttpSettingsRepository("http://127.0.0.1:8787", fetchImpl);

    await expect(repository.load()).rejects.toBeInstanceOf(SettingsRequestError);
    await expect(repository.load()).rejects.toThrow(/无法连接 core 服务/);
  });
});

describe("describeSettingsError", () => {
  it("带错误码输出，普通异常原样输出", () => {
    expect(
      describeSettingsError(new SettingsRequestError("设置值不合法", "invalid_settings")),
    ).toBe("设置值不合法（invalid_settings）");
    expect(describeSettingsError(new Error("boom"))).toBe("boom");
  });
});
