/**
 * 澄音自己的房间状态（只读镜像）。
 *
 * - 唯一来源是服务端 `world.snapshot` / `action.start`；前端没有任何“用户开关灯”的 action。
 * - `actionSerial` 在每次真实动作时 +1，供环境层判断是否有新动作（动画重播等）。
 */
import { create } from "zustand";

export interface WorldViewState {
  lampOn: boolean;
  lampChangedAt: string | null;
  lampReason: string | null;
  lampChangedBy: string | null;
  updatedAt: string | null;
  lastActionId: string | null;
  lastActionKind: string | null;
  actionSerial: number;
}

export const INITIAL_WORLD_STATE: WorldViewState = {
  lampOn: false,
  lampChangedAt: null,
  lampReason: null,
  lampChangedBy: null,
  updatedAt: null,
  lastActionId: null,
  lastActionKind: null,
  actionSerial: 0,
};

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

export interface WorldStore extends WorldViewState {
  applySnapshot(payload: Record<string, unknown>): void;
  applyAction(payload: Record<string, unknown>): void;
  reset(): void;
}

export const useWorldStore = create<WorldStore>()((set) => ({
  ...INITIAL_WORLD_STATE,
  applySnapshot: (payload) =>
    set((state) => ({
      lampOn: typeof payload.lampOn === "boolean" ? payload.lampOn : state.lampOn,
      lampChangedAt: stringOrNull(payload.lampChangedAt),
      lampReason: stringOrNull(payload.lampReason),
      lampChangedBy: stringOrNull(payload.lampChangedBy),
      updatedAt: stringOrNull(payload.updatedAt),
    })),
  applyAction: (payload) => {
    if (payload.kind !== "lamp" || typeof payload.value !== "boolean") {
      return;
    }
    set((state) => ({
      lampOn: payload.value as boolean,
      lampChangedAt: stringOrNull(payload.at) ?? state.lampChangedAt,
      lampReason: stringOrNull(payload.reason) ?? state.lampReason,
      lampChangedBy: stringOrNull(payload.source) ?? state.lampChangedBy,
      updatedAt: stringOrNull(payload.at) ?? state.updatedAt,
      lastActionId: stringOrNull(payload.actionId) ?? state.lastActionId,
      lastActionKind: "lamp",
      actionSerial: state.actionSerial + 1,
    }));
  },
  reset: () => set(INITIAL_WORLD_STATE),
}));
