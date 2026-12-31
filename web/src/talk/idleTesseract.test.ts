import { describe, expect, it } from "vitest";
import { boxed, SCENES } from "./idleScenes";

const scene = SCENES.find((s) => s.name === "tesseract")!;
const film = scene.start(() => 0.5);
const pictures = Array.from({ length: 256 }, () => boxed(film(), scene.cols, scene.rows));

describe("the tesseract", () => {
  it("is drawn on 120 by 44 and never reaches the edge", () => {
    expect([scene.cols, scene.rows, scene.ms]).toEqual([120, 44, 62]);
    pictures.forEach((p, i) => {
      expect(p).toHaveLength(44);
      expect(new Set(p.map((l) => l.length))).toEqual(new Set([120]));
      expect((p[0]! + p[43]!).trim(), `top or bottom of picture ${i}`).toBe("");
      expect(p.every((l) => l[0] === " " && l[119] === " "), `sides of picture ${i}`).toBe(true);
    });
  });

  it("stands as a cube in a cube, then turns inside out, and loops", () => {
    for (let i = 1; i < 14; i += 1) expect(pictures[i]).toEqual(pictures[0]);
    expect(pictures[40]).not.toEqual(pictures[0]);
    expect(pictures[128]).toEqual(pictures[0]);
    for (const c of ["-", "|", "/", "\\", ".", "o"]) expect(pictures.flat().join("")).toContain(c);
  });
});
