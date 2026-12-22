import { afterEach, describe, expect, it, vi } from "vitest";
import { contrast } from "../desktop/tune";
import { lookCss, paletteOf, readLook } from "./trustedLook";

type Rgb = [number, number, number];
const GOOD: Record<string, Rgb> = {
  "--text": [220, 235, 225], "--muted": [150, 170, 160], "--accent": [116, 232, 176], "--accent-text": [6, 37, 26],
  "--border": [44, 90, 73], "--track": [20, 32, 26], "--ok": [123, 224, 138], "--warn": [255, 203, 107], "--bad": [255, 107, 107],
};
const GROUND: Rgb = [11, 18, 15];
const from = (over: Record<string, Rgb | null> = {}) => paletteOf((n) => ({ ...GOOD, ...over })[n] ?? null, GROUND);
const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

describe("the look the shell takes from a theme (D113)", () => {
  it("writes the theme's colours out as plain hex, and nothing else of it", () => {
    const palette = from()!;
    expect(palette).toMatchObject({ bg: "#0b120f", accent: "#74e8b0", scheme: "dark" });
    const css = lookCss({ palette, mono: true, corner: 0 });
    expect(css).not.toMatch(/var\(|url\(|@|--|!important/);
    for (const [, value] of css.matchAll(/(?:color|background):\s*([^;]+);/g)) expect(value).toMatch(/^(#[0-9a-f]{6}|dark|light)$/);
    const families = [...css.matchAll(/font-family:\s*([^;]+);/g)].flatMap((m) => m[1]!.split(",").map((f) => f.trim()));
    expect(new Set(families)).toEqual(new Set(["monospace"]));
  });

  it.each<[string, Record<string, Rgb | null>]>([
    ["text on its own colour", { "--text": [12, 19, 16] }],
    ["a main button that looks like the other one", { "--accent": [14, 22, 18] }],
    ["a main button without readable words", { "--accent-text": [118, 230, 175] }],
    ["no accent at all (see-through, not a colour)", { "--accent": null }],
  ])("keeps the shell's own palette for a hostile theme: %s", (_, over) => {
    expect(from(over)).toBeNull();
  });

  it("mends the small colours one by one, so every pair on the card stays readable", () => {
    const p = from({ "--muted": GROUND, "--border": GROUND, "--bad": GROUND, "--ok": null, "--track": [230, 240, 235] })!;
    for (const c of [p.text, p.muted, p.accent, p.bad, p.ok, p.warn]) expect(contrast(rgb(c), GROUND)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(rgb(p.border), GROUND)).toBeGreaterThanOrEqual(3);
    for (const c of [p.text, p.muted]) expect(contrast(rgb(c), rgb(p.code))).toBeGreaterThanOrEqual(4.5);
  });

  it("goes by the ground: a light theme gets the light signals", () => {
    const paper = paletteOf((n) => ({ "--text": [27, 34, 48], "--accent": [166, 30, 30], "--accent-text": [251, 251, 247] })[n] as Rgb, [246, 246, 242]);
    expect(paper).toMatchObject({ scheme: "light", bg: "#f6f6f2" });
  });
});

describe("reading it where the card stands", () => {
  afterEach(() => vi.restoreAllMocks());

  /** jsdom fills in no `var()`: the browser's part, played for one theme. */
  function themed(vars: Record<string, string>, style: { fontFamily: string; radius: string }): HTMLElement {
    document.body.innerHTML = `<div class="dt-root"><div id="view"><div id="host"></div></div></div>`;
    vi.spyOn(window, "getComputedStyle").mockImplementation(
      (el) =>
        ({
          color: vars[/var\((--[\w-]+)/.exec((el as HTMLElement).getAttribute("style") ?? "")?.[1] ?? ""] ?? "rgba(0, 0, 0, 0)",
          fontFamily: style.fontFamily,
          getPropertyValue: () => style.radius,
        }) as unknown as CSSStyleDeclaration,
    );
    return document.getElementById("host")!;
  }
  const VARS = Object.fromEntries([...Object.entries(GOOD), ["--surface", GROUND] as const].map(([k, v]) => [k, `rgb(${v.join(", ")})`]));

  it("takes a typewriter face only as the generic one, and the nearest of three corners", () => {
    const look = readLook(themed(VARS, { fontFamily: '"Evil Font", ui-monospace, monospace', radius: " 3px" }));
    expect(look).toMatchObject({ mono: true, corner: 4, palette: { bg: "#0b120f" } });
    expect(readLook(themed(VARS, { fontFamily: '"monospace evil", serif', radius: "0" }))).toMatchObject({ mono: false, corner: 0 });
    expect(readLook(themed(VARS, { fontFamily: "x", radius: "calc(1px * 9999)" }))).toMatchObject({ corner: 8 });
    expect(document.querySelectorAll("#view > span")).toHaveLength(0); // the probe is gone
  });

  it("takes nothing outside a themed desktop, or from a see-through ground", () => {
    expect(readLook(document.body.appendChild(document.createElement("div")))).toBeNull();
    expect(readLook(themed({ ...VARS, "--surface": "rgba(0, 0, 0, 0)" }, { fontFamily: "x", radius: "0" }))).toBeNull();
  });
});
