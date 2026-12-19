import { useEffect, useState } from "react";

import { checkHealth, coreBaseUrl } from "../api/client";
import { getSidecarStatus, waitForCoreReady, type SidecarStatus } from "../api/sidecar";
import { useTimeOfDay } from "../app/timeOfDay";
import { staticAvatarRenderer } from "../avatar/avatarRenderer";
import { StatusBadge, type BadgeTone } from "../components/StatusBadge";
import { MOOD_LABELS, useAppStore } from "../store/appStore";
import { useWeatherStore } from "../store/weatherStore";

const CONNECTION_TEXT = {
  unknown: "未探测",
  checking: "探测中…",
  online: "已连接",
  offline: "未连接",
} as const;

const CONNECTION_TONE: Record<keyof typeof CONNECTION_TEXT, BadgeTone> = {
  unknown: "neutral",
  checking: "warn",
  online: "ok",
  offline: "error",
};

export default function HomeView() {
  const characterName = useAppStore((state) => state.characterName);
  const tagline = useAppStore((state) => state.tagline);
  const mood = useAppStore((state) => state.mood);
  const turns = useAppStore((state) => state.turns);
  const connection = useAppStore((state) => state.connection);
  const greet = useAppStore((state) => state.greet);
  const setConnection = useAppStore((state) => state.setConnection);
  const [checkNote, setCheckNote] = useState<string | null>(null);
  const [sidecarInfo, setSidecarInfo] = useState<SidecarStatus | null>(null);
  const timeOfDay = useTimeOfDay();
  const weather = useWeatherStore((state) => state.weather);

  const avatar = staticAvatarRenderer.render(mood);
  const temperature =
    weather !== null && weather.temperatureC !== null
      ? `${Math.round(weather.temperatureC)}°C`
      : null;

  // T0-4：窗口打开后等待 Rust 侧拉起 sidecar 并通过 /healthz，再标记后端可用。
  useEffect(() => {
    let cancelled = false;

    async function bootstrap() {
      setConnection("checking");
      setCheckNote("正在等待 core sidecar 启动并通过 /healthz …");
      try {
        const status = await getSidecarStatus();
        if (!cancelled && status) {
          setSidecarInfo(status);
        }
        const health = await waitForCoreReady(25_000);
        if (cancelled) {
          return;
        }
        setConnection("online");
        setCheckNote(`core ${health.status}${health.version ? ` (v${health.version})` : ""}`);
      } catch (error) {
        if (cancelled) {
          return;
        }
        setConnection("offline");
        setCheckNote(error instanceof Error ? error.message : String(error));
      }
      const latest = await getSidecarStatus();
      if (!cancelled && latest) {
        setSidecarInfo(latest);
      }
    }

    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, [setConnection]);

  async function probeCore() {
    setConnection("checking");
    setCheckNote(null);
    try {
      const health = await checkHealth();
      setConnection("online");
      setCheckNote(`core ${health.status}${health.version ? ` (v${health.version})` : ""}`);
    } catch (error) {
      setConnection("offline");
      setCheckNote(error instanceof Error ? error.message : String(error));
    }
    setSidecarInfo(await getSidecarStatus());
  }

  return (
    <main className="mx-auto w-full max-w-6xl px-6 py-7 lg:px-10 lg:py-9">
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[10px] tracking-[0.32em] text-glow-400/70">STATUS</p>
          <h1 className="mt-1 font-serif text-3xl font-light tracking-[0.18em] text-[#f2e5ce]">
            运行状态
          </h1>
          <p className="mt-2 text-xs text-slate-500">澄音、连接与环境 · 本机实时状态</p>
        </div>
        <span className="rounded-full border border-white/10 bg-white/[0.035] px-3 py-1.5 text-[11px] text-slate-400">
          AURALHEART · LOCAL
        </span>
      </header>

      <div className="grid gap-4 lg:grid-cols-12">
        <section className="relative overflow-hidden rounded-3xl border border-white/[0.08] bg-gradient-to-br from-glow-400/[0.10] via-white/[0.025] to-transparent p-6 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-5">
            <div className="flex items-center gap-5">
              <div
                className="flex h-20 w-20 items-center justify-center rounded-full border border-glow-400/40 bg-night-800 text-2xl text-glow-300"
                role="img"
                aria-label={avatar.alt}
              >
                {avatar.glyph}
              </div>
              <div className="space-y-1">
                <p className="text-[10px] tracking-[0.28em] text-slate-500">AURALHEART</p>
                <h2 className="font-serif text-3xl tracking-[0.16em] text-[#f4ead8]">
                  {characterName}
                </h2>
                <p className="text-xs text-slate-400">{tagline}</p>
              </div>
            </div>
            <button
              type="button"
              onClick={greet}
              className="rounded-full bg-glow-400/15 px-6 py-2.5 text-sm text-glow-300 ring-1 ring-inset ring-glow-400/40 transition hover:bg-glow-400/25 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-glow-300"
            >
              打个招呼
            </button>
          </div>

          <div className="mt-6 grid grid-cols-3 gap-3">
            <div className="rounded-2xl border border-white/[0.06] bg-black/20 px-3 py-3">
              <p className="text-[10px] text-slate-500">当前情绪</p>
              <p className="mt-1 text-lg text-glow-300">{MOOD_LABELS[mood]}</p>
            </div>
            <div className="rounded-2xl border border-white/[0.06] bg-black/20 px-3 py-3">
              <p className="text-[10px] text-slate-500">表情帧</p>
              <p className="mt-1 text-lg text-slate-200">{avatar.expression}</p>
            </div>
            <div className="rounded-2xl border border-white/[0.06] bg-black/20 px-3 py-3">
              <p className="text-[10px] text-slate-500">已打招呼</p>
              <p className="mt-1 text-lg text-slate-200">{turns} 次</p>
            </div>
          </div>
        </section>

        <section className="rounded-3xl border border-white/[0.08] bg-white/[0.035] p-6 lg:col-span-5">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-xs tracking-[0.2em] text-slate-400">CORE 连接</h2>
            <StatusBadge tone={CONNECTION_TONE[connection]}>
              {CONNECTION_TEXT[connection]}
            </StatusBadge>
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
            <code className="rounded-lg bg-black/25 px-2 py-1 text-[11px] text-slate-400">
              {coreBaseUrl()}
            </code>
            <button
              type="button"
              onClick={() => {
                void probeCore();
              }}
              className="rounded-full border border-white/10 px-2.5 py-0.5 text-[11px] text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
            >
              探测 /healthz
            </button>
          </div>
          {checkNote ? (
            <p className="mt-3 whitespace-pre-line text-[11px] text-slate-500">
              探测结果：{checkNote}
            </p>
          ) : null}
          {sidecarInfo?.message ? (
            <p className="mt-2 whitespace-pre-line text-[11px] text-slate-500">
              sidecar（{sidecarInfo.phase}）：{sidecarInfo.message}
            </p>
          ) : null}
          {sidecarInfo?.logPath ? (
            <p className="mt-2 break-all text-[11px] text-slate-600">
              日志：<code>{sidecarInfo.logPath}</code>
            </p>
          ) : null}
        </section>

        <section className="rounded-3xl border border-white/[0.08] bg-white/[0.035] p-6 lg:col-span-7">
          <h2 className="text-xs tracking-[0.2em] text-slate-400">环境</h2>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <div className="rounded-2xl border border-white/[0.06] bg-black/20 px-4 py-3">
              <p className="text-[10px] text-slate-500">书房时段</p>
              <p className="mt-1 text-lg text-[#f4ead8]">{timeOfDay.label}</p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {timeOfDay.preview ? "调试预览中" : "跟随本机现实时间"}
              </p>
            </div>
            <div className="rounded-2xl border border-white/[0.06] bg-black/20 px-4 py-3">
              <p className="text-[10px] text-slate-500">当前天气</p>
              <p className="mt-1 text-lg text-[#f4ead8]">
                {weather ? `${weather.label} ${temperature ?? "—"}` : "尚未同步"}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {weather ? `${weather.city} · Open-Meteo` : "可在设置里选城市或自动定位"}
              </p>
            </div>
          </div>
        </section>

        <section className="rounded-3xl border border-white/[0.08] bg-white/[0.035] p-6 lg:col-span-5">
          <h2 className="text-xs tracking-[0.2em] text-slate-400">技术栈</h2>
          <ul className="mt-4 space-y-2 text-xs text-slate-400">
            <li>React 18 · TypeScript · Vite · Tailwind · zustand</li>
            <li>Tauri 2 壳 · Python FastAPI sidecar</li>
            <li>PersonModel 六维 · 记忆两层 · 工具循环</li>
          </ul>
          <p className="mt-4 text-[10px] tracking-[0.22em] text-slate-600">AURALHEART · STATUS</p>
        </section>
      </div>
    </main>
  );
}
