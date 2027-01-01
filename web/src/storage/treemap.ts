// A squarified treemap (Bruls, Huizing, van Wijk): rectangles whose areas follow the sizes, kept
// as close to squares as the order allows. No dependency; sizes arrive largest first.

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** The worst side ratio of a row of areas laid along a side of this length. */
function worst(row: number[], side: number): number {
  const sum = row.reduce((a, b) => a + b, 0);
  const max = Math.max(...row);
  const min = Math.min(...row);
  return Math.max((side * side * max) / (sum * sum), (sum * sum) / (side * side * min));
}

/** One box per size, in the order given, filling `into`. Sizes of 0 get an empty box. */
export function treemap(sizes: number[], into: Box): Box[] {
  const out: Box[] = sizes.map(() => ({ x: into.x, y: into.y, w: 0, h: 0 }));
  const total = sizes.reduce((a, b) => a + Math.max(b, 0), 0);
  if (total <= 0 || into.w <= 0 || into.h <= 0) return out;
  const areas = sizes.map((s) => (Math.max(s, 0) / total) * into.w * into.h);
  const order = areas.map((_, i) => i).filter((i) => areas[i]! > 0);
  order.sort((a, b) => areas[b]! - areas[a]!);
  let { x, y, w, h } = into;
  let at = 0;
  while (at < order.length) {
    const side = Math.min(w, h);
    const row = [areas[order[at]!]!];
    let end = at + 1;
    while (end < order.length && worst([...row, areas[order[end]!]!], side) <= worst(row, side))
      row.push(areas[order[end++]!]!);
    const sum = row.reduce((a, b) => a + b, 0);
    const thick = sum / side;
    let along = 0;
    row.forEach((area, k) => {
      const len = area / thick;
      out[order[at + k]!] =
        w >= h ? { x, y: y + along, w: thick, h: len } : { x: x + along, y, w: len, h: thick };
      along += len;
    });
    if (w >= h) {
      x += thick;
      w -= thick;
    } else {
      y += thick;
      h -= thick;
    }
    at = end;
  }
  return out;
}
