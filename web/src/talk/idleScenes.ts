// The pictures of an empty chat. Each scene is a film drawn with characters, one picture at a time; a
// chat shows one of them, picked when it opens. Every picture is fitted into the same box, so the
// line below it never moves. The ideas are old friends of the terminal (a turning torus, a cube, the
// game of life, a fire, a flight through stars, an aquarium), all written anew here.
import { DINO_RUN, desert, drawDino } from "../desktop/asciiDino";
import { torusFrame } from "./torus";

export const COLS = 44;
export const ROWS = 16;

/** A number from 0 to 1 (Math.random; a test brings its own). */
export type Chance = () => number;
/** Gives the next picture of a film, in at most ROWS lines of at most COLS characters. */
type Film = () => readonly string[];

export interface IdleScene {
  name: string;
  /** How long a picture stands, in ms. */
  ms: number;
  start: (chance: Chance) => Film;
  /** Width of the drawing area (defaults to COLS). */
  cols?: number;
  /** Height of the drawing area (defaults to ROWS). */
  rows?: number;
}

const WIDE = Array.from({ length: COLS });
const HIGH = Array.from({ length: ROWS });

/** The picture in the middle of the box: always `rows` lines of `cols` characters. */
export function boxed(lines: readonly string[], cols = COLS, rows = ROWS): string[] {
  const shown = lines.slice(0, rows);
  const width = Math.min(cols, Math.max(0, ...shown.map((l) => l.length)));
  const left = Math.floor((cols - width) / 2);
  const above = Math.floor((rows - shown.length) / 2);
  return Array.from({ length: rows }, (_, y) => (" ".repeat(left) + (shown[y - above] ?? "")).slice(0, cols).padEnd(cols));
}

function sheet(cols = COLS, rows = ROWS) {
  const cells = Array.from({ length: rows }, () => Array.from({ length: cols }, () => " "));
  return {
    put(x: number, y: number, text: string) {
      const row = cells[Math.round(y)];
      if (!row) return;
      [...text].forEach((c, i) => {
        const at = Math.round(x) + i;
        if (c !== " " && at >= 0 && at < cols) row[at] = c;
      });
    },
    lines: () => cells.map((r) => r.join("")),
  };
}

// ---------- the mark of the system in a drifting field ----------

function lit(x: number, y: number, seed: number): boolean {
  const h = (Math.imul(x + 1, 73856093) ^ Math.imul(y + 1, 19349663) ^ Math.imul(seed + 1, 83492791)) >>> 0;
  return h % 41 === 0;
}

function drift(): Film {
  let t = 0;
  return () => {
    const field = HIGH.map((_, y) =>
      WIDE.map((_c, x) => {
        const from = (((x - t) % COLS) + COLS) % COLS;
        if (!lit(from, y, 0)) return " ";
        return lit(from, y, 1) ? "+" : ".";
      }).join(""),
    );
    const text = `> tc${t % 2 === 0 ? "_" : " "}`;
    const at = Math.floor((COLS - text.length) / 2);
    const middle = ROWS / 2;
    t += 1;
    return field.map((row, y) => (y === middle ? row.slice(0, at) + text + row.slice(at + text.length) : row));
  };
}

// ---------- torus and cube ----------

const TURN = 26;

function torus(): Film {
  let t = 0;
  return () => torusFrame(((t++ % TURN) / TURN) * 2 * Math.PI);
}

const CORNERS = [-1, 1].flatMap((x) => [-1, 1].flatMap((y) => [-1, 1].map((z) => [x, y, z] as const)));
const EDGES = CORNERS.flatMap((a, i) =>
  CORNERS.slice(i + 1)
    .filter((b) => a.filter((v, k) => v !== b[k]).length === 1)
    .map((b) => [a, b] as const),
);

