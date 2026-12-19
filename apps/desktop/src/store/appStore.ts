import { create } from "zustand";

/** P0 的表现层情绪枚举，后续由 feeling / PersonModel 投影驱动。 */
export type Mood = "calm" | "warm" | "curious";

/** core 服务（Python sidecar）的连接状态。 */
export type CoreConnection = "unknown" | "checking" | "online" | "offline";

export interface AppState {
  /** 角色名，P0 固定「澄音」 */
  characterName: string;
  /** 首页占位文案 */
  tagline: string;
  /** 当前情绪，驱动立绘表情 */
  mood: Mood;
  /** 本地交互计数：每点一次「打招呼」+1，用来证明 store 不是摆设 */
  turns: number;
  /** core 连接状态 */
  connection: CoreConnection;
  /** 最近一次打招呼的时间戳（毫秒），null 表示还没打过 */
  lastGreetingAt: number | null;
  greet: () => void;
  setMood: (mood: Mood) => void;
  setConnection: (connection: CoreConnection) => void;
}

const MOOD_CYCLE: readonly Mood[] = ["calm", "warm", "curious"];

export const useAppStore = create<AppState>()((set) => ({
  characterName: "澄音",
  tagline: "她还没完全醒来，但已经在听你说话了。",
  mood: "calm",
  turns: 0,
  connection: "unknown",
  lastGreetingAt: null,
  greet: () =>
    set((state) => {
      const nextIndex = (MOOD_CYCLE.indexOf(state.mood) + 1) % MOOD_CYCLE.length;
      return {
        turns: state.turns + 1,
        mood: MOOD_CYCLE[nextIndex],
        lastGreetingAt: Date.now(),
      };
    }),
  setMood: (mood) => set({ mood }),
  setConnection: (connection) => set({ connection }),
}));

export const MOOD_LABELS: Record<Mood, string> = {
  calm: "平静",
  warm: "温和",
  curious: "好奇",
};
