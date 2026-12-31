import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IdleArt } from "./IdleArt";
import { boxed, COLS, pickScene, ROWS, SCENES } from "./idleScenes";

/** The same row of numbers every time. */
function dice(seed = 7) {
  let s = seed;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

/** The scenes that fill the whole picture. Every other one is a figure that stands in it. */
const FIELDS = new Set(["drift", "life", "fire", "stars", "aquarium"]);

/** Whether a picture has ink on its outermost rows or columns. */
function atEdge(p: readonly string[], cols = COLS, rows = ROWS) {
  return p[0]!.trim() !== "" || p[rows - 1]!.trim() !== "" || p.some((l) => l[0] !== " " || l[cols - 1] !== " ");
}

/** What a red run says about a scene: the numbers and one picture, as the pipeline's repair reads
 * them (lines starting "seen| " reach it). */
function seen(pictures: readonly (readonly string[])[], cols = COLS, rows = ROWS) {
  const inkedCols = (p: readonly string[]) => p.flatMap((l) => [l.search(/\S/), l.trimEnd().length - 1]).filter((c) => c >= 0);
  const colsUsed = pictures.flatMap(inkedCols);
  const rowsUsed = pictures.flatMap((p) => p.flatMap((l, i) => (l.trim() ? [i] : [])));
  const out = pictures.filter((p) => atEdge(p, cols, rows));
  const lines = [
    `box ${cols}x${rows}; ink in columns ${Math.min(...colsUsed)}-${Math.max(...colsUsed)}, rows ${Math.min(...rowsUsed)}-${Math.max(...rowsUsed)}`,
    `${out.length} of ${pictures.length} pictures have ink on the edge; one of them:`,
    ...(out[0] ?? pictures[0]!).map((l) => `[${l}]`),
  ];
  return lines.map((l) => `\nseen| ${l}`).join("");
}

/** The share of the inked places of two pictures that only one of them inks. */
function changed(a: readonly string[], b: readonly string[], cols = COLS) {
  let differ = 0;
  let inked = 0;
  a.forEach((line, row) => {
    for (let col = 0; col < cols; col += 1) {
      const was = line[col] !== " ";
      const is = b[row]![col] !== " ";
      if (was || is) inked += 1;
      if (was !== is) differ += 1;
    }
  });
  return differ / Math.max(inked, 1);
}

function motion(less: boolean) {
  window.matchMedia = ((q: string) => ({
    matches: less,
    media: q,
    addEventListener() {},
    removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
}

describe("the pictures of an empty chat", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it.each(SCENES.map((s) => [s.name, s] as const))("%s: every picture has the same size and fits its box", (_name, scene) => {
    const cols = scene.cols ?? COLS;
    const rows = scene.rows ?? ROWS;
    const film = scene.start(dice());
    const pictures = Array.from({ length: 260 }, () => film());
    for (const p of pictures) {
      expect(p.length).toBeLessThanOrEqual(rows);
      expect(Math.max(...p.map((l) => l.length))).toBeLessThanOrEqual(cols);
      const shown = boxed(p, cols, rows);
      expect(shown).toHaveLength(rows);
      expect(new Set(shown.map((l) => l.length))).toEqual(new Set([cols]));
      expect(shown.join("").trim()).not.toBe("");
    }
    expect(new Set(pictures.map((p) => p.join("\n"))).size).toBeGreaterThan(1);
  });

  // The pipeline writes new scenes and cannot look at them: these say what a look would
  // (2026-12-27: a 4-D cube ran off every picture and turned 57 degrees from one to the next).
  it.each(SCENES.filter((s) => !FIELDS.has(s.name)).map((s) => [s.name, s] as const))(
    "%s: the figure stands inside the picture and moves in small steps",
    (_name, scene) => {
      const cols = scene.cols ?? COLS;
      const rows = scene.rows ?? ROWS;
      const film = scene.start(dice());
      const pictures = Array.from({ length: 260 }, () => boxed(film(), cols, rows));
      const out = pictures.filter((p) => atEdge(p, cols, rows)).length / pictures.length;
      expect(out, `share of pictures with ink on the edge: draw the figure smaller, so that it has a margin${seen(pictures, cols, rows)}`).toBeLessThan(0.95);
      const steps = pictures.slice(1).map((p, i) => changed(pictures[i]!, p, cols));
      const mean = steps.reduce((a, b) => a + b, 0) / steps.length;
      expect(mean, `share of the drawing that changes from one picture to the next: turn or move less per picture${seen(pictures, cols, rows)}`).toBeLessThan(0.6);
    },
  );

  it("each chat gets another one than the chat before", () => {
    const chance = dice(3);
    let last: string | null = null;
    const seen = new Set<string>();
    for (let i = 0; i < 200; i += 1) {
      const { name } = pickScene(last, chance);
      expect(name).not.toBe(last);
      seen.add(name);
      last = name;
    }
    expect(seen.size).toBe(SCENES.length);
  });

  it("moves while nothing is going on and is hidden from screen readers", () => {
    motion(false);
    render(<IdleArt scene={SCENES[1]} />);
    const art = screen.getByTestId("idle-art");
    expect(art.getAttribute("aria-hidden")).toBe("true");
    const before = art.textContent;
    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(art.textContent).not.toBe(before);
    expect(art.textContent!.split("\n")).toHaveLength(ROWS);
  });

  it("stands still when the person asked for less motion", () => {
    motion(true);
    render(<IdleArt scene={SCENES[1]} />);
    const before = screen.getByTestId("idle-art").textContent;
    expect(before).not.toBe("");
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(screen.getByTestId("idle-art").textContent).toBe(before);
  });
});
