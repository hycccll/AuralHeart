/**
 * 模型设置（F1 + T7-2b）。
 *
 * 存储已从 localStorage 切换到 core 的 **HTTP 辅助接口**：§8 只有 C→S 的
 * `settings.get/patch`、没有 S→C 成功响应，所以 B3 按 `docs/协议消息说明.md`
 * §6-2 的备选方案提供：
 *
 * - 读：`GET /settings` → `{base_url, model, tools_enabled, has_api_key}`
 * - 写：`PATCH /settings` → `{base_url?, model?, api_key?, tools_enabled?}`，
 *   返回更新后的同一份快照。
 *
 * 安全约定（api_key 只写不读）：
 * - `GET /settings` 永远不返回明文，只给 `has_api_key`；
 * - 保存时只有用户**输入了新值**才发送 `api_key`；留空表示不修改原密钥。
 *
 * 字段名与后端一致（`tools_enabled`）；旧口径 `tool_calling` 只在设置页文案里
 * 以「工具调用开关」出现，不再作为存储字段。
 */
import { coreBaseUrl } from "../api/client";

/** 可由用户编辑的模型设置。 */
export interface ModelSettings {
  /** 形如 http(s)://host[:port][/path]；默认留空，不使用任何内置地址 */
  base_url: string;
  /** 模型名；默认留空，占位提示只是输入示例 */
  model: string;
  /** 是否允许模型调用工具（后端字段 tools_enabled） */
  tools_enabled: boolean;
  /** 上下文窗口（token）；按接入模型能力选，默认 256k */
  context_window_tokens: number;
  /** 携带的最近对话轮数；默认 8 轮，控制每轮 token 成本 */
  recent_turns: number;
}

/** 上下文窗口可选档位；设置页另有自定义。 */
export const CONTEXT_WINDOW_OPTIONS = [32768, 65536, 131072, 262144, 524288, 1048576] as const;
export const DEFAULT_CONTEXT_WINDOW_TOKENS = 262144;
export const MIN_CONTEXT_WINDOW_TOKENS = 1024;
export const MAX_CONTEXT_WINDOW_TOKENS = 2_000_000;
export const DEFAULT_RECENT_TURNS = 8;
export const MIN_RECENT_TURNS = 0;
export const MAX_RECENT_TURNS = 50;

/** `GET /settings` 返回的快照：不含 api_key 明文。 */
export interface SettingsSnapshot extends ModelSettings {
  /** 服务端是否已保存 api_key；true 时界面不显示明文，只显示「已保存」 */
  has_api_key: boolean;
}

/** `PATCH /settings` 的部分更新载荷。 */
export interface SettingsPatch {
  base_url?: string;
  model?: string;
  /** 只在用户输入新密钥时发送；留空不修改 */
  api_key?: string;
  tools_enabled?: boolean;
  context_window_tokens?: number;
  recent_turns?: number;
}

export const DEFAULT_MODEL_SETTINGS: ModelSettings = {
  base_url: "",
  model: "",
  tools_enabled: false,
  context_window_tokens: DEFAULT_CONTEXT_WINDOW_TOKENS,
  recent_turns: DEFAULT_RECENT_TURNS,
};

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

/** 保存前校验：返回空对象表示通过。密钥不在这里校验（只写不读）。 */
export function validateModelSettings(settings: ModelSettings): SettingsErrors {
  const errors: SettingsErrors = {};
  if (settings.base_url.trim().length === 0) {
    errors.base_url = "请先在设置页填写模型服务的 base_url";
  } else if (!isValidBaseUrl(settings.base_url)) {
    errors.base_url = "base_url 必须形如 http(s)://host[:port][/path]";
  }
  if (settings.model.trim().length === 0) {
    errors.model = "请先在设置页填写模型名（使用服务端提供的模型 ID）";
  }
  if (
    !Number.isInteger(settings.context_window_tokens) ||
    settings.context_window_tokens < MIN_CONTEXT_WINDOW_TOKENS ||
    settings.context_window_tokens > MAX_CONTEXT_WINDOW_TOKENS
  ) {
    errors.context_window_tokens = `上下文窗口必须是 ${MIN_CONTEXT_WINDOW_TOKENS}–${MAX_CONTEXT_WINDOW_TOKENS} 之间的整数（token）`;
  }
  if (
    !Number.isInteger(settings.recent_turns) ||
    settings.recent_turns < MIN_RECENT_TURNS ||
    settings.recent_turns > MAX_RECENT_TURNS
  ) {
    errors.recent_turns = `最近对话轮数必须是 ${MIN_RECENT_TURNS}–${MAX_RECENT_TURNS} 之间的整数`;
  }
  return errors;
}

export function hasSettingsErrors(errors: SettingsErrors): boolean {
  return Object.keys(errors).length > 0;
}

