import { useEffect, useState } from "react";

import { checkHealth, coreBaseUrl } from "../api/client";
import { getSidecarStatus, waitForCoreReady, type SidecarStatus } from "../api/sidecar";
import { MOOD_LABELS, useAppStore } from "../store/appStore";
import { staticAvatarRenderer } from "../avatar/avatarRenderer";
import { StatusBadge, type BadgeTone } from "../components/StatusBadge";
import { NIGHT_ROOM } from "../scene/sceneLayout";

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

  const avatar = staticAvatarRenderer.render(mood);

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
    <main className="mx-auto flex min-h-screen w-full max-w-3xl flex-col justify-center gap-8 px-8 py-14">
      <header className="space-y-3 text-center">
        <p className="text-xs uppercase tracking-[0.5em] text-glow-400/70">auralheart · p0</p>
        <h1 className="text-6xl font-light tracking-[0.25em] text-glow-300 drop-shadow-[0_0_28px_rgba(142,168,255,0.35)]">
          {characterName}
        </h1>
        <p className="text-sm text-slate-400">{tagline}</p>
      </header>

      <section className="rounded-3xl border border-night-700 bg-night-900/70 p-8 shadow-soft backdrop-blur">
        <div className="flex flex-col items-center gap-6 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-5">
            <div
              className="flex h-20 w-20 items-center justify-center rounded-full border border-glow-400/40 bg-night-800 text-2xl text-glow-300"
              role="img"
              aria-label={avatar.alt}
            >
              {avatar.glyph}
            </div>
            <div className="space-y-1">
              <p className="text-sm text-slate-300">
                当前情绪：<span className="text-glow-300">{MOOD_LABELS[mood]}</span>
              </p>
              <p className="text-xs text-slate-500">表情帧：{avatar.expression}</p>
              <p className="text-xs text-slate-500">
                已打招呼 <span className="text-slate-300">{turns}</span> 次
              </p>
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

        <div className="mt-8 space-y-3 border-t border-night-700 pt-6">
          <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
            <span>core 服务：</span>
            <StatusBadge tone={CONNECTION_TONE[connection]}>
              {CONNECTION_TEXT[connection]}
            </StatusBadge>
            <code className="rounded bg-night-800 px-2 py-0.5 text-[11px] text-slate-400">
              {coreBaseUrl()}
            </code>
            <button
              type="button"
              onClick={() => {
                void probeCore();
              }}
              className="rounded border border-night-700 px-2 py-0.5 text-[11px] text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
            >
              探测 /healthz
            </button>
          </div>
          {checkNote ? (
            <p className="whitespace-pre-line text-[11px] text-slate-500">
              探测结果：{checkNote}
            </p>
          ) : null}
          {sidecarInfo?.message ? (
            <p className="whitespace-pre-line text-[11px] text-slate-500">
              sidecar（{sidecarInfo.phase}）：{sidecarInfo.message}
            </p>
          ) : null}
          {sidecarInfo?.logPath ? (
            <p className="break-all text-[11px] text-slate-600">
              日志：<code>{sidecarInfo.logPath}</code>
            </p>
          ) : null}
        </div>
      </section>

      <footer className="space-y-2 text-center">
        <p className="text-[11px] text-slate-600">
          场景占位：{NIGHT_ROOM.name} ·{' '}
          {NIGHT_ROOM.anchors.map((anchor) => anchor.label).join(" / ")}
        </p>
        <p className="text-[11px] text-slate-600">
          脚手架自检：React 18 + TypeScript + Vite + Tailwind + zustand（store 驱动渲染）
        </p>
        <p className="text-[11px] text-slate-600">
          T0-4：Rust 侧拉起 Python sidecar，/healthz 通过后才标记可用；关窗会终止整棵进程树
        </p>
      </footer>
    </main>
  );
}
