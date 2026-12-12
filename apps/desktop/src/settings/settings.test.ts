import { describe, expect, it } from "vitest";

import {
  createLocalSettingsRepository,
  createMemoryStorage,
  DEFAULT_MODEL_SETTINGS,
  hasSettingsErrors,
  isValidBaseUrl,
  normalizeModelSettings,
  SETTINGS_STORAGE_KEY,
  validateModelSettings,
  type ModelSettings,
  type SettingsStorage,
} from "./settings";

const VALID: ModelSettings = {
  base_url: "https://api.example.com/v1",
  api_key: "sk-test-not-real",
  model: "demo-model",
  tool_calling: true,
};

function repositoryWith(initial: string | null): {
  repository: ReturnType<typeof createLocalSettingsRepository>;
  storage: SettingsStorage;
} {
  const storage = createMemoryStorage();
  if (initial !== null) {
    storage.setItem(SETTINGS_STORAGE_KEY, initial);
  }
  return { repository: createLocalSettingsRepository(storage), storage };
}

describe("默认值", () => {
  it("默认配置全部留空，不写死任何地址或模型名（占位只在 UI 文案里）", () => {
    expect(DEFAULT_MODEL_SETTINGS.base_url).toBe("");
    expect(DEFAULT_MODEL_SETTINGS.model).toBe("");
    expect(DEFAULT_MODEL_SETTINGS.api_key).toBe("");
    expect(DEFAULT_MODEL_SETTINGS.tool_calling).toBe(false);
  });
});

describe("isValidBaseUrl", () => {
  it("接受 http 与 https 的绝对地址", () => {
    expect(isValidBaseUrl("http://127.0.0.1:11434/v1")).toBe(true);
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
  it("完整合法配置不报错（api_key 可空）", () => {
    expect(validateModelSettings(VALID)).toEqual({});
    expect(validateModelSettings({ ...VALID, api_key: "" })).toEqual({});
  });

  it("base_url 与 model 缺失/非法时给出字段级提示", () => {
    const errors = validateModelSettings({ ...DEFAULT_MODEL_SETTINGS });
    expect(errors.base_url).toContain("请填写");
    expect(errors.model).toContain("请填写");
    expect(hasSettingsErrors(errors)).toBe(true);

    const badUrl = validateModelSettings({ ...VALID, base_url: "example.com" });
    expect(badUrl.base_url).toContain("http(s)://");
    expect(badUrl.model).toBeUndefined();
  });
});

describe("normalizeModelSettings", () => {
  it("保留白名单字段，忽略未知字段与非字符串值", () => {
    const normalized = normalizeModelSettings({
      base_url: "https://example.com/v1",
      api_key: 123,
      model: "m",
      tool_calling: "yes",
      evil: "x",
    });
    expect(normalized).toEqual({
      base_url: "https://example.com/v1",
      api_key: "",
      model: "m",
      tool_calling: false,
    });
    expect("evil" in normalized).toBe(false);
  });

  it("非对象输入回退默认值", () => {
    expect(normalizeModelSettings(null)).toEqual(DEFAULT_MODEL_SETTINGS);
    expect(normalizeModelSettings([1, 2])).toEqual(DEFAULT_MODEL_SETTINGS);
  });
});

describe("本地设置仓库", () => {
  it("首次读取得到默认值且标记为 defaults", () => {
    const { repository } = repositoryWith(null);
    const loaded = repository.load();
    expect(loaded.source).toBe("defaults");
    expect(loaded.settings).toEqual(DEFAULT_MODEL_SETTINGS);
    expect(loaded.error).toBeNull();
  });

  it("保存后刷新（重新 load）仍在，密钥不丢", () => {
    const { repository, storage } = repositoryWith(null);
    repository.save(VALID);

    // 模拟刷新：从同一份存储重建仓库。
    const reloaded = createLocalSettingsRepository(storage).load();
    expect(reloaded.source).toBe("stored");
    expect(reloaded.settings).toEqual(VALID);
    expect(reloaded.settings.api_key).toBe(VALID.api_key);
  });

  it("损坏的 JSON 回退默认值并给出可读原因", () => {
    const { repository } = repositoryWith("{ not json");
    const loaded = repository.load();
    expect(loaded.source).toBe("defaults");
    expect(loaded.settings).toEqual(DEFAULT_MODEL_SETTINGS);
    expect(loaded.error).toContain("JSON");
  });

  it("存储写入失败时抛出可读错误", () => {
    const failing: SettingsStorage = {
      getItem: () => null,
      setItem: () => {
        throw new Error("quota");
      },
    };
    const repository = createLocalSettingsRepository(failing);
    expect(() => repository.save(VALID)).toThrow(/保存失败/);
  });

  it("存储读取失败时返回默认值并在 error 里说明", () => {
    const failing: SettingsStorage = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => undefined,
    };
    const loaded = createLocalSettingsRepository(failing).load();
    expect(loaded.source).toBe("defaults");
    expect(loaded.error).toContain("本机存储不可用");
  });
});
