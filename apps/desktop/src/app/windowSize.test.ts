import { describe, expect, it } from "vitest";

import {
  MIN_WINDOW_SIZE,
  WINDOW_SIZE_PRESETS,
  WINDOW_SIZE_STORAGE_KEY,
  normalizeWindowSize,
  readSavedWindowSize,
} from "./windowSize";

describe("window size settings", () => {
  it("normalizes integer sizes and rejects out-of-range values", () => {
    expect(normalizeWindowSize(1280.4, 800.6)).toEqual({ width: 1280, height: 801 });
    expect(normalizeWindowSize(MIN_WINDOW_SIZE.width, MIN_WINDOW_SIZE.height)).toEqual(
      MIN_WINDOW_SIZE,
    );
    expect(normalizeWindowSize(879, 600)).toBeNull();
    expect(normalizeWindowSize(2561, 1080)).toBeNull();
    expect(normalizeWindowSize(Number.NaN, 800)).toBeNull();
    expect(
      WINDOW_SIZE_PRESETS.some((preset) => preset.width === 1100 && preset.height === 720),
    ).toBe(true);
  });

  it("reads only valid saved JSON", () => {
    const storage = {
      getItem: (key: string) =>
        key === WINDOW_SIZE_STORAGE_KEY ? JSON.stringify({ width: 1440, height: 900 }) : null,
    };
    expect(readSavedWindowSize(storage)).toEqual({ width: 1440, height: 900 });
    expect(readSavedWindowSize({ getItem: () => "{bad json" })).toBeNull();
    expect(
      readSavedWindowSize({ getItem: () => JSON.stringify({ width: "x", height: 900 }) }),
    ).toBeNull();
    expect(readSavedWindowSize(null)).toBeNull();
  });
});
