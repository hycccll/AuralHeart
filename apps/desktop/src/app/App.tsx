import { useEffect, useState } from "react";

import { connectChat } from "../chat/chatRuntime";
import { loadInitialHistory } from "../chat/history";
import ChatView from "../views/ChatView";
import DebugView from "../views/DebugView";
import HomeView from "../views/HomeView";
import MemoryView from "../views/MemoryView";
import SettingsView from "../views/SettingsView";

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
    className: "h-5 w-5",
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

/** 应用装配入口：全屏夜色书房舞台 + 左侧竖导航 + 玻璃页面。 */
export default function App() {
  const [view, setView] = useState<View>("chat");

  // 连接与历史加载在应用级建立并保持：切页不会断开重连。
  useEffect(() => {
    connectChat();
    void loadInitialHistory();
  }, []);

  return (
    <div className="relative h-screen overflow-hidden bg-night-950 text-[#e8e3d8]">
      <div aria-hidden="true" className="absolute inset-0">
        <div className="absolute inset-0 bg-[url('/backgrounds/night-studio.png')] bg-cover bg-center" />
        <div className="stage-shade absolute inset-0" />
      </div>

      <div className="relative z-10 flex h-full min-w-0">
        <aside
          aria-label="主导航"
          className="flex w-[76px] shrink-0 flex-col items-center border-r border-white/[0.06] bg-[#040913]/55 px-2 py-4 backdrop-blur-xl"
        >
          <div
            title="聆心"
            className="mb-7 flex h-11 w-11 items-center justify-center rounded-2xl border border-[#f2c078]/30 bg-[#f2c078]/10 font-serif text-2xl text-[#f2c078] shadow-[0_0_24px_-10px_rgba(242,192,120,0.5)]"
          >
            聆
          </div>
          <nav className="flex flex-1 flex-col items-center gap-1.5">
            {NAV.map((item) => {
              const active = view === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  title={item.label}
                  onClick={() => setView(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`flex w-full flex-col items-center gap-1 rounded-2xl px-1 py-2.5 text-[10px] tracking-wider transition ${
                    active
                      ? "bg-[#f2c078]/15 text-[#f5d9ac] shadow-[inset_0_0_0_1px_rgba(242,192,120,0.16)]"
                      : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200"
                  }`}
                >
                  <NavGlyph view={item.id} />
                  {item.label}
                </button>
              );
            })}
          </nav>
          <p className="mt-3 text-[9px] tracking-[0.28em] text-slate-600">A.H.</p>
        </aside>

        <div className="relative min-h-0 min-w-0 flex-1">
          {view === "chat" ? (
            <ChatView />
          ) : (
            <div className="flex h-full min-h-0 justify-center p-3 lg:p-5">
              <div className="glass-panel flex h-full min-h-0 w-full max-w-6xl flex-col overflow-hidden">
                <div className="min-h-0 flex-1 overflow-y-auto">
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
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
