import { useEffect, useState } from "react";

import { fetchCharacterState, type CharacterState } from "../api/character";
import { CHAT_CHARACTER_ID } from "../chat/chatRuntime";
import { MOOD_LABELS, useAppStore } from "../store/appStore";
import { useChatStore } from "../store/chatStore";

const FIELDS: { key: keyof CharacterState; label: string }[] = [
  { key: "trust", label: "信任" },
  { key: "attachment", label: "依恋" },
  { key: "familiarity", label: "熟悉" },
  { key: "significance", label: "重视" },
  { key: "boundary_comfort", label: "边界舒适" },
  { key: "loss", label: "失落" },
];

/** 左侧角色数据栏：心情 + 连接状态 + 六维 PersonModel（来自后端只读接口）。 */
export default function CharacterStatusRail() {
  const mood = useAppStore((state) => state.mood);
  const phase = useChatStore((state) => state.phase);
  const [person, setPerson] = useState<CharacterState | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = (): void => {
      fetchCharacterState({ sessionId: CHAT_CHARACTER_ID })
        .then((state) => {
          if (!cancelled) {
            setPerson(state);
          }
        })
        .catch(() => {
          // 状态读取失败时保留上一次的值 / 显示占位，不打断聊天。
        });
    };
    void load();
    const timer = window.setInterval(load, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <aside
      aria-label="澄音的状态"
      className="hidden w-[232px] shrink-0 flex-col gap-3 px-4 py-4 lg:flex"
    >
      <section className="glass-panel rounded-[26px] p-4">
        <p className="text-[9px] tracking-[0.3em] text-slate-500">AURALHEART</p>
        <div className="mt-3 flex items-center gap-3">
          <div className="flex h-12 w-12 items-center justify-center rounded-full border border-glow-400/30 bg-glow-400/10 font-serif text-2xl text-glow-300 shadow-[0_0_24px_-10px_rgba(242,192,120,0.5)]">
            澄
          </div>
          <div>
            <p className="font-serif text-xl tracking-[0.2em] text-[#f4ead8]">澄音</p>
            <p className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-400">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  phase === "open" ? "bg-emerald-300" : "bg-amber-300"
                }`}
              />
              {phase === "open" ? "正在听" : "未连接"}
            </p>
          </div>
        </div>
        <div className="mt-4 flex items-center justify-between rounded-2xl border border-white/[0.06] bg-black/20 px-3 py-2">
          <span className="text-[11px] text-slate-400">此刻心情</span>
          <span className="text-sm text-glow-300">{MOOD_LABELS[mood]}</span>
        </div>
      </section>

      <section className="glass-panel rounded-[26px] p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-[11px] tracking-[0.2em] text-slate-400">关系状态</h2>
          <span className="text-[9px] text-slate-600">PERSON MODEL</span>
        </div>
        <div className="mt-4 space-y-3">
          {FIELDS.map(({ key, label }) => {
            const value = person?.[key] ?? null;
            return (
              <div key={key}>
                <div className="flex items-baseline justify-between text-[11px]">
                  <span className="text-slate-400">{label}</span>
                  <span className="tabular-nums text-slate-300">
                    {value === null ? "—" : value.toFixed(2)}
                  </span>
                </div>
                <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-white/[0.06]">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-glow-400/70 to-glow-300"
                    style={{
                      width: `${Math.round(Math.max(0, Math.min(1, value ?? 0)) * 100)}%`,
                    }}
                  />
                </div>
              </div>
            );
          })}
        </div>
        <p className="mt-4 text-[10px] leading-relaxed text-slate-500">
          来自她的六维关系状态，会自动更新。
        </p>
      </section>
    </aside>
  );
}
