import { useMemo, useState, type FormEvent } from "react";

import {
  hasSettingsErrors,
  SETTINGS_STORAGE_KEY,
  settingsRepository,
  validateModelSettings,
  type ModelSettings,
  type SettingsErrors,
  type SettingsRepository,
} from "../settings/settings";

export interface SettingsViewProps {
  /** 便于单测/后续换成 settings.get 接口实现；默认 localStorage 实现。 */
  repository?: SettingsRepository;
}

type Notice = { tone: "ok" | "error"; text: string };

const INPUT_CLASS =
  "w-full rounded-lg border border-night-700 bg-night-950/80 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-glow-400/70 focus:outline-none focus:ring-1 focus:ring-glow-400/40";

/** 设置页最小版（F1）：模型 base_url / api_key / model / 工具调用开关。 */
export default function SettingsView({ repository = settingsRepository }: SettingsViewProps) {
  const initial = useMemo(() => repository.load(), [repository]);
  const [form, setForm] = useState<ModelSettings>(initial.settings);
  const [errors, setErrors] = useState<SettingsErrors>({});
  const [notice, setNotice] = useState<Notice | null>(
    initial.error ? { tone: "error", text: initial.error } : null,
  );

  function update<K extends keyof ModelSettings>(field: K, value: ModelSettings[K]): void {
    setForm((current) => ({ ...current, [field]: value }));
    // 用户开始修正时先撤掉该字段的报错，保存时统一再校验。
    setErrors((current) => {
      if (!(field in current)) {
        return current;
      }
      const next = { ...current };
      delete next[field];
      return next;
    });
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const validation = validateModelSettings(form);
    setErrors(validation);
    if (hasSettingsErrors(validation)) {
      setNotice({ tone: "error", text: "请先修正标红的字段，再保存。" });
      return;
    }
    try {
      repository.save(form);
      setNotice({ tone: "ok", text: "已保存。刷新应用后设置仍在。" });
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "保存失败：未知错误",
      });
    }
  }

  return (
    <main className="mx-auto h-full w-full max-w-2xl overflow-y-auto px-6 py-6">
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-light tracking-[0.16em] text-glow-300">设置</h1>
        <p className="text-xs text-slate-500">
          接入你自己的 OpenAI 兼容模型服务。密钥只保存在本机（
          <code className="rounded bg-night-800 px-1">{SETTINGS_STORAGE_KEY}</code>
          ），不写日志、不进仓库。
        </p>
      </header>

      <form className="space-y-5" onSubmit={handleSubmit} noValidate>
        <div className="space-y-1.5">
          <label htmlFor="settings-base-url" className="block text-sm text-slate-300">
            模型服务 base_url
          </label>
          <input
            id="settings-base-url"
            name="base_url"
            type="text"
            className={INPUT_CLASS}
            placeholder="https://api.openai.com/v1"
            value={form.base_url}
            onChange={(event) => update("base_url", event.target.value)}
            aria-invalid={Boolean(errors.base_url)}
            aria-describedby={
              errors.base_url ? "settings-base-url-error" : "settings-base-url-hint"
            }
            autoComplete="off"
            spellCheck={false}
          />
          <p id="settings-base-url-hint" className="text-[11px] text-slate-500">
            必须形如 http(s)://host[:port][/path]；本地 Ollama 可用 http://127.0.0.1:11434/v1
          </p>
          {errors.base_url ? (
            <p id="settings-base-url-error" role="alert" className="text-[11px] text-rose-300">
              {errors.base_url}
            </p>
          ) : null}
        </div>

        <div className="space-y-1.5">
          <label htmlFor="settings-api-key" className="block text-sm text-slate-300">
            API Key
          </label>
          <input
            id="settings-api-key"
            name="api_key"
            type="password"
            className={INPUT_CLASS}
            placeholder="sk-…（本地推理服务可留空）"
            value={form.api_key}
            onChange={(event) => update("api_key", event.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
          <p className="text-[11px] text-slate-500">
            输入框固定为密码类型；留空表示服务端不校验密钥。
          </p>
        </div>

        <div className="space-y-1.5">
          <label htmlFor="settings-model" className="block text-sm text-slate-300">
            模型名
          </label>
          <input
            id="settings-model"
            name="model"
            type="text"
            className={INPUT_CLASS}
            placeholder="gpt-4o-mini"
            value={form.model}
            onChange={(event) => update("model", event.target.value)}
            aria-invalid={Boolean(errors.model)}
            aria-describedby={errors.model ? "settings-model-error" : undefined}
            autoComplete="off"
            spellCheck={false}
          />
          {errors.model ? (
            <p id="settings-model-error" role="alert" className="text-[11px] text-rose-300">
              {errors.model}
            </p>
          ) : null}
        </div>

        <div className="flex items-start gap-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
          <input
            id="settings-tool-calling"
            name="tool_calling"
            type="checkbox"
            checked={form.tool_calling}
            onChange={(event) => update("tool_calling", event.target.checked)}
            className="mt-0.5 h-4 w-4 rounded border-night-700 bg-night-950 text-glow-400 accent-glow-400"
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
            className="rounded-full bg-glow-400/15 px-6 py-2 text-sm text-glow-300 ring-1 ring-inset ring-glow-400/40 transition hover:bg-glow-400/25 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-glow-300"
          >
            保存设置
          </button>
          <span className="text-[11px] text-slate-600">
            当前为本地保存；后端 settings 接口（B3）就绪后切换到服务端。
          </span>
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
    </main>
  );
}
