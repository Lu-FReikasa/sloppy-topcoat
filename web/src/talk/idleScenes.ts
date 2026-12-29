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
}

const WIDE = Array.from({ length: COLS });
const HIGH = Array.from({ length: ROWS });

/** The picture in the middle of the box: always ROWS lines of COLS characters. */
export function boxed(lines: readonly string[]): string[] {
  const shown = lines.slice(0, ROWS);
  const width = Math.min(COLS, Math.max(0, ...shown.map((l) => l.length)));
  const left = Math.floor((COLS - width) / 2);
  const above = Math.floor((ROWS - shown.length) / 2);
  return HIGH.map((_, y) => (" ".repeat(left) + (shown[y - above] ?? "")).slice(0, COLS).padEnd(COLS));
}

/** An empty sheet and a pen that draws only inside it. */
function sheet() {
  const cells = HIGH.map(() => WIDE.map(() => " "));
  return {
    put(x: number, y: number, text: string) {
      const row = cells[Math.round(y)];
      if (!row) return;
      [...text].forEach((c, i) => {
        const at = Math.round(x) + i;
        if (c !== " " && at >= 0 && at < COLS) row[at] = c;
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

const HYPER_CORNERS = [-1, 1].flatMap((w) =>
  [-1, 1].flatMap((x) => [-1, 1].flatMap((y) => [-1, 1].map((z) => [w, x, y, z] as const))),
);
const HYPER_EDGES = HYPER_CORNERS.flatMap((a, i) =>
  HYPER_CORNERS.slice(i + 1)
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

function tesseract(): Film {
  let t = 0;
  return () => {
    const [a, b] = [t * 0.055, t * 0.037];
    t += 1;
    const at = ([w, x, y, z]: readonly number[]) => {
      // rotation in the x-w plane
      const x1 = x! * Math.cos(a) + w! * Math.sin(a);
      const w1 = w! * Math.cos(a) - x! * Math.sin(a);
      // rotation in the y-z plane
      const y2 = y! * Math.cos(b) + z! * Math.sin(b);
      const z2 = z! * Math.cos(b) - y! * Math.sin(b);
      // perspective 4D -> 3D
      const d4 = 3 / (3 - w1);
      const px = x1 * d4;
      const py = y2 * d4;
      const pz = z2 * d4;
      // perspective 3D -> 2D
      const d3 = 4 / (4 + pz);
      return {
        x: (COLS - 1) / 2 + px * d3 * 4.2,
        y: (ROWS - 1) / 2 + py * d3 * 2.1,
        z: pz,
      };
    };
    const { put, lines } = sheet();
    const drawn = HYPER_EDGES.map(([p, q]) => [at(p), at(q)] as const).sort(
      (m, n) => n[0].z + n[1].z - m[0].z - m[1].z,
    );
    for (const [p, q] of drawn) {
      const depth = p.z + q.z;
      const sign = depth > 0.6 ? "." : depth > -0.6 ? ":" : "#";
      for (let i = 0; i <= 40; i += 1)
        put(p.x + ((q.x - p.x) * i) / 40, p.y + ((q.y - p.y) * i) / 40, sign);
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

export const SCENES: readonly IdleScene[] = [
  { name: "drift", ms: 700, start: drift },
  { name: "torus", ms: 160, start: torus },
  { name: "cube", ms: 110, start: cube },
  { name: "tesseract", ms: 110, start: tesseract },
  { name: "life", ms: 220, start: life },
  { name: "fire", ms: 110, start: fire },
  { name: "stars", ms: 90, start: stars },
  { name: "aquarium", ms: 150, start: aquarium },
  { name: "dino", ms: 90, start: dino },
  { name: "clipper", ms: 260, start: clipper },
];

/** One of the scenes, not the one that was shown last. */
export function pickScene(last: string | null, chance: Chance = Math.random): IdleScene {
  const others = SCENES.filter((s) => s.name !== last);
  return others[Math.floor(chance() * others.length)] ?? SCENES[0]!;
}
