import { existsSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import {
  TIME_BANDS,
  currentTimeOfDay,
  isTimeOfDay,
  readTimePreview,
  timeBandFor,
  timeBandImage,
  timeOfDayForHour,
} from "./timeOfDay";

describe("time of day bands", () => {
  it("maps local hours to dawn/day/dusk/night at the boundaries", () => {
    expect(timeOfDayForHour(4)).toBe("night");
    expect(timeOfDayForHour(5)).toBe("dawn");
    expect(timeOfDayForHour(7.9)).toBe("dawn");
    expect(timeOfDayForHour(8)).toBe("day");
    expect(timeOfDayForHour(16.9)).toBe("day");
    expect(timeOfDayForHour(17)).toBe("dusk");
    expect(timeOfDayForHour(19.9)).toBe("dusk");
    expect(timeOfDayForHour(20)).toBe("night");
    expect(timeOfDayForHour(23)).toBe("night");
    expect(timeOfDayForHour(0)).toBe("night");
  });

  it("uses the local Date hour for currentTimeOfDay", () => {
    const noon = new Date(2026, 11, 20, 12, 0, 0);
    const morning = new Date(2026, 11, 20, 6, 30, 0);
    expect(currentTimeOfDay(noon)).toBe("day");
    expect(currentTimeOfDay(morning)).toBe("dawn");
  });

  it("has four distinct images and readable labels", () => {
    expect(TIME_BANDS).toHaveLength(4);
    expect(new Set(TIME_BANDS.map((band) => band.image)).size).toBe(4);
    expect(new Set(TIME_BANDS.map((band) => band.lampOffImage)).size).toBe(4);
    for (const band of TIME_BANDS) {
      expect(band.image.startsWith("/backgrounds/")).toBe(true);
      expect(band.lampOffImage.startsWith("/backgrounds/")).toBe(true);
      expect(band.lampOffImage).not.toBe(band.image);
      expect(timeBandImage(band, true)).toBe(band.image);
      expect(timeBandImage(band, false)).toBe(band.lampOffImage);
      expect(timeBandFor(band.id).label).toBe(band.label);
      expect(isTimeOfDay(band.id)).toBe(true);
    }
    expect(isTimeOfDay("noon")).toBe(false);
  });

  it("reads only valid preview values", () => {
    const storage = {
      getItem: (key: string) => (key.includes("time-preview") ? "dusk" : null),
    };
    expect(readTimePreview(storage)).toBe("dusk");
    expect(readTimePreview({ getItem: () => "noon" })).toBeNull();
    expect(readTimePreview(null)).toBeNull();
  });

  it("has both lamp-on and lamp-off background assets on disk", () => {
    const publicRoot = join(process.cwd(), "public");
    for (const band of TIME_BANDS) {
      expect(existsSync(join(publicRoot, band.image.replace(/^\//, "")))).toBe(true);
      expect(existsSync(join(publicRoot, band.lampOffImage.replace(/^\//, "")))).toBe(true);
    }
  });
});