function cube(): Film {
  let t = 0;
  return () => {
    const [a, b] = [t * 0.07, t * 0.045];
    t += 1;
    const at = ([x, y, z]: readonly number[]) => {
      const x1 = x! * Math.cos(a) + z! * Math.sin(a);
      const z1 = z! * Math.cos(a) - x! * Math.sin(a);
      const y2 = y! * Math.cos(b) - z1 * Math.sin(b);
      const z2 = y! * Math.sin(b) + z1 * Math.cos(b);
      const near = 4 / (4 + z2);
      return { x: (COLS - 1) / 2 + x1 * near * 8.6, y: (ROWS - 1) / 2 + y2 * near * 4.3, z: z2 };
    };
    const { put, lines } = sheet();
    // the far edges first, so that the near ones lie over them
    const drawn = EDGES.map(([p, q]) => [at(p), at(q)] as const).sort((m, n) => n[0].z + n[1].z - m[0].z - m[1].z);
    for (const [p, q] of drawn) {
      const sign = p.z + q.z > 0.6 ? "." : p.z + q.z > -0.6 ? ":" : "#";
      for (let i = 0; i <= 40; i += 1) put(p.x + ((q.x - p.x) * i) / 40, p.y + ((q.y - p.y) * i) / 40, sign);
    }
    return lines();
  };
}

// ---------- the game of life ----------

const GENERATIONS = 180;

function life(chance: Chance): Film {
  const born = () => HIGH.map(() => WIDE.map(() => chance() < 0.28));
  let field = born();
  let before = "";
  let age = 0;
  return () => {
    const shown = field.map((row) => row.map((on) => (on ? "o" : " ")).join(""));
    const text = shown.join("\n");
    const alive = (x: number, y: number) => field[(y + ROWS) % ROWS]![(x + COLS) % COLS]!;
    const next = field.map((row, y) =>
      row.map((on, x) => {
        let n = 0;
        for (const dy of [-1, 0, 1]) for (const dx of [-1, 0, 1]) if ((dx || dy) && alive(x + dx, y + dy)) n += 1;
        return n === 3 || (on && n === 2);
      }),
    );
    age += 1;
    // nothing new comes any more, or it went on long enough: a new world
    const still = next.map((row) => row.map((on) => (on ? "o" : " ")).join("")).join("\n") === before;
    if (still || age > GENERATIONS) {
      field = born();
      age = 0;
    } else field = next;
    before = text;
    return shown;
  };
}

// ---------- a fire ----------

const FLAME = "  .:^*xs%#@";

function fire(chance: Chance): Film {
  const heat = HIGH.map(() => WIDE.map(() => 0));
  const burn = () => {
    // hot at the ground, more in the middle than at the edges
    heat[ROWS - 1] = WIDE.map((_, x) => {
      const middle = 1 - Math.abs(x - (COLS - 1) / 2) / (COLS / 2);
      return Math.min(1, 0.35 + middle * 0.9) * (0.75 + chance() * 0.25);
    });
    for (let y = 0; y < ROWS - 1; y += 1)
      heat[y] = WIDE.map((_, x) => {
        const from = Math.min(COLS - 1, Math.max(0, x + Math.floor(chance() * 3) - 1));
        return Math.max(0, heat[y + 1]![from]! - chance() * 0.16);
      });
  };
  for (let i = 0; i < ROWS * 2; i += 1) burn(); // it burns already when the chat opens
  return () => {
    burn();
    return heat.map((row) => row.map((h) => FLAME[Math.min(FLAME.length - 1, Math.floor(h * FLAME.length))]!).join(""));
  };
}

// ---------- a flight through stars ----------

function stars(chance: Chance): Film {
  const star = (z = 1) => ({ x: chance() * 2 - 1, y: chance() * 2 - 1, z });
  let all = Array.from({ length: 70 }, () => star(0.1 + chance() * 0.9));
  return () => {
    const { put, lines } = sheet();
    all = all.map((s) => {
      const near = { ...s, z: s.z - 0.022 };
      const x = COLS / 2 + (near.x / near.z) * COLS * 0.32;
      const y = ROWS / 2 + (near.y / near.z) * ROWS * 0.32;
      if (near.z <= 0.05 || x < 0 || x >= COLS || y < 0 || y >= ROWS) return star();
      put(x, y, near.z < 0.25 ? "@" : near.z < 0.5 ? "*" : near.z < 0.75 ? "+" : ".");
      return near;
    });
    return lines();
  };
}

