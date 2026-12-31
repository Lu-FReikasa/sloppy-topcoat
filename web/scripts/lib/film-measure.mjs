// Numbers about a film of text pictures (D158): what a test of size and edge cannot say alone, and
// what a model that reads no pictures can still use. Pure; the pictures are the strings a scene drew.

const lines = (picture) => picture.split("\n");

/** The part of one picture that is not blank: its width and height, and whether it touches the box. */
function figure(picture) {
  const rows = lines(picture);
  let top = -1, bottom = -1, left = Infinity, right = -1;
  rows.forEach((row, y) => {
    const first = row.search(/\S/);
    if (first < 0) return;
    if (top < 0) top = y;
    bottom = y;
    left = Math.min(left, first);
    right = Math.max(right, row.trimEnd().length - 1);
  });
  if (top < 0) return { width: 0, height: 0, edge: false };
  const cols = Math.max(...rows.map((r) => r.length));
  return { width: right - left + 1, height: bottom - top + 1, edge: top === 0 || bottom === rows.length - 1 || left === 0 || right === cols - 1 };
}

/** The share of characters that differ, of those drawn in either picture. */
function change(a, b) {
  let drawn = 0, different = 0;
  const x = lines(a), y = lines(b);
  for (let r = 0; r < Math.max(x.length, y.length); r++) {
    const p = x[r] ?? "", q = y[r] ?? "";
    for (let c = 0; c < Math.max(p.length, q.length); c++) {
      const u = p[c] ?? " ", v = q[c] ?? " ";
      if (u === " " && v === " ") continue;
      drawn++;
      if (u !== v) different++;
    }
  }
  return drawn ? different / drawn : 0;
}

export function measure(pictures, ms) {
  const figures = pictures.map(figure);
  const changes = pictures.slice(1).map((p, i) => change(pictures[i], p));
  const again = pictures.findIndex((p, i) => i > 0 && p === pictures[0] && pictures[i - 1] !== p);
  const percent = (n) => Math.round(n * 100);
  return {
    pictures: pictures.length,
    different: new Set(pictures).size,
    ms,
    width: [Math.min(...figures.map((f) => f.width)), Math.max(...figures.map((f) => f.width))],
    height: [Math.min(...figures.map((f) => f.height)), Math.max(...figures.map((f) => f.height))],
    at_edge: figures.filter((f) => f.edge).length,
    empty: figures.filter((f) => !f.width).length,
    changed_percent: percent(changes.reduce((s, c) => s + c, 0) / Math.max(1, changes.length)),
    biggest_jump_percent: percent(Math.max(0, ...changes)),
    // how long until the first picture comes back, when it did within the recording
    repeats_after_ms: again > 0 ? again * ms : null,
  };
}
