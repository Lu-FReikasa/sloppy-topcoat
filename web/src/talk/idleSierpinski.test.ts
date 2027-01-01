import { describe, expect, it } from "vitest";
import { boxed, SCENES } from "./idleScenes";

const scene = SCENES.find((s) => s.name === "sierpinski")!;
const film = scene.start(() => 0.5);
const pictures = Array.from({ length: 96 }, () => boxed(film(), scene.cols, scene.rows));

describe("the Sierpinski triangle", () => {
  it("is drawn on 120 by 44 and never reaches the edge", () => {
    expect([scene.cols, scene.rows, scene.ms]).toEqual([120, 44, 83]);
    pictures.forEach((p, i) => {
      expect(p).toHaveLength(44);
      expect(new Set(p.map((l) => l.length))).toEqual(new Set([120]));
      expect((p[0]! + p[43]!).trim(), `top or bottom of picture ${i}`).toBe("");
      expect(p.every((l) => l[0] === " " && l[119] === " "), `sides of picture ${i}`).toBe(true);
    });
  });

  it("has the hole in the middle, zooms in, and loops", () => {
    expect(pictures[0]![27]!.slice(52, 68).trim()).toBe("");
    expect(pictures[24]).not.toEqual(pictures[0]);
    expect(pictures[48]).toEqual(pictures[0]);
  });
});
