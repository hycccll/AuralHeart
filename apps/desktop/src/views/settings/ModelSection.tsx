/** 设置页「模型服务」区块：base_url（首位、醒目）+ 模型名（T-S1 拆分）。 */
import { INPUT_CLASS } from "./formStyles";

export interface ModelSectionProps {
  baseUrl: string;
  model: string;
  baseUrlError?: string;
  modelError?: string;
  busy: boolean;
  onBaseUrlChange: (value: string) => void;
  onBaseUrlBlur: () => void;
  onModelChange: (value: string) => void;
  onModelBlur: () => void;
}

export default function ModelSection({
  baseUrl,
  model,
  baseUrlError,
  modelError,
  busy,
  onBaseUrlChange,
  onBaseUrlBlur,
  onModelChange,
  onModelBlur,
}: ModelSectionProps) {
  return (
    <>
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
          value={baseUrl}
          onChange={(event) => onBaseUrlChange(event.target.value)}
          onBlur={onBaseUrlBlur}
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
          value={model}
          onChange={(event) => onModelChange(event.target.value)}
          onBlur={onModelBlur}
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
    </>
  );
}
