/**
 * 临时 2D 分层 rig（不是 Live2D/Cubism）。
 *
 * 所有 transform 引用 CSS 变量，由 ChengyinSpriteStage 的 rAF 更新：
 *   --idle-breath-y / --idle-drift-x / --idle-hair-x / --idle-hair-angle /
 *   --idle-hair-back-x / --idle-hair-back-angle / --idle-blink /
 *   --idle-eye-open / --idle-brow-{l,r}-{y,tilt}（后一组来自 expression.ts）。
 * 这里只决定每个语义层属于哪个动画组、绕哪个点变形。
 */

export interface LayerRig {
  transform?: string;
  transformOrigin?: string;
}

const BREATH = "translateY(var(--idle-breath-y, 0px))";
const DRIFT = " translateX(var(--idle-drift-x, 0px))";
const BLINK = " scaleY(var(--idle-blink, 1))";
const EYE_OPEN = " scaleY(var(--idle-eye-open, 1))";

const HEAD_ONLY = new Set(["face", "ears_r", "ears_l", "nose", "mouth"]);

const EYE_LAYERS = new Set([
  "eyewhite_r",
  "eyewhite_l",
  "irides_l",
  "eyelash_l",
  "irides_r",
  "eyelash_r",
]);

/** 左/右眼组三层共用的缩放中心（1536 画布百分比），来自 PSD (6) 图层 bbox 并集中心。 */
const EYE_ORIGINS: Record<"l" | "r", string> = {
  l: "50.59% 13.31%",
  r: "45.05% 13.48%",
};

/** 眉毛各自的中心（1536 画布百分比），让表情小角度旋转不绕整张画布中心。 */
const EYEBROW_ORIGINS: Record<string, string> = {
  eyebrow_l: "50.23% 11.52%",
  eyebrow_r: "45.12% 11.69%",
};
const EYEBROW_TRANSFORMS: Record<string, string> = {
  eyebrow_l:
    `${BREATH}${DRIFT} translateY(var(--idle-brow-l-y, 0px)) ` +
    "rotate(var(--idle-brow-l-tilt, 0deg))",
  eyebrow_r:
    `${BREATH}${DRIFT} translateY(var(--idle-brow-r-y, 0px)) ` +
    "rotate(var(--idle-brow-r-tilt, 0deg))",
};

const UPPER_BODY = new Set(["topwear", "handwear_r", "handwear_l", "neck"]);
const FRONT_HAIR = new Set(["front_hair", "headwear"]);
const HAIR_ORIGIN = "47.3% 6.5%";

const FRONT_HAIR_TRANSFORM = `${BREATH}${DRIFT} translateX(var(--idle-hair-x, 0px)) rotate(var(--idle-hair-angle, 0deg))`;
const BACK_HAIR_TRANSFORM =
  `${BREATH}${DRIFT} translateX(var(--idle-hair-back-x, 0px)) ` +
  "rotate(var(--idle-hair-back-angle, 0deg))";

export function rigForLayer(layerId: string): LayerRig {
  if (UPPER_BODY.has(layerId)) {
    return { transform: BREATH };
  }
  if (EYE_LAYERS.has(layerId)) {
    const side = layerId.endsWith("_l") ? "l" : "r";
    return {
      transform: `${BREATH}${DRIFT}${EYE_OPEN}${BLINK}`,
      transformOrigin: EYE_ORIGINS[side],
    };
  }
  if (layerId in EYEBROW_TRANSFORMS) {
    return { transform: EYEBROW_TRANSFORMS[layerId], transformOrigin: EYEBROW_ORIGINS[layerId] };
  }
  if (HEAD_ONLY.has(layerId)) {
    return { transform: `${BREATH}${DRIFT}` };
  }
  if (FRONT_HAIR.has(layerId)) {
    return { transform: FRONT_HAIR_TRANSFORM, transformOrigin: HAIR_ORIGIN };
  }
  if (layerId === "back_hair") {
    return { transform: BACK_HAIR_TRANSFORM, transformOrigin: HAIR_ORIGIN };
  }
  // legwear / shoes / bottomwear：静止（呼吸只带动上身，脚踩在地上）。
  return {};
}
