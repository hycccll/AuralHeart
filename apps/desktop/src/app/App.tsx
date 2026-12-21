import { Fragment, useEffect, useState } from "react";

import { connectChat } from "../chat/chatRuntime";
import { loadInitialHistory } from "../chat/history";
import CharacterStage from "../components/CharacterStage";
import CharacterStatusRail from "../components/CharacterStatusRail";
import WeatherLayer from "../components/WeatherLayer";
import { useWeatherStore } from "../store/weatherStore";
import { useWorldStore } from "../store/worldStore";
import ChatView from "../views/ChatView";
import DebugView from "../views/DebugView";
import HomeView from "../views/HomeView";
import MemoryView from "../views/MemoryView";
import SettingsView from "../views/SettingsView";
import { TIME_BANDS, useTimeOfDay } from "./timeOfDay";
import { applySavedWindowSize } from "./windowSize";

type View = "chat" | "memories" | "settings" | "status" | "debug";

const NAV: { id: View; label: string }[] = [
  { id: "chat", label: "聊天" },
  { id: "memories", label: "记忆" },
  { id: "settings", label: "设置" },
  { id: "status", label: "状态" },
  { id: "debug", label: "调试" },
];

function NavGlyph({ view }: { view: View }) {
  const common = {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.6,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className: "h-4 w-4",
    "aria-hidden": true,
  };
  if (view === "chat") {
    return (
      <svg {...common}>
        <path d="M4 5.5h16v10.5H9.5L4 20V5.5Z" />
        <path d="M8 9.5h8M8 12.5h5" />
      </svg>
    );
  }
  if (view === "memories") {
    return (
      <svg {...common}>
        <path d="M5 4.5h10.5a3 3 0 0 1 3 3v12H8a3 3 0 0 1-3-3v-12Z" />
        <path d="M5 16.5a3 3 0 0 1 3-3h10.5M9 8h5M9 11h3" />
      </svg>
    );
  }
  if (view === "settings") {
    return (
      <svg {...common}>
        <path d="M4 7h9M18 7h2M4 17h2M11 17h9" />
        <circle cx="15.5" cy="7" r="2.2" />
        <circle cx="8.5" cy="17" r="2.2" />
      </svg>
    );
  }
  if (view === "status") {
    return (
      <svg {...common}>
        <path d="M3 12h4l2-5 4 10 2-5h6" />
      </svg>
    );
  }
  return (
    <svg {...common}>
      <rect x="3" y="4" width="18" height="16" rx="3" />
      <path d="m7 9 3 3-3 3M13 15h4" />
    </svg>
  );
}

function NavItems({ view, onSelect }: { view: View; onSelect: (next: View) => void }) {
  return (
    <>
      {NAV.map((item) => {
        const active = view === item.id;
        return (
          <button
            key={item.id}
            type="button"
            title={item.label}
            onClick={() => onSelect(item.id)}
            aria-current={active ? "page" : undefined}
            className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] tracking-wider transition ${
              active
                ? "bg-glow-400/15 text-glow-300 shadow-[inset_0_0_0_1px_rgba(242,192,120,0.16)]"
                : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200"
            }`}
          >
            <NavGlyph view={item.id} />
            <span>{item.label}</span>
          </button>
        );
      })}
    </>
  );
}

/** 应用装配入口：聊天是夜色书房舞台；其余四页是带自有顶栏的深色全屏页面。 */
export default function App() {
  const [view, setView] = useState<View>("chat");
  const timeOfDay = useTimeOfDay();
  const weather = useWeatherStore((state) => state.weather);
  const lampOn = useWorldStore((state) => state.lampOn);
  const weatherSummary = weather
    ? `${weather.label}${weather.temperatureC !== null ? ` ${Math.round(weather.temperatureC)}°` : ""}`
    : null;
  const isChat = view === "chat";

  // 连接与历史加载在应用级建立并保持：切页不会断开重连。
  useEffect(() => {
    connectChat();
    void loadInitialHistory();
    void applySavedWindowSize();
    useWeatherStore.getState().init();
    const weatherTimer = window.setInterval(
      () => {
        void useWeatherStore.getState().refresh();
      },
      5 * 60 * 1000,
    );
    return () => window.clearInterval(weatherTimer);
  }, []);

  return (
    <div
      className="relative flex h-screen flex-col overflow-hidden bg-night-950 text-[#e8e3d8]"
      data-time-of-day={timeOfDay.id}
      data-room-lamp={lampOn ? "on" : "off"}
    >
      <div aria-hidden="true" className="absolute inset-0">
        {TIME_BANDS.map((band) => {
          const bandActive = band.id === timeOfDay.id;
          return (
            <Fragment key={band.id}>
              <div
                className="absolute inset-0 bg-cover bg-center transition-opacity duration-[650ms] ease-out"
                style={{
                  backgroundImage: `url("${band.image}")`,
                  opacity: bandActive && lampOn ? 1 : 0,
                }}
              />
              <div
                className="absolute inset-0 bg-cover bg-center transition-opacity duration-[650ms] ease-out"
                style={{
                  backgroundImage: `url("${band.lampOffImage}")`,
                  opacity: bandActive && !lampOn ? 1 : 0,
                }}
              />
            </Fragment>
          );
        })}
        <div className="stage-shade absolute inset-0" />
        {isChat ? <CharacterStage /> : null}
        <WeatherLayer condition={weather?.condition ?? null} />
      </div>

      {isChat ? (
        <>
          <header className="relative z-20 flex shrink-0 items-center justify-center px-3 pt-3">
            <nav
              aria-label="主导航"
              className="glass-panel flex items-center gap-0.5 rounded-full px-1.5 py-1"
            >
              <NavItems view={view} onSelect={setView} />
            </nav>
          </header>

          <div className="relative z-10 flex min-h-0 flex-1">
            <CharacterStatusRail />
            <div className="relative min-h-0 min-w-0 flex-1">
              <ChatView timeLabel={timeOfDay.label} weatherSummary={weatherSummary} />
            </div>
          </div>
        </>
      ) : (
        <div className="relative z-10 flex h-full min-h-0 flex-col bg-[#050b15]/[0.95] backdrop-blur-2xl">
          <div className="flex h-[54px] shrink-0 items-center gap-3 border-b border-white/[0.07] px-5 lg:px-8">
            <div className="flex shrink-0 items-baseline gap-2">
              <span className="font-serif text-lg tracking-[0.22em] text-glow-300">聆心</span>
              <span className="hidden text-[9px] tracking-[0.28em] text-slate-600 sm:inline">
                AURALHEART
              </span>
            </div>
            <nav
              aria-label="主导航"
              className="flex min-w-0 flex-1 items-center justify-center gap-1"
            >
              <NavItems view={view} onSelect={setView} />
            </nav>
            <div className="hidden shrink-0 text-right text-[10px] leading-relaxed text-slate-500 lg:block">
              {timeOfDay.label}
              {weatherSummary ? ` · ${weatherSummary}` : ""}
            </div>
          </div>
          <div className="no-scrollbar min-h-0 flex-1 overflow-y-auto">
            {view === "memories" ? (
              <MemoryView />
            ) : view === "settings" ? (
              <SettingsView />
            ) : view === "debug" ? (
              <DebugView />
            ) : (
              <HomeView />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
