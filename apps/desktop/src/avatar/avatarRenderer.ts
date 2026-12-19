import type { Mood } from "../store/appStore";

/** 单帧立绘：P0 用字形占位，P1 换成切图/Live2D 时接口不变。 */
export interface AvatarFrame {
  /** 占位字形，之后由图片资源替代 */
  glyph: string;
  /** 表情名，供调试面板与动作协议引用 */
  expression: string;
  /** 无障碍描述 */
  alt: string;
}

export interface AvatarRenderer {
  readonly id: string;
  render(mood: Mood): AvatarFrame;
}

const FRAMES: Record<Mood, AvatarFrame> = {
  calm: { glyph: "◜◡◝", expression: "neutral", alt: "澄音，神情平静" },
  warm: { glyph: "◜ᴗ◝", expression: "smile", alt: "澄音，微笑" },
  curious: { glyph: "◜o◝", expression: "curious", alt: "澄音，好奇地偏了偏头" },
};

/** 静态立绘渲染器（M6-1 接口的最简实现）。 */
export const staticAvatarRenderer: AvatarRenderer = {
  id: "static-p0",
  render: (mood) => FRAMES[mood],
};
