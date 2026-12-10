import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "ok" | "warn" | "error";

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: "border-slate-600/60 bg-slate-700/30 text-slate-300",
  ok: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  warn: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  error: "border-rose-500/40 bg-rose-500/10 text-rose-300",
};

export interface StatusBadgeProps {
  tone: BadgeTone;
  children: ReactNode;
}

/** 通用状态徽标，P0 里用于展示 core 连接状态与占位标记。 */
export function StatusBadge({ tone, children }: StatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${TONE_CLASSES[tone]}`}
    >
      <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true" />
      {children}
    </span>
  );
}
