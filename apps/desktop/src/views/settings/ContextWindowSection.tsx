/** 设置页「上下文」区块：窗口档位/自定义 + 最近携带对话轮数。 */
import { useState } from "react";

import {
  CONTEXT_WINDOW_OPTIONS,
  MAX_RECENT_TURNS,
  MAX_CONTEXT_WINDOW_TOKENS,
  MIN_RECENT_TURNS,
  MIN_CONTEXT_WINDOW_TOKENS,
  contextWindowLabel,
} from "../../settings/settings";

import { INPUT_CLASS } from "./formStyles";

export interface ContextWindowSectionProps {
  value: number;
  error?: string;
  recentTurns: number;
  recentTurnsError?: string;
  busy: boolean;
  onChange: (value: number) => void;
  onRecentTurnsChange: (value: number) => void;
}

export default function ContextWindowSection({
  value,
  error,
  recentTurns,
  recentTurnsError,
  busy,
  onChange,
  onRecentTurnsChange,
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
        默认 256k；按模型能力选。只有这里的有限内容放不进小窗口时才逐层摘要压缩，大窗口 通常用不到。
      </p>
      {error ? (
        <p role="alert" className="text-[11px] text-rose-300">
          {error}
        </p>
      ) : null}

      <div className="space-y-1 border-t border-night-700 pt-3">
        <label htmlFor="settings-recent-turns" className="block text-sm text-slate-300">
          最近携带对话轮数
        </label>
        <input
          id="settings-recent-turns"
          name="recent_turns"
          type="number"
          min={MIN_RECENT_TURNS}
          max={MAX_RECENT_TURNS}
          step={1}
          className={`${INPUT_CLASS} max-w-[10rem]`}
          value={Number.isFinite(recentTurns) ? recentTurns : ""}
          onChange={(event) => onRecentTurnsChange(Number(event.target.value))}
          disabled={busy}
          aria-invalid={Boolean(recentTurnsError)}
        />
        <p className="text-[11px] text-slate-500">
          只带最近 N 轮（1 轮 = 你一句 + 她一句），默认 8 轮。调小更省 token；不是把窗口
          装得下的历史都带上。
        </p>
        {recentTurnsError ? (
          <p role="alert" className="text-[11px] text-rose-300">
            {recentTurnsError}
          </p>
        ) : null}
      </div>
    </section>
  );
}
