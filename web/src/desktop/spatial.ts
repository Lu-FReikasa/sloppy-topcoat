// Ctrl+arrow keys move the focus to the neighbouring window in that direction (nest v2). Pure: the
// caller measures the windows on screen and passes their boxes.

export type Direction = "left" | "right" | "up" | "down";

export interface Box {
  readonly key: string;
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

const ARROWS: Readonly<Record<string, Direction>> = {
  ArrowLeft: "left",
  ArrowRight: "right",
  ArrowUp: "up",
  ArrowDown: "down",
};

const HALF = 0.5;

/** The arrow key of a keyboard event as a direction, or null. */
export function arrowDirection(key: string): Direction | null {
  return ARROWS[key] ?? null;
}

/** How far apart two ranges lie (0 when they overlap). */
function apart(a0: number, a1: number, b0: number, b1: number): number {
  return Math.max(0, Math.max(a0, b0) - Math.min(a1, b1));
}

interface Axis {
  readonly start: (b: Box) => number;
  readonly size: (b: Box) => number;
}

const X: Axis = { start: (b) => b.x, size: (b) => b.w };
const Y: Axis = { start: (b) => b.y, size: (b) => b.h };

const centre = (axis: Axis, b: Box): number => axis.start(b) + axis.size(b) * HALF;
const gap = (axis: Axis, a: Box, b: Box): number =>
  apart(axis.start(a), axis.start(a) + axis.size(a), axis.start(b), axis.start(b) + axis.size(b));

/**
 * The window that lies nearest to `from` in direction `dir`, or null at the edge. A window counts as
 * lying in that direction when its centre is beyond `from`'s centre on that axis. A window that
 * overlaps `from` across the axis (same row or column) comes before any diagonal one; then the
 * smaller gap across, the smaller gap along the axis, and last the nearer centre across the axis.
 */
export function neighbour(boxes: readonly Box[], from: string, dir: Direction): string | null {
  const f = boxes.find((b) => b.key === from);
  if (!f) return boxes[0]?.key ?? null;
  const horizontal = dir === "left" || dir === "right";
  const [along, across] = horizontal ? [X, Y] : [Y, X];
  const sign = dir === "right" || dir === "down" ? 1 : -1;
  const ranked = boxes
    .filter((b) => b.key !== from && (centre(along, b) - centre(along, f)) * sign > 0)
    .map((b) => ({
      key: b.key,
      rank: [gap(across, f, b), gap(along, f, b), Math.abs(centre(across, b) - centre(across, f))] as const,
    }))
    .sort((p, q) => p.rank[0] - q.rank[0] || p.rank[1] - q.rank[1] || p.rank[2] - q.rank[2]);
  return ranked[0]?.key ?? null;
}
