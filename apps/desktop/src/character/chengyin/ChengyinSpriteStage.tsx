/**
 * 临时网页原生分层待机表现（不是 Live2D/Cubism）。
 *
 * 只依赖 public/character/chengyin/ 下的 manifest + 23 层 PNG；任何加载失败都回退到静态
 * base.webp。所有动画变量都写在这个组件的 root 上，useEffect 清理 rAF 与 media listener，
 * 没有全局状态/监听器。以后换官方 Live2D：只替换 CharacterStage 这个入口即可。
 */
import { useEffect, useRef, useState, type CSSProperties } from "react";

import { BLINK_DURATION_MS, blinkScale, idlePose, nextBlinkDelay } from "./idleMotion";
import { rigForLayer } from "./rig";

interface LayerFile {
  id: string;
  file: string;
}

interface CharacterManifest {
  layers?: LayerFile[];
}

const ASSET_ROOT = "/character/chengyin/";
const BASE_IMAGE = `${ASSET_ROOT}base.webp`;
const SIZE = "clamp(378px, 71.2vh, 587px)";

const NEUTRAL_VARIABLES: Record<string, string> = {
  "--idle-breath-y": "0px",
  "--idle-drift-x": "0px",
  "--idle-hair-x": "0px",
  "--idle-hair-angle": "0deg",
  "--idle-hair-back-x": "0px",
  "--idle-hair-back-angle": "0deg",
  "--idle-blink": "1",
};

const STAGE_STYLE = {
  left: "calc(50% - 198px)",
  bottom: "12px",
  height: SIZE,
  width: SIZE,
  ...NEUTRAL_VARIABLES,
} as CSSProperties;

function loadImage(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve();
    image.onerror = () => reject(new Error(`image load failed: ${src}`));
    image.src = src;
  });
}

export default function ChengyinSpriteStage() {
  const rootRef = useRef<HTMLDivElement>(null);
  const [layers, setLayers] = useState<LayerFile[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load(): Promise<void> {
      try {
        const response = await fetch(`${ASSET_ROOT}manifest.json`);
        if (!response.ok) throw new Error(`manifest ${response.status}`);
        const manifest = (await response.json()) as CharacterManifest;
        const files = manifest.layers;
        if (!Array.isArray(files) || files.length === 0) {
          throw new Error("manifest has no layers");
        }
        if (
          !files.every((layer) => typeof layer.id === "string" && typeof layer.file === "string")
        ) {
          throw new Error("manifest layer shape");
        }
        await Promise.all(files.map((layer) => loadImage(`${ASSET_ROOT}${layer.file}`)));
        if (!cancelled) setLayers(files);
      } catch {
        // 保持静态 base.webp 回退；聊天不受影响。
        if (!cancelled) setLayers(null);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (layers === null) return;
    const root = rootRef.current;
    if (root === null) return;

    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    let raf = 0;
    let running = false;
    let lastFrame = 0;
    let start = 0;
    let nextBlinkAt = 0;
    let blinkStartedAt = -1;

    const setVariable = (name: string, value: string) => root.style.setProperty(name, value);
    const setNeutral = () => {
      for (const [name, value] of Object.entries(NEUTRAL_VARIABLES)) setVariable(name, value);
    };
    const stop = () => {
      running = false;
      if (raf !== 0) cancelAnimationFrame(raf);
      raf = 0;
      setNeutral();
    };

    const frame = (now: number) => {
      if (!running) return;
      raf = requestAnimationFrame(frame);
      if (now - lastFrame < 30) return; // 待机动作 ~30fps 足够，省一点 CPU
      lastFrame = now;
      const pose = idlePose((now - start) / 1000);
      setVariable("--idle-breath-y", `${pose.breathY.toFixed(3)}px`);
      setVariable("--idle-drift-x", `${pose.driftX.toFixed(3)}px`);
      setVariable("--idle-hair-x", `${pose.hairX.toFixed(3)}px`);
      setVariable("--idle-hair-angle", `${pose.hairAngle.toFixed(3)}deg`);
      setVariable("--idle-hair-back-x", `${pose.hairBackX.toFixed(3)}px`);
      setVariable("--idle-hair-back-angle", `${pose.hairBackAngle.toFixed(3)}deg`);

      if (blinkStartedAt < 0 && now >= nextBlinkAt) blinkStartedAt = now;
      let blink = 1;
      if (blinkStartedAt >= 0) {
        const progress = (now - blinkStartedAt) / BLINK_DURATION_MS;
        if (progress >= 1) {
          blinkStartedAt = -1;
          nextBlinkAt = now + nextBlinkDelay();
        } else {
          blink = blinkScale(progress);
        }
      }
      setVariable("--idle-blink", blink.toFixed(3));
    };

    const startLoop = () => {
      if (media.matches) {
        setNeutral();
        return;
      }
      start = performance.now();
      lastFrame = 0;
      blinkStartedAt = -1;
      nextBlinkAt = start + nextBlinkDelay() + 800;
      running = true;
      raf = requestAnimationFrame(frame);
    };

    startLoop();
    const onMotionChange = () => {
      stop();
      startLoop();
    };
    media.addEventListener("change", onMotionChange);

    return () => {
      media.removeEventListener("change", onMotionChange);
      stop();
    };
  }, [layers]);

  return (
    <div
      ref={rootRef}
      aria-hidden="true"
      data-character="chengyin"
      data-character-mode={layers === null ? "static-base" : "sprite-idle"}
      className="pointer-events-none absolute z-[1] hidden -translate-x-1/2 select-none lg:block"
      style={STAGE_STYLE}
    >
      <div className="absolute bottom-[1.5%] left-1/2 h-[3.4%] w-[25%] -translate-x-1/2 rounded-[50%] bg-black/40 blur-xl" />
      {layers === null ? (
        <img
          src={BASE_IMAGE}
          alt=""
          draggable={false}
          className="absolute left-1/2 top-[2.97%] h-[96.09%] w-auto -translate-x-1/2"
        />
      ) : (
        <div className="relative h-full w-full">
          {layers.map((layer) => (
            <img
              key={layer.id}
              src={`${ASSET_ROOT}${layer.file}`}
              alt=""
              draggable={false}
              loading="eager"
              className="absolute inset-0 h-full w-full"
              style={rigForLayer(layer.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
