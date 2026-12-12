import { useEffect, useState, type FormEvent } from "react";

import {
  buildSettingsPatch,
  describeSettingsError,
  hasSettingsErrors,
  settingsRepository,
  validateModelSettings,
  type ModelSettings,
  type SettingsErrors,
  type SettingsRepository,
  type SettingsSnapshot,
} from "../settings/settings";

export interface SettingsViewProps {
  /** 测试/后续替换实现；默认走 core 的 GET/PATCH /settings。 */
  repository?: SettingsRepository;
}

type Notice = { tone: "ok" | "error"; text: string };

type EditableField = "base_url" | "model";

type LoadPhase = "loading" | "ready" | "error";

const INPUT_CLASS =
  "w-full rounded-lg border border-night-700 bg-night-950/80 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-glow-400/70 focus:outline-none focus:ring-1 focus:ring-glow-400/40 disabled:opacity-50";

/**
 * 设置页（F1 + T7-2b）。
 *
 * 读写都走 core 的 HTTP 接口：打开时 `GET /settings`，保存时 `PATCH /settings`。
 * 字段顺序按产品口径：base_url（首位、醒目）→ model → api_key → 工具调用开关。
 * api_key 只写不读：GET 只回 `has_api_key`，输入框永远不回显明文，留空保存表示
 * 不修改原密钥。
 */
