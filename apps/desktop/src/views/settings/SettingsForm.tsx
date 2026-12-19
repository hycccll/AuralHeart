/** 设置页表单（F1 + T7-2b；T-S1 从 SettingsView 拆出）：状态、读写与校验都在这里。 */
import { useEffect, useState, type FormEvent } from "react";

import {
  buildSettingsPatch,
  DEFAULT_MODEL_SETTINGS,
  describeSettingsError,
  hasSettingsErrors,
  settingsFromSnapshot,
  validateModelSettings,
  type ModelSettings,
  type SettingsErrors,
  type SettingsRepository,
  type SettingsSnapshot,
} from "../../settings/settings";

import ActiveSettings from "./ActiveSettings";
import ContextWindowSection from "./ContextWindowSection";
import CredentialsSection from "./CredentialsSection";
import DebugSection from "./DebugSection";
import WindowSizeSection from "./WindowSizeSection";
import ModelSection from "./ModelSection";
import ProactiveSection from "./ProactiveSection";

type Notice = { tone: "ok" | "error"; text: string };

type EditableField = "base_url" | "model";

type LoadPhase = "loading" | "ready" | "error";

export interface SettingsFormProps {
  repository: SettingsRepository;
}

export default function SettingsForm({ repository }: SettingsFormProps) {
  const [form, setForm] = useState<ModelSettings>(() => ({ ...DEFAULT_MODEL_SETTINGS }));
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
        setForm(settingsFromSnapshot(snapshot));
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
      setForm(settingsFromSnapshot(snapshot));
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
    <>
      <form className="space-y-5" onSubmit={handleSubmit} noValidate>
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <div className="space-y-5">
            <ModelSection
              baseUrl={form.base_url}
              model={form.model}
              baseUrlError={baseUrlError}
              modelError={modelError}
              busy={busy}
              onBaseUrlChange={(value) => update("base_url", value)}
              onBaseUrlBlur={() => markTouched("base_url")}
              onModelChange={(value) => update("model", value)}
              onModelBlur={() => markTouched("model")}
            />

            <ContextWindowSection
              value={form.context_window_tokens}
              error={errors.context_window_tokens}
              recentTurns={form.recent_turns}
              recentTurnsError={errors.recent_turns}
              busy={busy}
              onChange={(value) => update("context_window_tokens", value)}
              onRecentTurnsChange={(value) => update("recent_turns", value)}
            />

            <CredentialsSection
              apiKey={apiKeyInput}
              apiKeyPlaceholder={apiKeyPlaceholder}
              hasApiKey={hasApiKey}
              toolsEnabled={form.tools_enabled}
              busy={busy}
              onApiKeyChange={setApiKeyInput}
              onToolsEnabledChange={(checked) => update("tools_enabled", checked)}
            />
          </div>

          <div className="space-y-5">
            <ProactiveSection form={form} errors={errors} busy={busy} onChange={update} />

            <DebugSection
              enabled={form.debug_enabled}
              busy={busy}
              onChange={(checked) => update("debug_enabled", checked)}
            />

            <WindowSizeSection />
          </div>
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

      <ActiveSettings snapshot={active} />
    </>
  );
}