// ---------- an aquarium ----------

const FISH = [
  { right: "><(((o>", left: "<o)))><" },
  { right: "><>", left: "<><" },
  { right: ">=[_]o>", left: "<o[_]=<" },
  { right: "}>o", left: "o<{" },
] as const;

function aquarium(chance: Chance): Film {
  const swimmer = (inside: boolean) => {
    const kind = FISH[Math.floor(chance() * FISH.length)]!;
    const right = chance() < 0.5;
    const body = right ? kind.right : kind.left;
    const speed = 0.18 + chance() * 0.4;
    return {
      body,
      row: 2 + Math.floor(chance() * (ROWS - 6)),
      x: inside ? chance() * (COLS - body.length) : right ? -body.length : COLS,
      speed: right ? speed : -speed,
    };
  };
  let fish = Array.from({ length: 5 }, () => swimmer(true));
  let bubbles: { x: number; y: number }[] = [];
  let t = 0;
  return () => {
    const { put, lines } = sheet();
    put(0, 0, WIDE.map((_, x) => ((x + Math.floor(t / 3)) % 6 < 3 ? "~" : "-")).join(""));
    for (const x of [4, 7, 33, 38])
      for (let h = 0; h < 3 + (x % 3); h += 1) put(x + ((h + Math.floor(t / 5)) % 2), ROWS - 2 - h, h % 2 ? "(" : ")");
    put(0, ROWS - 1, "_.._____..._______.__________.._____...____");
    fish = fish.map((f) => {
      put(f.x, f.row, f.body);
      const x = f.x + f.speed;
      return x < -f.body.length || x > COLS ? swimmer(false) : { ...f, x };
    });
    const from = fish[Math.floor(chance() * fish.length)]!;
    if (chance() < 0.12) bubbles.push({ x: from.x + 3, y: from.row - 1 });
    bubbles = bubbles.map((b) => ({ x: b.x + (chance() - 0.5), y: b.y - 0.35 })).filter((b) => b.y > 0.6);
    for (const b of bubbles) put(b.x, b.y, b.y < 5 ? "O" : "o");
    t += 1;
    return lines();
  };
}

// ---------- the two figures ----------

function dino(): Film {
  let t = 0;
  return () => {
    const { pose, behind } = DINO_RUN[t % DINO_RUN.length]!;
    t += 1;
    const front = drawDino(pose);
    return (behind ?? desert(t)).map((row, y) => {
      const own = front[y] ?? "";
      return [...row.padEnd(29)].map((c, x) => (own[x] && own[x] !== " " ? own[x] : c)).join("");
    });
  };
}

const LOOK = { left: ["(o  )", "(o  )"], right: ["(  o)", "(  o)"], shut: ["(---)", "(---)"], up: ["( ' )", "( ' )"] } as const;
/** What he does, one after the other, and for how many pictures. */
const MOODS: readonly (readonly [keyof typeof LOOK, number])[] = [
  ["left", 9], ["shut", 1], ["left", 6], ["right", 10], ["shut", 1], ["right", 4], ["up", 7], ["shut", 2],
];
const MOOD_AT = MOODS.flatMap(([look, count]) => Array.from({ length: count }, () => look));

function clipper(): Film {
  let t = 0;
  return () => {
    const [one, two] = LOOK[MOOD_AT[t % MOOD_AT.length]!];
    const smoke = Array.from({ length: 6 }, (_, up) => {
      const sway = Math.round(1.4 * Math.sin((up - t * 0.5) * 0.9));
      return " ".repeat(2 + sway) + "~s:."[Math.min(3, Math.floor(up / 1.6))]!;
    });
    const side = [smoke[5]!, smoke[4]!, smoke[3]!, smoke[2]!, smoke[1]!, smoke[0]!, t % 4 < 2 ? "==@" : "==*"];
    t += 1;
    const wire = [
      "   .-------------.  ",
      "  /  __     __    \\ ",
      ` |  ${one} ${two}  |`,
      " |                 |",
      " |                 |",
      " |                 |",
      " |     .-------====|",
      " |     |      |    |",
      " |     |      |    |",
      " |     |      |    |",
      " |     |      |    '",
      "  \\    |      |     ",
      "   '---|------'     ",
      "        '-----'     ",
    ];
    return wire.map((row, y) => `     ${row.padEnd(20)}${side[y] ?? ""}`);
  };
}

