import { describe, expect, it } from "vitest";
import { MOODS } from "../persona/figures";
import { ASCII_FIGURE_SHEETS } from "./asciiTheme";
import { CLIPPER_COLS, CLIPPER_ROWS, SCENES, SMOKES, drawClipper } from "./asciiClipper";
import { cssProblems, resolveTheme, safeCss } from "./theme";

describe("Clipper in characters", () => {
  it("keeps every picture within his box, so nothing beside him moves", () => {
    for (const scene of SCENES)
      for (const pose of [scene.still, ...scene.beats.map(([, p]) => p)]) {
        const rows = drawClipper(pose);
        expect(rows, scene.name).toHaveLength(CLIPPER_ROWS);
        expect(Math.max(...rows.map((r) => r.length)), scene.name).toBeLessThanOrEqual(CLIPPER_COLS);
        // the wire stands where it always stands, whatever his face does
        expect(rows.slice(5, 20).every((r) => r.slice(12, 14) === "##" && r.slice(30, 32) === "##"), scene.name).toBe(true);
        // and the mouth can be read: the lines below his eyes are never empty
        expect(rows.slice(10, 13).map((r) => r.slice(17, 27)).join("").replace(/ /g, "").length, scene.name).toBeGreaterThan(5);
        expect(rows.join("")).toMatch(/^[ -~]*$/);
      }
  });

  it("keeps the cigarette burning at the same place, and lost only when it fell", () => {
    for (const rows of SMOKES) {
      expect(rows).toHaveLength(CLIPPER_ROWS);
      expect(rows.join("")).toMatch(/^[ -~]*$/);
    }
    for (const scene of SCENES) {
      // the ember glows while he draws, so the two films must have the same length
      if (scene.name === "idle") {
        const length = (beats: readonly (readonly [number, unknown])[]) => beats.reduce((sum, [ms]) => sum + ms, 0);
        expect(length(scene.behind!.beats)).toBe(length(scene.beats));
      }
    }
  });

  it("has a scene for every mood and for each part of a talk", () => {
    const on = SCENES.map((s) => s.on);
    for (const mood of MOODS.filter((m) => m !== "idle")) expect(on).toContain(`.clip-${mood}`);
    for (const act of ["listening", "hearing", "speaking"]) expect(on).toContain(`.clip-voice-${act}`);
  });

  it("comes with the built-in theme only, not with a copy of it", () => {
    const ascii = resolveTheme("ascii");
    for (const sheet of ASCII_FIGURE_SHEETS) expect(cssProblems(sheet)).toEqual([]);
    expect(safeCss(ascii)).toContain("@keyframes dino-speak");
    expect(safeCss(ascii)).toContain("@keyframes ascii-speak");
    expect(safeCss({ ...ascii, key: "mine" })).not.toContain("@keyframes ascii-speak");
  });

  it("puts the smoke over the ember, swaying at most one column to its left", () => {
    const DENSITY = " .:;oO0";
    let found = false;
    for (const picture of SMOKES) {
      for (let row = 0; row < picture.length; row++) {
        const line = picture[row]!;
        if (!/^ *[@O]M{9}%/.test(line)) continue;
        const first = line.search(/\S/);
        expect(first, `ember not at column 2 in:\nseen| ${line}`).toBe(2);
        if (row === 0) continue;
        const above = picture[row - 1]!;
        if (!above.trim()) continue;
        found = true;
        let best = -1;
        let bestCol = -1;
        for (let col = 0; col < above.length; col++) {
          const rank = DENSITY.indexOf(above[col]!);
          if (rank > best) {
            best = rank;
            bestCol = col;
          }
        }
        expect(bestCol, `densest smoke cell not over the ember (col ${bestCol}) in:\nseen| ${above}\nseen| ${line}`).toBeGreaterThanOrEqual(1);
        expect(bestCol, `densest smoke cell not over the ember (col ${bestCol}) in:\nseen| ${above}\nseen| ${line}`).toBeLessThanOrEqual(3);
      }
    }
    expect(found, "no cigarette line with smoke above it was found in any picture").toBe(true);
  });
});
