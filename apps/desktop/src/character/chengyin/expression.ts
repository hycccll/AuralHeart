/**
 * 澄音临时分层 rig 的表情 / 口型映射（纯数据 + 纯函数，不依赖 React）。
 *
 * 表情只调 CSS 变量（眼开合、眉位置/角度）和 rest 嘴型；说话时按时间轮换 4 种嘴型。
 * 这些“参数名”以后可直接映射到 Live2D 的 eyeOpen / browY / mouthOpen 参数。
 */

export type ChengyinExpression = "calm" | "warm" | "curious";

export type MouthShape = "rest" | "curious" | "talk_small" | "talk_mid" | "talk_large";

export interface ExpressionTuning {
  /** 眼睛纵向开合倍率（还会与眨眼 `--idle-blink` 相乘） */
  eyeOpen: number;
  /** 眉毛竖向偏移：负数是往上 */
  browLeftY: number;
  browLeftTilt: number;
  browRightY: number;
  browRightTilt: number;
  /** 不说话时的嘴型 */
  restMouth: MouthShape;
}

export const EXPRESSION_TUNING: Record<ChengyinExpression, ExpressionTuning> = {
  calm: {
    eyeOpen: 1,
    browLeftY: 0,
    browLeftTilt: 0,
    browRightY: 0,
    browRightTilt: 0,
    restMouth: "rest",
  },
  warm: {
    eyeOpen: 0.9,
    browLeftY: -1.4,
    browLeftTilt: 0,
    browRightY: -1.4,
    browRightTilt: 0,
    restMouth: "rest",
  },
  curious: {
    eyeOpen: 1.04,
    browLeftY: -4,
    browLeftTilt: -4,
    browRightY: 0.5,
    browRightTilt: 0,
    restMouth: "curious",
  },
};

const MOUTH_ROOT = "/character/chengyin/expressions/";

/** rest 用 manifest 里的原画 mouth 层；其余是 expressions/ 下的新 sprite。 */
export const MOUTH_VARIANT_PATHS: Record<Exclude<MouthShape, "rest">, string> = {
  curious: `${MOUTH_ROOT}mouth_curious.png`,
  talk_small: `${MOUTH_ROOT}mouth_talk_small.png`,
  talk_mid: `${MOUTH_ROOT}mouth_talk_mid.png`,
  talk_large: `${MOUTH_ROOT}mouth_talk_large.png`,
};

export const MOUTH_PRELOAD_URLS: readonly string[] = Object.values(MOUTH_VARIANT_PATHS);

/** 说话时的口型循环（每格约 95ms，8 格 ≈ 0.76s 一轮；含两次合嘴）。 */
export const LIP_CYCLE: readonly MouthShape[] = [
  "talk_mid",
  "talk_small",
  "rest",
  "talk_large",
  "talk_small",
  "talk_mid",
  "rest",
  "talk_small",
];
export const LIP_CYCLE_MS = 95;

export function mouthFor(
  expression: ChengyinExpression,
  speaking: boolean,
  elapsedMs: number,
): MouthShape {
  if (!speaking) return EXPRESSION_TUNING[expression].restMouth;
  const step = Math.max(0, Math.floor(elapsedMs / LIP_CYCLE_MS));
  return LIP_CYCLE[step % LIP_CYCLE.length];
}

export function mouthImage(shape: MouthShape, restSrc: string): string {
  return shape === "rest" ? restSrc : MOUTH_VARIANT_PATHS[shape];
}

/** 表情涉及的 CSS 变量（由 ChengyinSpriteStage 写到自己 root 上；不写全局）。 */
export function expressionCssVariables(expression: ChengyinExpression): Record<string, string> {
  const tuning = EXPRESSION_TUNING[expression];
  return {
    "--idle-eye-open": tuning.eyeOpen.toFixed(3),
    "--idle-brow-l-y": `${tuning.browLeftY.toFixed(2)}px`,
    "--idle-brow-l-tilt": `${tuning.browLeftTilt.toFixed(2)}deg`,
    "--idle-brow-r-y": `${tuning.browRightY.toFixed(2)}px`,
    "--idle-brow-r-tilt": `${tuning.browRightTilt.toFixed(2)}deg`,
  };
}
