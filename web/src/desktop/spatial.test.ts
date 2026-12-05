import { describe, expect, it } from "vitest";
import cases from "../../../proto/ui/spatial-cases.json";
import { arrowDirection, neighbour, type Box } from "./spatial";

// boxes on a grid of cells: one cell is CELL px, a gap between windows is GAP px
const CELL = 100;
const GAP = 10;
const at = (key: string, col: number, row: number, cols = 1, rows = 1): Box => ({
  key,
  x: col * (CELL + GAP),
  y: row * (CELL + GAP),
  w: cols * CELL + (cols - 1) * GAP,
  h: rows * CELL + (rows - 1) * GAP,
});

//   [a][b][c]
//   [   d   ]
const [FIRST, SECOND, THIRD] = [0, 1, 2];
const ROW_WIDTH = 3;
const boxes: readonly Box[] = [
  at("a", FIRST, FIRST),
  at("b", SECOND, FIRST),
  at("c", THIRD, FIRST),
  at("d", FIRST, SECOND, ROW_WIDTH),
];

describe("neighbour", () => {
  it("finds the window next to the focused one in each direction", () => {
    expect(neighbour(boxes, "a", "right")).toBe("b");
    expect(neighbour(boxes, "b", "right")).toBe("c");
    expect(neighbour(boxes, "c", "left")).toBe("b");
    expect(neighbour(boxes, "b", "down")).toBe("d");
    expect(neighbour(boxes, "d", "up")).toBe("b"); // the one straight above its centre
  });

  it("does nothing at the edge", () => {
    expect(neighbour(boxes, "a", "left")).toBeNull();
    expect(neighbour(boxes, "c", "right")).toBeNull();
    expect(neighbour(boxes, "a", "up")).toBeNull();
    expect(neighbour(boxes, "d", "down")).toBeNull();
  });

  it("prefers a window in the same row over a nearer diagonal one", () => {
    // "diag" starts right next to "f" but one row lower; "row" is two cells away in the same row
    const rows: readonly Box[] = [
      at("f", FIRST, FIRST),
      { ...at("diag", SECOND, SECOND), x: CELL + 1 },
      at("row", THIRD, FIRST),
    ];
    expect(neighbour(rows, "f", "right")).toBe("row");
  });

  it("starts from the first window when nothing has the focus", () => {
    expect(neighbour(boxes, "gone", "right")).toBe("a");
  });

  it("reads only the four arrow keys", () => {
    expect(arrowDirection("ArrowLeft")).toBe("left");
    expect(arrowDirection("ArrowDown")).toBe("down");
    expect(arrowDirection("Enter")).toBeNull();
  });
});

// The cases the desktop client's window manager runs too (desktop/src-tauri/src/wm.rs, #320).

describe("the shared spatial cases", () => {
  type Dir = "left" | "right" | "up" | "down";
  type Case = { from: string; dir: string; to: string | null };
  it.each([
    ...cases.cases.map((c: Case) => [cases.boxes, c] as const),
    ...cases.rows.cases.map((c: Case) => [cases.rows.boxes, c] as const),
  ])("%#", (list, c) => {
    expect(neighbour(list as Box[], c.from, c.dir as Dir)).toBe(c.to);
  });
});