const TESS_COLS = 120;
const TESS_ROWS = 44;
/** 16 corners of the four-dimensional cube as [x, y, z, w]; an edge joins two that differ in one bit. */
const TESS_CORNERS = Array.from({ length: 16 }, (_, i) => [0, 1, 2, 3].map((k) => ((i >> k) & 1 ? 1 : -1)));
const TESS_EDGES = TESS_CORNERS.flatMap((_, i) => [1, 2, 4, 8].filter((bit) => !(i & bit)).map((bit) => [i, i | bit, bit] as const));
/** Pictures it stands as a cube in a cube, then pictures it takes to turn inside out. */
const TESS_HOLD = 14;
const TESS_TURN = 50;

type Point = { x: number; y: number };

/** One corner after turning by `a` through the fourth axis, seen from a little to the side and above. */
function tessProject([x, y, z, w]: readonly number[], a: number): Point {
  const x1 = x! * Math.cos(a) - w! * Math.sin(a);
  const w1 = x! * Math.sin(a) + w! * Math.cos(a);
  const four = 2.7 / (2.7 - w1);
  const [x2, y2, z2] = [x1 * four, y! * four, z! * four];
  const [x3, z3] = [x2 * Math.cos(0.36) + z2 * Math.sin(0.36), z2 * Math.cos(0.36) - x2 * Math.sin(0.36)];
  const [y4, z4] = [y2 * Math.cos(0.3) - z3 * Math.sin(0.3), y2 * Math.sin(0.3) + z3 * Math.cos(0.3)];
  const three = 10 / (10 + z4);
  return { x: x3 * three, y: y4 * three };
}

/** The corners of every picture of one loop, on one scale for all of them. */
function tessPoses(): Point[][] {
  const step = TESS_HOLD + TESS_TURN;
  const raw = Array.from({ length: 2 * step }, (_, t) => {
    const u = Math.max(0, (t % step) - TESS_HOLD) / TESS_TURN;
    const a = ((Math.floor(t / step) + u * u * (3 - 2 * u)) * Math.PI) / 2;
    return TESS_CORNERS.map((c) => tessProject(c, a));
  });
  const all = raw.flat();
  const wide = Math.max(...all.map((p) => Math.abs(p.x)));
  const high = Math.max(...all.map((p) => Math.abs(p.y)));
  const scale = Math.min((TESS_COLS / 2 - 2) / (2 * wide), (TESS_ROWS / 2 - 1.5) / high);
  // a character is about twice as high as wide
  return raw.map((pose) => pose.map((p) => ({ x: (TESS_COLS - 1) / 2 + p.x * scale * 2, y: (TESS_ROWS - 1) / 2 + p.y * scale })));
}

type Put = (x: number, y: number, text: string) => void;

/** A stroke that follows the line inside the cell, so that flat lines do not break into steps. */
function tessStroke(put: Put, p: Point, q: Point): void {
  const [dx, dy] = [q.x - p.x, q.y - p.y];
  const slope = Math.abs((dy * 2) / (dx || 1e-6));
  if (slope < 0.6) {
    const rise = dy / (dx || 1e-6);
    for (let x = Math.round(Math.min(p.x, q.x)); x <= Math.round(Math.max(p.x, q.x)); x += 1) {
      const y = p.y + rise * (x - p.x);
      const off = y - Math.round(y);
      put(x, y, off < -0.22 ? "'" : off > 0.22 ? "_" : "-");
    }
    return;
  }
  const sign = slope > 3 ? "|" : dx * dy > 0 ? "\\" : "/";
  const steps = Math.max(Math.ceil(Math.abs(dx)), Math.ceil(Math.abs(dy * 2)), 1);
  for (let i = 0; i <= steps; i += 1) put(p.x + (dx * i) / steps, p.y + (dy * i) / steps, sign);
}

