/**
 * 模型设置（任务 F1：设置页最小版）。
 *
 * P0 现状：后端 B3（`settings.get` / `settings.patch` 的处理器）尚未落地，
 * 因此本模块只做**本机 localStorage** 持久化，接口就绪后只替换
 * `createLocalSettingsRepository` 的实现：
 *
 * - `load()` → 连接建立后发 `settings.get`（§8 没有成功响应消息，需要 B3
 *   补一条 result 消息或改用 HTTP 辅助接口）；
 * - `save()` → 发 `settings.patch`。
 *
 * 字段名沿用任务口径 `base_url` / `api_key` / `model` / `tool_calling`，对应
 * 设计 §10「模型（base_url/key/model/toolCalling）」。
 *
 * 安全：api_key 只写本机存储，不写日志、不进仓库，界面上以 password 输入框
 * 呈现；本文件任何错误信息都不包含密钥内容。
 */

/** 用户自带的 OpenAI 兼容模型服务配置。 */
export interface ModelSettings {
  /** 形如 https://api.openai.com/v1 或 http://127.0.0.1:11434/v1 */
  base_url: string;
  /** API 密钥；本地推理服务可留空 */
  api_key: string;
  /** 模型名，如 gpt-4o-mini / qwen2.5 */
  model: string;
  /** 是否允许模型调用工具（memory.search 等） */
  tool_calling: boolean;
}

/** localStorage 键名；改结构时一并升版本。 */
export const SETTINGS_STORAGE_KEY = "auralheart.settings.v1";

export const DEFAULT_MODEL_SETTINGS: ModelSettings = {
  base_url: "",
  api_key: "",
  model: "",
  tool_calling: false,
};

/** 设置页只需要的最小存储面，便于单测注入假实现。 */
export interface SettingsStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export type SettingsField = keyof ModelSettings;

export type SettingsErrors = Partial<Record<SettingsField, string>>;

/** base_url 必须是 http(s):// 开头的绝对地址（允许端口与路径）。 */
export function isValidBaseUrl(value: string): boolean {
  const trimmed = value.trim();
  if (!/^https?:\/\//i.test(trimmed)) {
    return false;
  }
  try {
    const url = new URL(trimmed);
    return (url.protocol === "http:" || url.protocol === "https:") && url.hostname.length > 0;
  } catch {
    return false;
  }
}

/**
 * 保存前校验：返回空对象表示通过。
 * `api_key` 允许留空——本地推理服务（Ollama / vLLM 等）通常不校验密钥。
 */
export function validateModelSettings(settings: ModelSettings): SettingsErrors {
  const errors: SettingsErrors = {};
  if (settings.base_url.trim().length === 0) {
    errors.base_url = "请填写模型服务的 base_url";
  } else if (!isValidBaseUrl(settings.base_url)) {
    errors.base_url = "base_url 必须形如 http(s)://host[:port][/path]";
  }
  if (settings.model.trim().length === 0) {
    errors.model = "请填写模型名，例如 gpt-4o-mini";
  }
  return errors;
}

export function hasSettingsErrors(errors: SettingsErrors): boolean {
  return Object.keys(errors).length > 0;
}

function asString(value: unknown, fallback: string): string {
  return typeof value === "string" ? value : fallback;
}

/** 把持久化内容规整成完整设置：缺字段用默认值，类型不符忽略。 */
export function normalizeModelSettings(raw: unknown): ModelSettings {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return { ...DEFAULT_MODEL_SETTINGS };
  }
  const record = raw as Record<string, unknown>;
  return {
    base_url: asString(record.base_url, DEFAULT_MODEL_SETTINGS.base_url),
    api_key: asString(record.api_key, DEFAULT_MODEL_SETTINGS.api_key),
    model: asString(record.model, DEFAULT_MODEL_SETTINGS.model),
    tool_calling:
      typeof record.tool_calling === "boolean"
        ? record.tool_calling
        : DEFAULT_MODEL_SETTINGS.tool_calling,
  };
}

export interface SettingsLoadResult {
  settings: ModelSettings;
  /** stored：本机已有配置；defaults：首次运行或读取失败 */
  source: "stored" | "defaults";
  /** 读取失败的可读原因（JSON 损坏、存储不可用）；不含任何密钥内容 */
  error: string | null;
}

export interface SettingsRepository {
  load(): SettingsLoadResult;
  /** 保存失败抛错，由 UI 展示可读信息 */
  save(settings: ModelSettings): void;
}

export function createLocalSettingsRepository(storage: SettingsStorage): SettingsRepository {
  return {
    load() {
      let rawText: string | null;
      try {
        rawText = storage.getItem(SETTINGS_STORAGE_KEY);
      } catch {
        return {
          settings: { ...DEFAULT_MODEL_SETTINGS },
          source: "defaults",
          error: "本机存储不可用，无法读取设置",
        };
      }
      if (rawText === null || rawText.trim().length === 0) {
        return { settings: { ...DEFAULT_MODEL_SETTINGS }, source: "defaults", error: null };
      }
      try {
        const parsed: unknown = JSON.parse(rawText);
        return { settings: normalizeModelSettings(parsed), source: "stored", error: null };
      } catch {
        return {
          settings: { ...DEFAULT_MODEL_SETTINGS },
          source: "defaults",
          error: "已保存的设置不是合法 JSON，已回退到默认值",
        };
      }
    },
    save(settings) {
      // 只持久化白名单字段，避免把界面临时状态带进存储。
      const payload = JSON.stringify(normalizeModelSettings(settings));
      try {
        storage.setItem(SETTINGS_STORAGE_KEY, payload);
      } catch {
        throw new Error("保存失败：本机存储不可用（可能是隐私模式或空间不足）");
      }
    },
  };
}

/** 内存兜底：没有 window（测试 / 非浏览器环境）时使用。 */
export function createMemoryStorage(): SettingsStorage {
  const map = new Map<string, string>();
  return {
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => {
      map.set(key, value);
    },
  };
}

export function defaultSettingsStorage(): SettingsStorage {
  if (typeof window !== "undefined" && window.localStorage) {
    return window.localStorage;
  }
  return createMemoryStorage();
}

/** 应用默认使用的仓库；设置页 `SettingsView` 通过 props 注入便于替换。 */
export const settingsRepository: SettingsRepository =
  createLocalSettingsRepository(defaultSettingsStorage());
