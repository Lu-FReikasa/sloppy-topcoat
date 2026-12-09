import { describe, expect, it } from "vitest";
import { cleanTuned, contrast, parseRgb, themeTuning, toHex, tunables, tunedCss } from "./tune";

const terminal = { key: "terminal", base: "terminal" as const };
const desk = { key: "schreibtisch", base: "schreibtisch" as const };

describe("tuned colours (#840)", () => {
  it("offers each base its own controls", () => {
    expect(tunables(terminal).map((t) => t.name)).toEqual([
      "hue", "--bg", "--surface", "--text", "--muted", "--border", "--accent", "--accent-text",
    ]);
    // the desk's inks are tuned on the paper; its mat follows the hue
    expect(tunables(desk).filter((t) => t.scope === "paper").map((t) => t.name)).toEqual([
      "--text", "--muted", "--border", "--accent", "--accent-text",
    ]);
    expect(tunables({ base: undefined })).toBe(tunables(terminal)); // a theme without a base is a terminal
  });

  it("keeps only a hue and #rrggbb colours the theme offers", () => {
    expect(
      cleanTuned(desk, { hue: 20.4, "--text": "#AABBCC", "--bg": "#000000", "--accent": "url(x)", "--evil": "#111111" }),
    ).toEqual({ hue: 20, "--text": "#aabbcc" }); // --bg is no control of the desk
    expect(cleanTuned(terminal, { hue: 400, "--text": "#000000;}body{" })).toEqual({});
    expect(cleanTuned(terminal, null)).toEqual({});
    expect(cleanTuned(terminal, { "--text": "#000000\n" })).toEqual({});
  });

  it("writes a style sheet that beats the base's own rules, and nothing else", () => {
    expect(tunedCss(terminal, { "--text": "#eeeeee", hue: 10 })).toBe(
      ".dt-root.dt-theme-terminal:is(.dt-root, #dt-tune) { --text: #eeeeee; }",
    );
    expect(tunedCss(desk, { "--accent": "#123456" })).toBe(
      ".dt-root.dt-theme-schreibtisch:is(.dt-root, #dt-tune) .dt-program.dt-program { --accent: #123456; }",
    );
    // on the desk's paper the ink follows the text
    expect(tunedCss(desk, { "--text": "#101010" })).toBe(
      ".dt-root.dt-theme-schreibtisch:is(.dt-root, #dt-tune) .dt-program.dt-program { --text: #101010; --ink: #101010; }",
    );
    expect(tunedCss(terminal, { "--text": "red" })).toBe("");
    expect(tunedCss({ key: "x{}", base: "terminal" }, { "--text": "#eeeeee" })).toBe("");
  });

  it("measures contrast as WCAG does", () => {
    expect(contrast([0, 0, 0], [255, 255, 255])).toBeCloseTo(21, 5);
    expect(contrast([118, 118, 118], [255, 255, 255])).toBeCloseTo(4.54, 2);
    expect(parseRgb("rgb(27, 34, 48)")).toEqual([27, 34, 48]);
    expect(parseRgb("rgba(255, 255, 255, 0.55)")).toBeNull(); // see-through: no ground to measure
    expect(parseRgb("rgb(1 2 3 / 100%)")).toEqual([1, 2, 3]);
    expect(toHex([27, 34, 48])).toBe("#1b2230");
  });

  it("sends one theme's change with the others and a reset as null", () => {
    const sent: unknown[] = [];
    const prefs = { hue: 140, colours: { leitstand: { hue: 200 }, terminal: { "--text": "#eeeeee" } } };
    const tuning = themeTuning(terminal, prefs, (patch, opts) => sent.push([patch, opts]), 140);
    expect(tuning.hue).toBe(140); // nothing tuned: the general hue
    expect(themeTuning({ key: "leitstand", base: "leitstand" }, prefs, () => undefined, 140).hue).toBe(200);
    tuning.onTune({ ...tuning.tuned, "--bg": "#000000" });
    tuning.onTune(null);
    expect(sent).toEqual([
      [{ colours: { leitstand: { hue: 200 }, terminal: { "--text": "#eeeeee", "--bg": "#000000" } } }, { lazy: true }],
      [{ colours: { leitstand: { hue: 200 }, terminal: null } }, { lazy: true }],
    ]);
  });
});
