import { useEffect, useState } from "react";

import { fetchCharacterState, type CharacterState } from "../api/character";
import { CHAT_CHARACTER_ID } from "../chat/chatRuntime";
import { MOOD_LABELS, useAppStore } from "../store/appStore";
import { useChatStore } from "../store/chatStore";

import RelationshipRadar from "./RelationshipRadar";

const FIELDS: { key: keyof CharacterState; label: string }[] = [
  { key: "trust", label: "信任" },
  { key: "attachment", label: "依恋" },
  { key: "familiarity", label: "熟悉" },
  { key: "significance", label: "重视" },
  { key: "boundary_comfort", label: "边界舒适" },
  { key: "loss", label: "失落" },
];

/**
 * 左侧可展开的角色状态抽屉。
 * 默认收起，只留一个澄的半透明小把手；点开后才请求/轮询六维 PersonModel。
 */
export default function CharacterStatusRail() {
  const mood = useAppStore((state) => state.mood);
  const phase = useChatStore((state) => state.phase);
  const [open, setOpen] = useState(false);
  const [person, setPerson] = useState<CharacterState | null>(null);

  useEffect(() => {
    if (!open) {
      return;
    }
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
  }, [open]);

  useEffect(() => {
    if (!open) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  return (
    <>
      {!open ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label="查看澄音的状态"
          aria-expanded={false}
          aria-controls="character-status-drawer"
          title="查看澄音的状态"
          className="glass-panel absolute left-0 top-1/2 z-30 flex -translate-y-1/2 flex-col items-center gap-2 rounded-l-none rounded-r-[22px] border-l-0 px-2.5 py-3 text-glow-300 transition hover:brightness-115"
        >
          <span className="flex h-9 w-9 items-center justify-center rounded-full border border-glow-400/30 bg-glow-400/10 font-serif text-base">
            澄
          </span>
          <span className="text-[10px] tracking-[0.25em] text-slate-400 [writing-mode:vertical-rl]">
            状态
          </span>
        </button>
      ) : null}

      {open ? (
        <aside
          id="character-status-drawer"
          aria-label="澄音的状态"
          className="glass-panel absolute bottom-4 left-3 top-[60px] z-30 flex w-[282px] flex-col overflow-y-auto rounded-[26px] p-4"
        >
          <header className="flex items-start justify-between gap-2">
            <div>
              <p className="text-[9px] tracking-[0.3em] text-slate-500">CHARACTER STATUS</p>
              <div className="mt-2 flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-full border border-glow-400/30 bg-glow-400/10 font-serif text-xl text-glow-300">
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
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="关闭角色状态"
              title="关闭（Esc）"
              className="rounded-full border border-white/10 px-2.5 py-0.5 text-sm leading-5 text-slate-400 transition hover:border-glow-400/40 hover:text-glow-300"
            >
              ×
            </button>
          </header>

          <div className="mt-3 flex items-center justify-between rounded-2xl border border-white/[0.06] bg-black/20 px-3 py-2">
            <span className="text-[11px] text-slate-400">此刻心情</span>
            <span className="text-sm text-glow-300">{MOOD_LABELS[mood]}</span>
          </div>

          <section aria-label="六维关系" className="mt-4">
            <div className="flex items-center justify-between">
              <h2 className="text-[11px] tracking-[0.2em] text-slate-300">六维关系</h2>
              <span className="text-[9px] tracking-wider text-slate-600">RELATIONSHIP</span>
            </div>
            {person ? (
              <>
                <RelationshipRadar state={person} />
                <div className="mt-1 grid grid-cols-2 gap-x-4 gap-y-1 text-[10px]">
                  {FIELDS.map(({ key, label }) => (
                    <div key={key} className="flex justify-between tabular-nums">
                      <span className="text-slate-500">{label}</span>
                      <span className="text-slate-300">{person[key].toFixed(2)}</span>
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <div className="flex h-[236px] items-center justify-center text-[11px] text-slate-500">
                正在读取角色状态…
              </div>
            )}
          </section>

          <section
            aria-label="生理指标（待接入）"
            className="mt-4 rounded-2xl border border-dashed border-white/10 bg-black/15 p-3"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-[11px] tracking-[0.18em] text-slate-400">生理指标</h2>
              <span className="text-[9px] text-slate-600">待接入</span>
            </div>
            <div className="mt-3 grid grid-cols-3 gap-2">
              {["心率", "精力", "压力"].map((label) => (
                <div
                  key={label}
                  className="rounded-xl border border-white/[0.05] bg-white/[0.025] px-2 py-2 text-center"
                >
                  <p className="text-[10px] text-slate-500">{label}</p>
                  <p className="mt-1 text-sm text-slate-600">—</p>
                </div>
              ))}
            </div>
            <p className="mt-2 text-[10px] leading-relaxed text-slate-600">
              后续接入体征与生活状态数据（心率、精力、压力…）。
            </p>
          </section>

          <p className="mt-auto pt-4 text-[10px] text-slate-600">
            数据来自 PersonModel · 每 4 秒更新
          </p>
        </aside>
      ) : null}
    </>
  );
}