/** The dotted edges that join the two cubes. */
function tessDots(put: Put, p: Point, q: Point): void {
  const [dx, dy] = [q.x - p.x, q.y - p.y];
  const steps = Math.max(Math.ceil(Math.abs(dx)), Math.ceil(Math.abs(dy * 2)), 1);
  for (let i = 0; i <= steps; i += 3) put(p.x + (dx * i) / steps, p.y + (dy * i) / steps, ".");
}

function tesseract(): Film {
  const poses = tessPoses();
  let t = 0;
  return () => {
    const pose = poses[t++ % poses.length]!;
    const { put, lines } = sheet(TESS_COLS, TESS_ROWS);
    for (const [i, j, bit] of TESS_EDGES) if (bit === 8) tessDots(put, pose[i]!, pose[j]!);
    for (const [i, j, bit] of TESS_EDGES) if (bit !== 8) tessStroke(put, pose[i]!, pose[j]!);
    for (const p of pose) put(p.x, p.y, "o");
    return lines();
  };
}

const SIER_COLS = 120;
const SIER_ROWS = 44;

/** The triangle on the screen: top row, height in rows and half the width of its base in characters. */
const SIER_TOP = 2;
const SIER_HIGH = 40;
const SIER_HALF = 42;

/** Pictures of one doubling; after it the picture is the first one again. */
const SIER_STEPS = 48;

/** Whether a point of the triangle belongs to the gasket; `u` and `v` run along the two sides from the top. */
function sierInside(u: number, v: number, levels: number): boolean {
  if (u < 0 || v < 0 || u + v > 1) return false;
  for (let k = 0; k < levels; k += 1) {
    u *= 2;
    v *= 2;
    if (u > 1) u -= 1;
    else if (v > 1) v -= 1;
    else if (u + v > 1) return false;
  }
  return true;
}

/** One picture, `step` of SIER_STEPS into the zoom towards the top corner. */
function sierPicture(step: number): string[] {
  const t = step / SIER_STEPS;
  const near = 2 ** -t;
  // one level more once it is large enough to see, so that the next doubling begins without a jump
  const levels = t < 0.5 ? 4 : 5;
  return Array.from({ length: SIER_ROWS }, (_, row) =>
    Array.from({ length: SIER_COLS }, (_, col) => {
      let hits = 0;
      for (const dy of [-0.33, 0, 0.33])
        for (const dx of [-0.25, 0.25]) {
          const down = (row + dy - SIER_TOP) / SIER_HIGH;
          const side = (col + dx - SIER_COLS / 2) / SIER_HALF;
          if (down <= 1 && sierInside(((down - side) / 2) * near, ((down + side) / 2) * near, levels)) hits += 1;
        }
      return " .::++#"[hits]!;
    }).join(""),
  );
}

function sierpinski(): Film {
  const pictures = Array.from({ length: SIER_STEPS }, (_, step) => sierPicture(step));
  let t = 0;
  return () => pictures[t++ % pictures.length]!;
}

export const SCENES: readonly IdleScene[] = [
  { name: "drift", ms: 700, start: drift },
  { name: "torus", ms: 160, start: torus },
  { name: "cube", ms: 110, start: cube },
  { name: "life", ms: 220, start: life },
  { name: "fire", ms: 110, start: fire },
  { name: "stars", ms: 90, start: stars },
  { name: "aquarium", ms: 150, start: aquarium },
  { name: "dino", ms: 90, start: dino },
  { name: "clipper", ms: 260, start: clipper },
  { name: "tesseract", ms: 62, start: tesseract, cols: TESS_COLS, rows: TESS_ROWS },
  { name: "sierpinski", ms: 83, start: sierpinski, cols: SIER_COLS, rows: SIER_ROWS },
];

/** One of the scenes, not the one that was shown last. */
export function pickScene(last: string | null, chance: Chance = Math.random): IdleScene {
  const others = SCENES.filter((s) => s.name !== last);
  return others[Math.floor(chance() * others.length)] ?? SCENES[0]!;
}
