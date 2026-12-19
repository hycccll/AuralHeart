/** 设置页「主动消息」区块：沉默关心开关、节奏与硬上限。 */
import {
  MAX_PROACTIVE_DAILY_LIMIT,
  MAX_PROACTIVE_IDLE_MINUTES,
  MAX_PROACTIVE_MIN_GAP_MINUTES,
  MIN_PROACTIVE_DAILY_LIMIT,
  MIN_PROACTIVE_IDLE_MINUTES,
  MIN_PROACTIVE_MIN_GAP_MINUTES,
  type ModelSettings,
  type SettingsErrors,
} from "../../settings/settings";

import { INPUT_CLASS } from "./formStyles";

export interface ProactiveSectionProps {
  form: ModelSettings;
  errors: SettingsErrors;
  busy: boolean;
  onChange: <K extends keyof ModelSettings>(field: K, value: ModelSettings[K]) => void;
}

function fieldError(message: string | undefined) {
  return message ? (
    <p role="alert" className="text-[11px] text-rose-300">
      {message}
    </p>
  ) : null;
}

export default function ProactiveSection({ form, errors, busy, onChange }: ProactiveSectionProps) {
  return (
    <section className="space-y-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
      <div className="flex items-start gap-3">
        <input
          id="settings-proactive-enabled"
          type="checkbox"
          checked={form.proactive_enabled}
          onChange={(event) => onChange("proactive_enabled", event.target.checked)}
          disabled={busy}
          className="mt-0.5 h-4 w-4 rounded border-night-700 bg-night-950 text-glow-400 accent-glow-400 disabled:opacity-50"
        />
        <label htmlFor="settings-proactive-enabled" className="space-y-0.5 text-sm text-slate-300">
          <span className="block">主动消息（沉默关心）</span>
          <span className="block text-[11px] text-slate-500">
            默认关。开启后，沉默够久时她可能主动来找你；受每日上限、最小间隔、安静时段和
            「上一条主动没被回应就不再发」约束。约定到点、日常生活触发后续再接。
          </span>
        </label>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <label htmlFor="settings-proactive-idle" className="block text-xs text-slate-400">
            沉默多少分钟后（{MIN_PROACTIVE_IDLE_MINUTES}–{MAX_PROACTIVE_IDLE_MINUTES}）
          </label>
          <input
            id="settings-proactive-idle"
            type="number"
            min={MIN_PROACTIVE_IDLE_MINUTES}
            max={MAX_PROACTIVE_IDLE_MINUTES}
            className={INPUT_CLASS}
            value={Number.isFinite(form.proactive_idle_minutes) ? form.proactive_idle_minutes : ""}
            onChange={(event) => onChange("proactive_idle_minutes", Number(event.target.value))}
            disabled={busy}
          />
          {fieldError(errors.proactive_idle_minutes)}
        </div>
        <div className="space-y-1">
          <label htmlFor="settings-proactive-daily" className="block text-xs text-slate-400">
            每日主动上限（次，{MIN_PROACTIVE_DAILY_LIMIT}–{MAX_PROACTIVE_DAILY_LIMIT}；0 = 不发）
          </label>
          <input
            id="settings-proactive-daily"
            type="number"
            min={MIN_PROACTIVE_DAILY_LIMIT}
            max={MAX_PROACTIVE_DAILY_LIMIT}
            className={INPUT_CLASS}
            value={Number.isFinite(form.proactive_daily_limit) ? form.proactive_daily_limit : ""}
            onChange={(event) => onChange("proactive_daily_limit", Number(event.target.value))}
            disabled={busy}
          />
          {fieldError(errors.proactive_daily_limit)}
        </div>
        <div className="space-y-1">
          <label htmlFor="settings-proactive-gap" className="block text-xs text-slate-400">
            两次主动的最小间隔（分钟，{MIN_PROACTIVE_MIN_GAP_MINUTES}–
            {MAX_PROACTIVE_MIN_GAP_MINUTES}）
          </label>
          <input
            id="settings-proactive-gap"
            type="number"
            min={MIN_PROACTIVE_MIN_GAP_MINUTES}
            max={MAX_PROACTIVE_MIN_GAP_MINUTES}
            className={INPUT_CLASS}
            value={
              Number.isFinite(form.proactive_min_gap_minutes) ? form.proactive_min_gap_minutes : ""
            }
            onChange={(event) => onChange("proactive_min_gap_minutes", Number(event.target.value))}
            disabled={busy}
          />
          {fieldError(errors.proactive_min_gap_minutes)}
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <label htmlFor="settings-quiet-start" className="block text-xs text-slate-400">
              安静时段起（HH:MM）
            </label>
            <input
              id="settings-quiet-start"
              type="text"
              className={INPUT_CLASS}
              value={form.proactive_quiet_start}
              onChange={(event) => onChange("proactive_quiet_start", event.target.value)}
              disabled={busy}
              placeholder="23:00"
            />
            {fieldError(errors.proactive_quiet_start)}
          </div>
          <div className="space-y-1">
            <label htmlFor="settings-quiet-end" className="block text-xs text-slate-400">
              安静时段止（HH:MM）
            </label>
            <input
              id="settings-quiet-end"
              type="text"
              className={INPUT_CLASS}
              value={form.proactive_quiet_end}
              onChange={(event) => onChange("proactive_quiet_end", event.target.value)}
              disabled={busy}
              placeholder="08:00"
            />
            {fieldError(errors.proactive_quiet_end)}
          </div>
        </div>
      </div>
    </section>
  );
}
