import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { blinkScale, idlePose, nextBlinkDelay } from "./idleMotion";
import { rigForLayer } from "./rig";

describe("chengyin idle motion", () => {
  it("keeps breathing/hair motion within tiny subtle ranges", () => {
    for (let t = 0; t <= 30; t += 0.25) {
      const pose = idlePose(t);
      expect(pose.breathY).toBeLessThanOrEqual(0);
      expect(pose.breathY).toBeGreaterThanOrEqual(-1.25);
      expect(Math.abs(pose.hairX)).toBeLessThanOrEqual(0.65);
      expect(Math.abs(pose.hairAngle)).toBeLessThanOrEqual(0.4);
      expect(Math.abs(pose.hairBackX)).toBeLessThanOrEqual(0.45);
      expect(Math.abs(pose.hairBackAngle)).toBeLessThanOrEqual(0.32);
      expect(Math.abs(pose.driftX)).toBeLessThanOrEqual(0.38);
    }
    expect(idlePose(0).breathY).toBeCloseTo(0, 5);
    expect(idlePose(2.8).breathY).toBeLessThan(-1.2);
  });

  it("blinks fast to nearly closed then reopens", () => {
    expect(blinkScale(0)).toBe(1);
    expect(blinkScale(1)).toBe(1);
    expect(blinkScale(-0.2)).toBe(1);
    expect(blinkScale(0.1)).toBeLessThan(1);
    expect(blinkScale(0.32)).toBe(0.08);
    expect(blinkScale(0.44)).toBe(0.08);
    expect(blinkScale(0.8)).toBeGreaterThan(0.08);
    expect(blinkScale(0.8)).toBeLessThan(1);
  });

  it("schedules natural blink gaps deterministically from a random source", () => {
    expect(nextBlinkDelay(() => 0)).toBe(2600);
    expect(nextBlinkDelay(() => 1)).toBe(6200);
    expect(nextBlinkDelay(() => -3)).toBe(2600);
  });

  it("assigns the eye layers a shared per-eye origin and squash", () => {
    const left = rigForLayer("eyelash_l");
    expect(left.transform).toContain("scaleY(var(--idle-blink");
    expect(left.transformOrigin).toBe("50.59% 13.31%");
    expect(rigForLayer("eyewhite_l").transformOrigin).toBe(left.transformOrigin);
    expect(rigForLayer("irides_l").transformOrigin).toBe(left.transformOrigin);
    expect(rigForLayer("irides_r").transformOrigin).toBe("45.05% 13.48%");
    expect(rigForLayer("legwear")).toEqual({});
    expect(rigForLayer("shoes")).toEqual({});
    expect(rigForLayer("front_hair").transform).toContain("rotate(var(--idle-hair-angle");
    expect(rigForLayer("headwear").transform).toBe(rigForLayer("front_hair").transform);
    expect(rigForLayer("topwear").transform).toContain("translateY(var(--idle-breath-y");
  });

  it("has all runtime layers and base image referenced by the manifest", () => {
    const root = join(process.cwd(), "public", "character", "chengyin");
    const manifest = JSON.parse(readFileSync(join(root, "manifest.json"), "utf-8")) as {
      base: string;
      canvas: { width: number; height: number };
      layers: { id: string; file: string }[];
    };
    expect(manifest.canvas).toEqual({ width: 1536, height: 1536 });
    expect(manifest.layers).toHaveLength(23);
    expect(existsSync(join(root, manifest.base))).toBe(true);
    for (const layer of manifest.layers) {
      expect(existsSync(join(root, layer.file)), layer.file).toBe(true);
    }
    const ids = manifest.layers.map((layer) => layer.id);
    expect(ids).toContain("shoes");
    expect(ids).toContain("headwear");
    expect(ids).not.toContain("hairclip");
    expect(ids).not.toContain("ribbon");
    expect(ids).not.toContain("belt_buckle");
    expect(ids.indexOf("shoes")).toBe(ids.indexOf("legwear") + 1);
  });
});
