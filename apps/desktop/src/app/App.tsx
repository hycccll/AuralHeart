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
  { id: "status", label: "运行状态" },
  { id: "debug", label: "调试" },
];

/** 应用装配入口：聊天 / 记忆 / 设置 / 运行状态；WS 连接在应用级建立。 */
export default function App() {
  const [view, setView] = useState<View>("chat");

  // 连接在应用级建立并保持：切页不会断开重连。
  useEffect(() => {
    connectChat();
    void loadInitialHistory();
  }, []);

  return (
    <div className="flex h-screen flex-col bg-night-950">
      <header className="flex flex-wrap items-center justify-end gap-3 border-b border-night-700 px-6 py-3">
        <nav className="flex gap-1" aria-label="主导航">
          {NAV.map((item) => {
            const active = view === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setView(item.id)}
                aria-current={active ? "page" : undefined}
                className={`rounded-full px-4 py-1.5 text-xs transition ${
                  active
                    ? "bg-glow-400/15 text-glow-300 ring-1 ring-inset ring-glow-400/40"
                    : "text-slate-400 hover:text-glow-300"
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </nav>
      </header>

      <div className="min-h-0 flex-1">
        {view === "chat" ? (
          <ChatView />
        ) : view === "memories" ? (
          <MemoryView />
        ) : view === "settings" ? (
          <SettingsView />
        ) : view === "debug" ? (
          <DebugView />
        ) : (
          <div className="h-full overflow-y-auto">
            <HomeView />
          </div>
        )}
      </div>
    </div>
  );
}
