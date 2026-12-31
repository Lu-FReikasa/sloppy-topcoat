import { describe, expect, it } from "vitest";
import { boxed, SCENES } from "./idleScenes";

const scene = SCENES.find((s) => s.name === "tesseract")!;
const film = scene.start(() => 0.5);
const pictures = Array.from({ length: 200 }, () => boxed(film(), scene.cols, scene.rows));

function span(p: readonly string[]) {
  const ys = p.flatMap((l, y) => (l.trim() ? [y] : []));
  const xs = p.flatMap((l) => [...l].flatMap((c, x) => (c === " " ? [] : [x])));
  return { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys), ink: xs.length };
}

describe("the tesseract", () => {
  it("is drawn on 66 by 24", () => {
    expect([scene.cols, scene.rows]).toEqual([66, 24]);
    for (const p of pictures) {
      expect(p).toHaveLength(24);
      expect(new Set(p.map((l) => l.length))).toEqual(new Set([66]));
    }
  });

  it("is large in every picture and never reaches the edge", () => {
    pictures.forEach((p, i) => {
      const s = span(p);
      expect(s.right - s.left + 1, `width of picture ${i}`).toBeGreaterThanOrEqual(44);
      expect(s.bottom - s.top + 1, `height of picture ${i}`).toBeGreaterThanOrEqual(18);
      expect(s.left, `left edge of picture ${i}`).toBeGreaterThan(0);
      expect(s.right, `right edge of picture ${i}`).toBeLessThan(65);
      expect(s.top, `top edge of picture ${i}`).toBeGreaterThan(0);
      expect(s.bottom, `bottom edge of picture ${i}`).toBeLessThan(23);
    });
  });

  it("stays thin and moves in small steps", () => {
    const cells = 66 * 24;
    pictures.forEach((p, i) => {
      expect(span(p).ink / cells, `ink of picture ${i}`).toBeLessThanOrEqual(0.25);
      if (i === 0) return;
      const now = p.join("");
      const before = pictures[i - 1]!.join("");
      const changed = [...now].filter((c, k) => c !== before[k]).length;
      expect(changed / cells, `change before picture ${i}`).toBeLessThanOrEqual(0.2);
    });
    expect(new Set(pictures.map((p) => p.join(""))).size).toBeGreaterThan(20);
  });

  it("draws strokes by direction and dots for the far edges", () => {
    const all = pictures.flat().join("");
    for (const c of ["-", "|", "/", "\\", "."]) expect(all).toContain(c);
  });
});