export default function SettingsView({ repository = settingsRepository }: SettingsViewProps) {
  const [form, setForm] = useState<ModelSettings>({
    base_url: "",
    model: "",
    tools_enabled: false,
  });
  /** 用户本次输入的新密钥；提交成功后清空，界面只保留「已保存」占位。 */
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [hasApiKey, setHasApiKey] = useState(false);
  /** 服务端当前生效的快照（读取或保存后更新）。 */
  const [active, setActive] = useState<SettingsSnapshot | null>(null);
  const [phase, setPhase] = useState<LoadPhase>("loading");
  const [reloadToken, setReloadToken] = useState(0);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<SettingsErrors>({});
  /** 失焦过的字段才展示即时校验，避免刚打开就满屏红字。 */
  const [touched, setTouched] = useState<Record<EditableField, boolean>>({
    base_url: false,
    model: false,
  });
  const [notice, setNotice] = useState<Notice | null>(null);

  const busy = phase === "loading" || saving;

  useEffect(() => {
    let cancelled = false;
    setPhase("loading");
    setNotice(null);
    repository
      .load()
      .then((snapshot) => {
        if (cancelled) {
          return;
        }
        setForm({
          base_url: snapshot.base_url,
          model: snapshot.model,
          tools_enabled: snapshot.tools_enabled,
        });
        setApiKeyInput("");
        setHasApiKey(snapshot.has_api_key);
        setActive(snapshot);
        setErrors({});
        setPhase("ready");
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setPhase("error");
        setNotice({ tone: "error", text: `读取设置失败：${describeSettingsError(error)}` });
      });
    return () => {
      cancelled = true;
    };
  }, [repository, reloadToken]);

  function update<K extends keyof ModelSettings>(field: K, value: ModelSettings[K]): void {
    setForm((current) => ({ ...current, [field]: value }));
    // 用户开始修正时先撤掉该字段的提交期报错；失焦后由即时校验接管。
    setErrors((current) => {
      if (!(field in current)) {
        return current;
      }
      const next = { ...current };
      delete next[field];
      return next;
    });
  }

  function markTouched(field: EditableField): void {
    setTouched((current) => (current[field] ? current : { ...current, [field]: true }));
  }

  /** 提交期错误优先；失焦后按当前输入实时算，实现「非法 URL 即时提示」。 */
  function fieldError(field: EditableField): string | undefined {
    if (errors[field]) {
      return errors[field];
    }
    if (!touched[field]) {
      return undefined;
    }
    return validateModelSettings(form)[field];
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setTouched({ base_url: true, model: true });
    const validation = validateModelSettings(form);
    setErrors(validation);
    if (hasSettingsErrors(validation)) {
      setNotice({ tone: "error", text: "请先修正标红的字段，再保存。" });
      return;
    }
    setSaving(true);
    try {
      const snapshot = await repository.save(buildSettingsPatch(form, apiKeyInput));
      // 保存即生效：用服务端返回的最新快照刷新表单与「当前生效配置」。
      setForm({
        base_url: snapshot.base_url,
        model: snapshot.model,
        tools_enabled: snapshot.tools_enabled,
      });
      setApiKeyInput("");
      setHasApiKey(snapshot.has_api_key);
      setActive(snapshot);
      setNotice({ tone: "ok", text: "已保存并立即生效（无需重启）。刷新/重启后仍生效。" });
    } catch (error) {
      setNotice({ tone: "error", text: `保存失败：${describeSettingsError(error)}` });
    } finally {
      setSaving(false);
    }
  }

  const baseUrlError = fieldError("base_url");
  const modelError = fieldError("model");
  const apiKeyPlaceholder = hasApiKey ? "已保存（留空则不修改）" : "可选；本地端点可留空";

  return (
    <main className="mx-auto h-full w-full max-w-2xl overflow-y-auto px-6 py-6">
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-light tracking-[0.16em] text-glow-300">设置</h1>
        <p className="text-xs text-slate-500">
          接入你自己的 OpenAI 兼容模型服务。配置保存在 core 的本地数据库（
          <code className="rounded bg-night-800 px-1">GET/PATCH /settings</code>
          ），密钥只写不读，界面不显示明文。
        </p>
      </header>

      <form className="space-y-5" onSubmit={handleSubmit} noValidate>
        {/* 1. base_url：首位、醒目 */}
        <section className="space-y-2 rounded-xl border border-glow-400/25 bg-glow-400/5 p-4">
          <label htmlFor="settings-base-url" className="block text-base font-medium text-glow-200">
            模型服务 base_url
            <span className="ml-2 rounded bg-glow-400/10 px-1.5 py-0.5 text-[10px] font-normal text-glow-300">
              先填这里
            </span>
          </label>
          <input
            id="settings-base-url"
            name="base_url"
            type="text"
            className={INPUT_CLASS}
            placeholder="http://127.0.0.1:47831/v1"
            value={form.base_url}
            onChange={(event) => update("base_url", event.target.value)}
            onBlur={() => markTouched("base_url")}
            aria-invalid={Boolean(baseUrlError)}
            aria-describedby={baseUrlError ? "settings-base-url-error" : "settings-base-url-hint"}
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
          />
          <p id="settings-base-url-hint" className="text-[11px] text-slate-500">
            必须形如 http(s)://host[:port][/path]；支持本地 http
            地址。留空时提示请先填写，不使用任何内置默认地址。
          </p>
          {baseUrlError ? (
            <p
              id="settings-base-url-error"
              role="alert"
              aria-live="polite"
              className="text-[11px] text-rose-300"
            >
              {baseUrlError}
            </p>
          ) : null}
        </section>

        {/* 2. model */}
        <div className="space-y-1.5">
          <label htmlFor="settings-model" className="block text-sm text-slate-300">
            模型名
          </label>
          <input
            id="settings-model"
            name="model"
            type="text"
            className={INPUT_CLASS}
            placeholder="qwen4-35b-a3b-ud-iq4_xs"
            value={form.model}
            onChange={(event) => update("model", event.target.value)}
            onBlur={() => markTouched("model")}
            aria-invalid={Boolean(modelError)}
            aria-describedby={modelError ? "settings-model-error" : undefined}
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
          />
          {modelError ? (
            <p
              id="settings-model-error"
              role="alert"
              aria-live="polite"
              className="text-[11px] text-rose-300"
            >
              {modelError}
            </p>
          ) : null}
        </div>

        {/* 3. api_key：只写不读，留空不修改 */}
        <div className="space-y-1.5">
          <label htmlFor="settings-api-key" className="block text-sm text-slate-300">
            API Key
          </label>
          <input
            id="settings-api-key"
            name="api_key"
            type="password"
            className={INPUT_CLASS}
            placeholder={apiKeyPlaceholder}
            value={apiKeyInput}
            onChange={(event) => setApiKeyInput(event.target.value)}
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
          />
          <p className="text-[11px] text-slate-500">
            输入框固定为密码类型；
            <span className="text-slate-400">
              {hasApiKey
                ? "服务端已保存密钥，输入框不回显；留空保存表示不修改。"
                : "留空允许保存，本地端点通常不需要密钥（请求不带 Authorization）。"}
            </span>
          </p>
        </div>

        {/* 4. 工具调用 */}
        <div className="flex items-start gap-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
          <input
            id="settings-tool-calling"
            name="tools_enabled"
            type="checkbox"
            checked={form.tools_enabled}
            onChange={(event) => update("tools_enabled", event.target.checked)}
            disabled={busy}
            className="mt-0.5 h-4 w-4 rounded border-night-700 bg-night-950 text-glow-400 accent-glow-400 disabled:opacity-50"
          />
          <label htmlFor="settings-tool-calling" className="space-y-0.5 text-sm text-slate-300">
            <span className="block">允许模型调用工具</span>
            <span className="block text-[11px] text-slate-500">
              开启后模型可触发 memory.search 等工具；P0 默认关闭。
            </span>
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={busy}
            className="rounded-full bg-glow-400/15 px-6 py-2 text-sm text-glow-300 ring-1 ring-inset ring-glow-400/40 transition hover:bg-glow-400/25 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-glow-300 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {saving ? "保存中…" : "保存设置"}
          </button>
          {phase === "loading" ? (
            <span className="text-[11px] text-slate-500">正在读取设置…</span>
          ) : null}
          {phase === "error" ? (
            <button
              type="button"
              onClick={() => setReloadToken((token) => token + 1)}
              className="rounded-full border border-night-700 px-4 py-1.5 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
            >
              重试读取
            </button>
          ) : null}
          <span className="text-[11px] text-slate-600">保存即时生效；密钥只写不读。</span>
        </div>

        {notice ? (
          <p
            role={notice.tone === "ok" ? "status" : "alert"}
            className={`rounded-lg border px-3 py-2 text-xs ${
              notice.tone === "ok"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-rose-500/40 bg-rose-500/10 text-rose-200"
            }`}
          >
            {notice.text}
          </p>
        ) : null}
      </form>

      <section className="mt-6 space-y-1 rounded-xl border border-night-700 bg-night-900/40 p-4 text-xs text-slate-400">
        <p className="text-sm text-slate-300">当前生效配置（保存后立即更新，无需重启）</p>
        {active ? (
          <>
            <p>
              base_url：
              <code className="text-slate-200">
                {active.base_url.trim().length > 0 ? active.base_url : "（未填写）"}
              </code>
            </p>
            <p>
              模型：
              <code className="text-slate-200">
                {active.model.trim().length > 0 ? active.model : "（未填写）"}
              </code>
            </p>
            <p>
              密钥：
              <span className="text-slate-200">
                {active.has_api_key ? "已保存（不显示明文）" : "未设置（按无 key 请求）"}
              </span>
              <span className="ml-2 text-slate-500">
                {active.tools_enabled ? "· 工具调用已开启" : "· 工具调用关闭"}
              </span>
            </p>
            <p className="text-[10px] text-slate-600">读取自 core GET /settings</p>
          </>
        ) : (
          <p className="text-slate-500">尚未从 core 读取到设置。</p>
        )}
      </section>
    </main>
  );
}
