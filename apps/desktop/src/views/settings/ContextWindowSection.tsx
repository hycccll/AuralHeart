/** 设置页「上下文窗口」区块：多档位可选 + 自定义 token 数。 */
import { useState } from "react";

import {
  CONTEXT_WINDOW_OPTIONS,
  MAX_CONTEXT_WINDOW_TOKENS,
  MIN_CONTEXT_WINDOW_TOKENS,
  contextWindowLabel,
} from "../../settings/settings";

import { INPUT_CLASS } from "./formStyles";

export interface ContextWindowSectionProps {
  value: number;
  error?: string;
  busy: boolean;
  onChange: (value: number) => void;
}

export default function ContextWindowSection({
  value,
  error,
  busy,
  onChange,
}: ContextWindowSectionProps) {
  const preset = (CONTEXT_WINDOW_OPTIONS as readonly number[]).includes(value);
  const [customMode, setCustomMode] = useState(false);
  const showCustom = customMode || !preset;

  return (
    <section className="space-y-2 rounded-xl border border-night-700 bg-night-900/60 p-4">
      <label htmlFor="settings-context-window" className="block text-sm text-slate-300">
        上下文窗口
      </label>
      <select
        id="settings-context-window"
        name="context_window_tokens"
        className={INPUT_CLASS}
        value={showCustom ? "custom" : String(value)}
        onChange={(event) => {
          if (event.target.value === "custom") {
            setCustomMode(true);
            return;
          }
          setCustomMode(false);
          onChange(Number(event.target.value));
        }}
        disabled={busy}
      >
        {CONTEXT_WINDOW_OPTIONS.map((tokens) => (
          <option key={tokens} value={String(tokens)}>
            {contextWindowLabel(tokens)} tokens
          </option>
        ))}
        <option value="custom">自定义…</option>
      </select>

      {showCustom ? (
        <div className="space-y-1">
          <input
            id="settings-context-window-custom"
            type="number"
            min={MIN_CONTEXT_WINDOW_TOKENS}
            max={MAX_CONTEXT_WINDOW_TOKENS}
            step={1024}
            className={INPUT_CLASS}
            value={Number.isFinite(value) ? value : ""}
            onChange={(event) => onChange(Number(event.target.value))}
            disabled={busy}
            aria-label="自定义上下文窗口 token 数"
            aria-invalid={Boolean(error)}
          />
          <p className="text-[11px] text-slate-500">
            填你接入模型实际支持的窗口大小（{MIN_CONTEXT_WINDOW_TOKENS}–{MAX_CONTEXT_WINDOW_TOKENS}
            ）。
          </p>
        </div>
      ) : null}

      <p className="text-[11px] text-slate-500">
        默认 256k；按模型能力选。超过窗口时自动逐层摘要压缩，不会在 8000 字符处硬截断。
      </p>
      {error ? (
        <p role="alert" className="text-[11px] text-rose-300">
          {error}
        </p>
      ) : null}
    </section>
  );
}