function asString(value: unknown, fallback: string): string {
  return typeof value === "string" ? value : fallback;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 256k 这类可读标签；非整数档位显示原数值。 */
export function contextWindowLabel(tokens: number): string {
  if (tokens >= 1048576 && tokens % 1048576 === 0) {
    return `${tokens / 1048576}M`;
  }
  if (tokens >= 1024 && tokens % 1024 === 0) {
    return `${tokens / 1024}k`;
  }
  return String(tokens);
}

function asContextWindow(value: unknown): number {
  return typeof value === "number" &&
    Number.isInteger(value) &&
    value >= MIN_CONTEXT_WINDOW_TOKENS &&
    value <= MAX_CONTEXT_WINDOW_TOKENS
    ? value
    : DEFAULT_CONTEXT_WINDOW_TOKENS;
}

function asRecentTurns(value: unknown): number {
  return typeof value === "number" &&
    Number.isInteger(value) &&
    value >= MIN_RECENT_TURNS &&
    value <= MAX_RECENT_TURNS
    ? value
    : DEFAULT_RECENT_TURNS;
}

/** 把 `GET/PATCH /settings` 的响应规整成快照；缺字段用空值，类型不符忽略。 */
export function normalizeSnapshot(raw: unknown): SettingsSnapshot {
  if (!isRecord(raw)) {
    return { ...DEFAULT_MODEL_SETTINGS, has_api_key: false };
  }
  return {
    base_url: asString(raw.base_url, ""),
    model: asString(raw.model, ""),
    tools_enabled: typeof raw.tools_enabled === "boolean" ? raw.tools_enabled : false,
    has_api_key: raw.has_api_key === true,
    context_window_tokens: asContextWindow(raw.context_window_tokens),
    recent_turns: asRecentTurns(raw.recent_turns),
  };
}

/**
 * 组装 PATCH 载荷：
 * - base_url / model 去首尾空白；
 * - `api_key` **只有输入非空才带上**，留空表示保留服务端原密钥。
 */
export function buildSettingsPatch(settings: ModelSettings, apiKeyInput: string): SettingsPatch {
  const patch: SettingsPatch = {
    base_url: settings.base_url.trim(),
    model: settings.model.trim(),
    tools_enabled: settings.tools_enabled,
    context_window_tokens: settings.context_window_tokens,
    recent_turns: settings.recent_turns,
  };
  const apiKey = apiKeyInput.trim();
  if (apiKey.length > 0) {
    patch.api_key = apiKey;
  }
  return patch;
}

/** 设置接口返回的可读错误（对应协议错误码 invalid_settings / storage_error）。 */
export class SettingsRequestError extends Error {
  readonly code: string;

  constructor(message: string, code = "storage_error") {
    super(message);
    this.name = "SettingsRequestError";
    this.code = code;
  }
}

/** 注入用 fetch 类型（测试传假实现）。 */
export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export interface SettingsRepository {
  load(): Promise<SettingsSnapshot>;
  save(patch: SettingsPatch): Promise<SettingsSnapshot>;
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function throwResponseError(response: Response, fallback: string): Promise<never> {
  let code = "storage_error";
  let message = `${fallback}（HTTP ${response.status}）`;
  try {
    const body: unknown = await response.json();
    if (isRecord(body)) {
      if (typeof body.code === "string" && body.code.length > 0) {
        code = body.code;
      }
      if (typeof body.message === "string" && body.message.length > 0) {
        message = body.message;
      }
    }
  } catch {
    // 响应不是 JSON：保留 HTTP 状态兜底文案。
  }
  throw new SettingsRequestError(message, code);
}

const defaultFetch: FetchLike = (input, init) => fetch(input, init);

/**
 * 基于 core HTTP 接口的设置仓库。
 * `baseUrl` 默认取 `coreBaseUrl()`（VITE_CORE_BASE_URL 可覆盖）。
 */
export function createHttpSettingsRepository(
  baseUrl: string = coreBaseUrl(),
  fetchImpl: FetchLike = defaultFetch,
): SettingsRepository {
  const root = baseUrl.replace(/\/+$/, "");
  const url = `${root}/settings`;

  return {
    async load() {
      let response: Response;
      try {
        response = await fetchImpl(url, {
          method: "GET",
          headers: { Accept: "application/json" },
        });
      } catch (error) {
        throw new SettingsRequestError(
          `无法连接 core 服务（GET /settings）：${errorText(error)}`,
          "storage_error",
        );
      }
      if (!response.ok) {
        await throwResponseError(response, "读取设置失败");
      }
      return normalizeSnapshot(await response.json());
    },

    async save(patch) {
      let response: Response;
      try {
        response = await fetchImpl(url, {
          method: "PATCH",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(patch),
        });
      } catch (error) {
        throw new SettingsRequestError(
          `无法连接 core 服务（PATCH /settings）：${errorText(error)}`,
          "storage_error",
        );
      }
      if (!response.ok) {
        await throwResponseError(response, "保存设置失败");
      }
      return normalizeSnapshot(await response.json());
    },
  };
}

/** 把任意异常转成可读文案；SettingsRequestError 附带错误码。 */
export function describeSettingsError(error: unknown): string {
  if (error instanceof SettingsRequestError) {
    return `${error.message}（${error.code}）`;
  }
  return error instanceof Error ? error.message : String(error);
}

/** 应用默认仓库：HTTP `GET/PATCH /settings`。 */
export const settingsRepository: SettingsRepository = createHttpSettingsRepository();
