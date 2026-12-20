/** 临时分层立绘的待机节奏（纯函数，一秒内的相位）。 */

export const BLINK_CLOSED_SCALE = 0.08;
export const BLINK_DURATION_MS = 180;
export const IDLE_PERIODS = {
  breath: 5.6,
  hair: 7.4,
  hairBack: 8.1,
  drift: 13.2,
} as const;

export interface IdlePose {
  /** 上身/头随呼吸上提的像素（<=0） */
  breathY: number;
  /** 前发横向轻摆的像素 */
  hairX: number;
  /** 前发轻摆的角度 */
  hairAngle: number;
  /** 后发的横向轻摆（相位略慢） */
  hairBackX: number;
  /** 后发轻摆的角度 */
  hairBackAngle: number;
  /** 头部极小的水平漂移 */
  driftX: number;
}

function sinPeriod(seconds: number, period: number, phase = 0): number {
  return Math.sin((seconds / period) * Math.PI * 2 + phase);
}

export function idlePose(seconds: number): IdlePose {
  const breath01 = 0.5 + 0.5 * sinPeriod(seconds, IDLE_PERIODS.breath, -Math.PI / 2);
  return {
    breathY: -1.25 * breath01,
    hairX: 0.65 * sinPeriod(seconds, IDLE_PERIODS.hair),
    hairAngle: 0.4 * sinPeriod(seconds, IDLE_PERIODS.hair, 0.25),
    hairBackX: 0.45 * sinPeriod(seconds, IDLE_PERIODS.hairBack, -0.35),
    hairBackAngle: -0.32 * sinPeriod(seconds, IDLE_PERIODS.hairBack, -0.15),
    driftX: 0.38 * sinPeriod(seconds, IDLE_PERIODS.drift),
  };
}

function easeOutCubic(value: number): number {
  return 1 - (1 - value) ** 3;
}

function easeInOutCubic(value: number): number {
  return value < 0.5 ? 4 * value ** 3 : 1 - (-2 * value + 2) ** 3 / 2;
}

/** 眨眼进度 0→1 的眼睛纵向缩放：快速合上、停一下、再慢慢张开。 */
export function blinkScale(progress: number): number {
  if (progress <= 0 || progress >= 1) {
    return 1;
  }
  const closeEnd = 0.28;
  const holdEnd = 0.46;
  if (progress < closeEnd) {
    const eased = easeOutCubic(progress / closeEnd);
    return 1 - (1 - BLINK_CLOSED_SCALE) * eased;
  }
  if (progress < holdEnd) {
    return BLINK_CLOSED_SCALE;
  }
  const eased = easeInOutCubic((progress - holdEnd) / (1 - holdEnd));
  return BLINK_CLOSED_SCALE + (1 - BLINK_CLOSED_SCALE) * eased;
}

/** 两次自然眨眼之间的间隔（毫秒）。 */
export function nextBlinkDelay(random: () => number = Math.random): number {
  return 2600 + Math.max(0, Math.min(1, random())) * 3600;
}
