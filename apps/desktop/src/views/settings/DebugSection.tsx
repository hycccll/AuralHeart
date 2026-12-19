/** 设置页「调试模式」区块：开启后内存记录最近若干轮上下文/检索/模型思考。 */
export interface DebugSectionProps {
  enabled: boolean;
  busy: boolean;
  onChange: (checked: boolean) => void;
}

export default function DebugSection({ enabled, busy, onChange }: DebugSectionProps) {
  return (
    <div className="flex items-start gap-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
      <input
        id="settings-debug-enabled"
        name="debug_enabled"
        type="checkbox"
        checked={enabled}
        onChange={(event) => onChange(event.target.checked)}
        disabled={busy}
        className="mt-0.5 h-4 w-4 rounded border-night-700 bg-night-950 accent-glow-400 disabled:opacity-50"
      />
      <label htmlFor="settings-debug-enabled" className="space-y-0.5 text-sm text-slate-300">
        <span className="block">调试模式（记录上下文与思考）</span>
        <span className="block text-[11px] text-slate-500">
          开启后会在本机内存保留最近 20 轮：完整上下文（含人设/记忆/历史）、检索候选、模型 reasoning
          原文与 feeling。关闭则不采集。可在顶栏「调试」查看，重启清空。
        </span>
      </label>
    </div>
  );
}
