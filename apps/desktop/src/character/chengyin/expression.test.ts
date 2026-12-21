import { existsSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import {
  EXPRESSION_TUNING,
  LIP_CYCLE,
  LIP_CYCLE_MS,
  MOUTH_PRELOAD_URLS,
  MOUTH_VARIANT_PATHS,
  expressionCssVariables,
  mouthFor,
  mouthImage,
} from "./expression";
import { rigForLayer } from "./rig";

describe("chengyin expression and mouth shapes", () => {
  it("maps calm / warm / curious to distinct eye and brow variables", () => {
    const calm = expressionCssVariables("calm");
    const warm = expressionCssVariables("warm");
    const curious = expressionCssVariables("curious");
    expect(calm["--idle-eye-open"]).toBe("1.000");
    expect(calm["--idle-brow-l-y"]).toBe("0.00px");
    expect(Number(warm["--idle-eye-open"])).toBeLessThan(1);
    expect(parseFloat(warm["--idle-brow-l-y"])).toBeLessThan(0);
    expect(Number(curious["--idle-eye-open"])).toBeGreaterThan(1);
    expect(parseFloat(curious["--idle-brow-l-y"])).toBeLessThan(
      parseFloat(warm["--idle-brow-l-y"]),
    );
    expect(curious["--idle-brow-l-tilt"]).toBe("-4.00deg");
    expect(Object.keys(calm)).toEqual(Object.keys(curious));
    expect(EXPRESSION_TUNING.warm.restMouth).toBe("rest");
    expect(EXPRESSION_TUNING.curious.restMouth).toBe("curious");
  });

  it("uses the original mouth at rest and cycles open shapes while speaking", () => {
    expect(mouthFor("calm", false, 1000)).toBe("rest");
    expect(mouthFor("warm", false, 1000)).toBe("rest");
    expect(mouthFor("curious", false, 1000)).toBe("curious");

    for (let index = 0; index < LIP_CYCLE.length; index += 1) {
      expect(mouthFor("calm", true, index * LIP_CYCLE_MS + 1)).toBe(LIP_CYCLE[index]);
    }
    expect(mouthFor("calm", true, LIP_CYCLE.length * LIP_CYCLE_MS + 1)).toBe(LIP_CYCLE[0]);
    expect(mouthFor("calm", true, -100)).toBe(LIP_CYCLE[0]);
    expect(LIP_CYCLE).toContain("rest");
    expect(LIP_CYCLE).toEqual(expect.arrayContaining(["talk_small", "talk_mid", "talk_large"]));
  });

  it("loads the generated mouth sprites referenced by expression.ts", () => {
    const root = join(process.cwd(), "public", "character", "chengyin");
    expect(mouthImage("rest", "rest-src")).toBe("rest-src");
    expect(mouthImage("talk_mid", "rest-src")).toBe(MOUTH_VARIANT_PATHS.talk_mid);
    expect(MOUTH_PRELOAD_URLS).toEqual(Object.values(MOUTH_VARIANT_PATHS));
    for (const url of MOUTH_PRELOAD_URLS) {
      expect(url.startsWith("/character/chengyin/expressions/")).toBe(true);
      expect(existsSync(join(root, "expressions", url.split("/").at(-1) || ""))).toBe(true);
    }
  });

  it("leaves the original smile path for rest and wires new face variables into the rig", () => {
    expect(mouthImage("rest", "/character/chengyin/layers/12_mouth.png")).toBe(
      "/character/chengyin/layers/12_mouth.png",
    );
    expect(rigForLayer("eyelash_l").transform).toContain("--idle-eye-open");
    expect(rigForLayer("eyelash_r").transform).toContain("--idle-eye-open");
    expect(rigForLayer("eyebrow_l").transformOrigin).toBe("50.23% 11.52%");
    expect(rigForLayer("eyebrow_r").transformOrigin).toBe("45.12% 11.69%");
    expect(rigForLayer("eyebrow_l").transform).toContain("--idle-brow-l-y");
    expect(rigForLayer("eyebrow_l").transform).toContain("--idle-brow-l-tilt");
    expect(rigForLayer("eyebrow_r").transform).toContain("--idle-brow-r-tilt");
    expect(rigForLayer("face").transform).not.toContain("--idle-brow");
  });
});
