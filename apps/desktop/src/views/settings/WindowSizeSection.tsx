import { useEffect, useState, type FormEvent } from "react";

import {
  MAX_WINDOW_SIZE,
  MIN_WINDOW_SIZE,
  WINDOW_SIZE_PRESETS,
  applyWindowSize,
  normalizeWindowSize,
  readSavedWindowSize,
  type WindowSize,
} from "../../app/windowSize";

function currentStorage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

/** 设置页「窗口大小」：本机窗口分辨率，不写入后端设置。 */
export default function WindowSizeSection() {
  const [width, setWidth] = useState("1100");
  const [height, setHeight] = useState("720");
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const saved = readSavedWindowSize(currentStorage());
    if (saved !== null) {
      setWidth(String(saved.width));
      setHeight(String(saved.height));
    }
  }, []);

  async function apply(next: WindowSize): Promise<void> {
    const normalized = normalizeWindowSize(next.width, next.height);
    if (normalized === null) {
      setNotice({
        tone: "error",
        text: `窗口大小需在 ${MIN_WINDOW_SIZE.width}×${MIN_WINDOW_SIZE.height} – ${MAX_WINDOW_SIZE.width}×${MAX_WINDOW_SIZE.height} 之间`,
      });
      return;
    }
    setBusy(true);
    try {
      const applied = await applyWindowSize(normalized);
      setWidth(String(applied.width));
      setHeight(String(applied.height));
      setNotice({ tone: "ok", text: `已应用窗口大小 ${applied.width} × ${applied.height}` });
    } catch (error) {
      setNotice({
        tone: "error",
        text: `调整窗口失败：${error instanceof Error ? error.message : String(error)}`,
      });
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    void apply({ width: Number(width), height: Number(height) });
  }

  const inputClass =
    "w-24 rounded-lg border border-white/10 bg-black/25 px-2.5 py-1.5 text-sm text-slate-100 outline-none focus:border-glow-400/60";

  return (
    <section className="space-y-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
      <div>
        <h2 className="text-sm text-slate-200">窗口大小</h2>
        <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
          只调整本机聆心窗口的宽高，不改后端设置；下次启动沿用。 下限 {MIN_WINDOW_SIZE.width}×
          {MIN_WINDOW_SIZE.height}，上限 {MAX_WINDOW_SIZE.width}×{MAX_WINDOW_SIZE.height}。
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        {WINDOW_SIZE_PRESETS.map((preset) => (
          <button
            key={`${preset.width}x${preset.height}`}
            type="button"
            disabled={busy}
            onClick={() => void apply({ width: preset.width, height: preset.height })}
            className="rounded-full border border-white/10 px-3 py-1.5 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300 disabled:opacity-50"
          >
            {preset.label} · {preset.width}×{preset.height}
          </button>
        ))}
      </div>

      <form className="flex flex-wrap items-end gap-3" onSubmit={handleSubmit}>
        <label className="space-y-1 text-[11px] text-slate-500">
          <span className="block">宽</span>
          <input
            type="number"
            min={MIN_WINDOW_SIZE.width}
            max={MAX_WINDOW_SIZE.width}
            step={10}
            value={width}
            onChange={(event) => setWidth(event.target.value)}
            className={inputClass}
          />
        </label>
        <span className="pb-2 text-slate-600">×</span>
        <label className="space-y-1 text-[11px] text-slate-500">
          <span className="block">高</span>
          <input
            type="number"
            min={MIN_WINDOW_SIZE.height}
            max={MAX_WINDOW_SIZE.height}
            step={10}
            value={height}
            onChange={(event) => setHeight(event.target.value)}
            className={inputClass}
          />
        </label>
        <button
          type="submit"
          disabled={busy}
          className="rounded-full border border-glow-400/40 px-4 py-1.5 text-xs text-glow-300 transition hover:bg-glow-400/10 disabled:opacity-50"
        >
          应用自定义大小
        </button>
      </form>

      {notice ? (
        <p
          role={notice.tone === "ok" ? "status" : "alert"}
          className={`text-[11px] ${notice.tone === "ok" ? "text-emerald-300" : "text-rose-300"}`}
        >
          {notice.text}
        </p>
      ) : null}
    </section>
  );
}
