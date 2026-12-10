/** 场景物件锚点。坐标是百分比，便于跟随窗口缩放。 */
export type SceneAnchorId = "desk" | "bed" | "window";

export interface SceneAnchor {
  id: SceneAnchorId;
  /** 中文名，调试面板直接显示 */
  label: string;
  /** 相对场景的百分比位置 */
  x: number;
  y: number;
  /** 该锚点可触发的动作标签，P0 只做展示 */
  actions: string[];
}

export interface SceneLayout {
  id: string;
  name: string;
  /** 背景图路径；null 表示纯色占位 */
  background: string | null;
  anchors: SceneAnchor[];
}

export const NIGHT_ROOM: SceneLayout = {
  id: "room-night",
  name: "夜间房间",
  background: null,
  anchors: [
    { id: "desk", label: "书桌", x: 28, y: 62, actions: ["打字", "用手机"] },
    { id: "bed", label: "床", x: 72, y: 70, actions: ["休息", "发呆"] },
    { id: "window", label: "窗边", x: 50, y: 34, actions: ["看外面", "发呆"] },
  ],
};

export function findAnchor(
  layout: SceneLayout,
  id: SceneAnchorId,
): SceneAnchor | undefined {
  return layout.anchors.find((anchor) => anchor.id === id);
}
