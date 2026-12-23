// The dino in the ASCII theme: small, in a good mood and glad to help, after the one that runs through
// the desert when a browser has no network. Between two tasks he plays his own game: he runs, a cactus
// comes, he jumps. Like Clipper's his scenes are written by hand (asciiFigure.ts); behind him lies the
// desert, which moves only while he runs.
import { drawn, sceneCss, SIDE, type Beat, type Puff, type Scene as FigureScene, type Side, type Text } from "./asciiFigure";

export interface Pose {
  /** One character: `o` open, `^` happy, `-` shut, `x` hit. */
  eye?: string;
  /** Closed it smiles; open while he speaks or cheers. */
  mouth?: "smile" | "open" | "small";
  tail?: "up" | "down";
  legs?: "stand" | "left" | "right" | "air";
  /** Two rows at his chest. */
  arm?: readonly [string, string];
  side?: Side;
  /** How many rows he is off the ground (0 to 2). */
  hop?: 0 | 1 | 2;
}

export type Scene = FigureScene<Pose>;

/** Two rows of sky for a jump, eight of dino, one of ground. */
export const DINO_ROWS = 11;
export const DINO_COLS = 29;
const SKY = 2;

const JAW = {
  smile: ["  \\__/|", ".----'"],
  small: ["   __/|", ".----'"],
  open: [" .---'", "'---."],
} as const;
const TAIL = { up: ["  .    ", "  |\\_.-", "  \\    "], down: ["       ", " ___.-", "  \\    "] } as const;
const LEGS = { stand: "|_|_", left: "|_ \\", right: "/ |_", air: "/_/_" } as const;

const REST = ["--.", "  '"] as const;
const HOLD = ["------", ""] as const;
const REACH = ["--.", "  '---"] as const;
const WAVE = ["--'", ""] as const;
const WAVE_OUT = ["--/", ""] as const;
const CHIN = ["-.", ""] as const;

/** A pose as eleven lines, without the desert. */
export function drawDino({ eye = "o", mouth = "smile", tail = "up", legs = "stand", arm = REST, side = {}, hop = 0 }: Pose): string[] {
  const [snout, jaw] = JAW[mouth];
  const [tip, bend, root] = TAIL[tail];
  const body = [
    "        .-------.",
    `        | ${eye}     |`,
    `        | ${snout}`,
    `${tip} |  ${jaw}`,
    `${bend.padEnd(7, "-")}'  |${arm[0]}`,
    `${root}    |${arm[1]}`,
    "   '-. .--'",
    `     ${LEGS[legs]}`,
  ];
  const sky = Array<string>(SKY - hop).fill("");
  const below = Array<string>(hop + 1).fill("");
  return drawn([...sky, ...body, ...below], side, 17);
}

const GROUND = "_.___-____,___._____-___.____,__";
/** The ground, moved on by `step`; a cactus at column `x` when there is one. */
export function desert(step: number, x?: number): string[] {
  const from = step % GROUND.length;
  const rows = Array<string>(DINO_ROWS).fill("");
  rows[DINO_ROWS - 1] = (GROUND.slice(from) + GROUND.slice(0, from)).slice(0, DINO_COLS - 1);
  if (x !== undefined) {
    rows[8] = `${" ".repeat(x)}|_|`;
    rows[9] = `${" ".repeat(x)} |`;
  }
  return rows;
}

const STEP_MS = 90;
const CACTUS_FROM = DINO_COLS - 3;
/** The run: the cactus comes a column a step, and he is in the air while it is below him. */
export const DINO_RUN = Array.from({ length: CACTUS_FROM + 1 }, (_, i) => {
  const x = CACTUS_FROM - i;
  const hop: 0 | 1 | 2 = x > 14 ? 0 : x > 12 ? 1 : x > 2 ? 2 : x > 0 ? 1 : 0;
  const legs = hop > 0 ? "air" : i % 4 < 2 ? "left" : "right";
  const landed = x === 0;
  const pose: Pose = { eye: hop > 0 || landed ? "^" : "o", mouth: hop > 1 ? "open" : "smile", tail: hop > 0 ? "down" : "up", legs, hop };
  return { pose, behind: desert(i, x) };
});

const code = (text: string, hand: 0 | 1, face: Pose = {}): Pose => ({ arm: REACH, tail: hand ? "up" : "down", ...face, side: SIDE.laptop(text, hand) });
const page = (lines: readonly [string, string, string], face: Pose = {}): Pose => ({ arm: REACH, ...face, side: SIDE.page(lines) });
const rack = (a: string, b: string, c: string, tool = "", face: Pose = {}): Pose => ({ arm: REACH, ...face, side: SIDE.rack(a, b, c, tool) });
const list = (done: number, face: Pose = {}): Pose => ({ arm: REACH, tail: done % 2 ? "down" : "up", ...face, side: SIDE.list(done) });
const book = (upper: string, lower: string, face: Pose = {}): Pose => ({ arm: REACH, ...face, side: SIDE.book(upper, lower) });
const answer = (dots: string, face: Pose = {}): Pose => ({ ...face, side: SIDE.answer(dots) });
const thought = (steps: 0 | 1 | 2 | 3, text: string, face: Pose = {}): Pose => ({ arm: CHIN, mouth: "small", ...face, side: SIDE.thought(steps, text) });
const sign = (cursor: string, face: Pose = {}): Pose => ({ arm: HOLD, ...face, side: SIDE.sign(cursor) });
/** Sound that comes to him, or goes out from his mouth. */
const wave = (sound: string, face: Pose = {}): Pose => ({ ...face, side: { 3: ` ${sound}`, 4: ` ${sound}`, 5: ` ${sound}` } });
const hum = (note: Side, face: Pose): Pose => ({ ...face, side: note });

const YAY: Pose = { eye: "^", mouth: "open", arm: WAVE, side: { 1: "  yay!" } };
const OUCH: Pose = { eye: "x", mouth: "small", tail: "down", side: { 1: " ouch" } };
const HIT = 14;

export const SCENES: readonly Scene[] = [
  {
    // stands, wags, blinks, looks happy, and then plays a round
    name: "idle",
    on: "",
    still: {},
    beats: [
      [900, {}],
      [220, { tail: "down" }],
      [220, {}],
      [220, { tail: "down" }],
      [900, {}],
      [140, { eye: "-" }],
      [900, { eye: "^" }],
      [500, {}],
      ...DINO_RUN.map(({ pose }): Beat<Pose> => [STEP_MS, pose]),
      [700, { eye: "^", mouth: "open", side: { 1: "  +1" } }],
      [600, { eye: "^" }],
    ],
    behind: {
      still: desert(0),
      beats: [[4000, desert(0)], ...DINO_RUN.map(({ behind }): Puff => [STEP_MS, behind]), [1300, desert(DINO_RUN.length)]],
    },
  },
  {
    // a claw at the chin, and the third thought is a good one
    name: "think",
    on: ".clip-thinking",
    still: thought(3, "?"),
    beats: [
      [350, thought(0, "")],
      [300, thought(1, "")],
      [300, thought(2, "")],
      [700, thought(3, "?")],
      [220, thought(3, "?", { tail: "down" })],
      [500, thought(3, "..")],
      [140, thought(3, "..", { eye: "-" })],
      [300, thought(3, "!", { eye: "^", mouth: "open", arm: WAVE })],
      [300, thought(3, "!", { eye: "^", mouth: "open", arm: WAVE, hop: 1 })],
      [400, thought(3, "!", { eye: "^", arm: WAVE })],
    ],
  },
  {
    // types with both claws, his tail keeps time, and it runs
    name: "type",
    on: ".clip-working",
    still: code(">if x:_", 0),
    beats: [
      [200, code(">_", 0)],
      [140, code(">i_", 1)],
      [140, code(">if_", 0)],
      [180, code(">if x_", 1)],
      [320, code(">if x:_", 0)],
      [300, code(">ok", 1, { eye: "^" })],
      [500, code(">ok :)", 0, { eye: "^", mouth: "open" })],
    ],
  },
  {
    // sniffs along the lines with the lens and finds it
    name: "read",
    on: ".clip-working.clip-app-research",
    still: page(["~~ ~~~~", "~~(=)~~", "~~~~ ~~"]),
    beats: [
      [320, page(["(=)~~~~", "~~~~ ~~", "~~ ~~~~"])],
      [320, page(["~~ ~(=)", "~~~~ ~~", "~~ ~~~~"], { tail: "down" })],
      [320, page(["~~ ~~~~", "(=)~ ~~", "~~ ~~~~"])],
      [320, page(["~~ ~~~~", "~~~~(=)", "~~ ~~~~"], { tail: "down" })],
      [450, page(["~~ ~~~~", "~~~~ ~~", "~~(!)~~"], { eye: "^", mouth: "open" })],
      [450, page(["~~ ~~~~", "~~~~ ~~", "~~(!)~~"], { eye: "^", mouth: "open", tail: "down" })],
    ],
  },
  {
    // goes down the rack and puts the last lamp right
    name: "check",
    on: ".clip-working.clip-app-admin",
    still: rack("+", "+", " "),
    beats: [
      [380, rack("?", " ", " ")],
      [380, rack("+", "?", " ", "", { tail: "down" })],
      [380, rack("+", "+", "?")],
      [380, rack("+", "+", "!", "", { mouth: "small" })],
      [220, rack("+", "+", "!", "-C")],
      [220, rack("+", "+", "!", "/C")],
      [350, rack("+", "+", "+", "", { eye: "^", mouth: "open" })],
      [350, rack("+", "+", "+", "", { eye: "^", mouth: "open", tail: "down" })],
    ],
  },
  {
    name: "tick",
    on: ".clip-working.clip-app-project",
    still: list(1),
    beats: [
      [380, list(0)],
      [380, list(1)],
      [380, list(2)],
      [350, list(3, { eye: "^", mouth: "open", tail: "up" })],
      [350, list(3, { eye: "^", mouth: "open", tail: "down" })],
    ],
  },
  {
    // turns a page and likes the next one, too
    name: "leaf",
    on: ".clip-working.clip-app-wiki",
    still: book("== |== ", "=  |==="),
    beats: [
      [700, book("== |== ", "=  |===")],
      [150, book("== |= /", "=  |==/")],
      [150, book("== | |=", "=  | |=", { tail: "down" })],
      [150, book("\\ =|== ", "\\= |=  ", { tail: "down" })],
      [500, book("===|== ", "== |=  ", { eye: "^" })],
      [140, book("===|== ", "== |=  ", { eye: "-" })],
    ],
  },
  {
    // writes an answer, with a smile at the end
    name: "write",
    on: ".clip-working.clip-app-chat",
    still: answer(". . ."),
    beats: [
      [280, answer(".")],
      [280, answer(". .", { tail: "down" })],
      [280, answer(". . .")],
      [600, answer(" :)", { eye: "^", mouth: "open", tail: "down" })],
    ],
  },
  {
    // two jumps for joy; plays once
    name: "cheer",
    on: ".clip-done",
    colour: "var(--ok)",
    still: YAY,
    once: true,
    beats: [
      [140, { eye: "o", mouth: "open", tail: "down" }],
      [120, { eye: "^", mouth: "open", arm: WAVE, legs: "air", hop: 1, side: { 2: "  *" } }],
      [220, { eye: "^", mouth: "open", arm: WAVE_OUT, legs: "air", hop: 2, side: { 1: "   *", 3: " +" } }],
      [120, { eye: "^", mouth: "open", arm: WAVE, legs: "air", hop: 1, side: { 1: "   +  *", 3: "  ." } }],
      [160, { eye: "^", mouth: "open", tail: "down", side: { 2: "    .  +" } }],
      [120, { eye: "^", mouth: "open", arm: WAVE, legs: "air", hop: 1, side: { 2: " *", 4: "   +" } }],
      [220, { eye: "^", mouth: "open", arm: WAVE_OUT, legs: "air", hop: 2, side: { 1: "  *   +", 3: "    *" } }],
      [120, { eye: "^", mouth: "open", arm: WAVE, legs: "air", hop: 1, side: { 1: "  +   ." } }],
      [300, YAY],
      [220, { ...YAY, tail: "down" }],
      [220, YAY],
      [220, { ...YAY, tail: "down" }],
    ],
  },
  {
    // holds up the sign and wags: your click
    name: "ask",
    on: ".clip-waiting",
    colour: "var(--warn)",
    still: sign("_"),
    beats: [
      [400, sign("_")],
      [400, sign(" ", { tail: "down" })],
      [400, sign("_", { eye: "^" })],
      [400, sign(" ", { eye: "^", tail: "down" })],
      [140, sign(" ", { eye: "-" })],
    ],
  },
  {
    // ran into the cactus; plays once
    name: "drop",
    on: ".clip-error",
    colour: "var(--bad)",
    still: OUCH,
    once: true,
    beats: [
      ...DINO_RUN.slice(0, HIT - 2).map(({ pose }): Beat<Pose> => [STEP_MS, { ...pose, hop: 0, legs: pose.legs === "air" ? "left" : pose.legs, eye: "o" }]),
      [260, { eye: "O", mouth: "open", tail: "down", side: { 1: " !" } }],
      [400, OUCH],
      [400, { ...OUCH, side: {} }],
      [400, OUCH],
    ],
    behind: {
      still: desert(HIT, HIT),
      beats: [...DINO_RUN.slice(0, HIT - 2).map(({ behind }): Puff => [STEP_MS, behind]), [1460, desert(HIT, HIT)]],
    },
  },
  {
    // hums while he waits for his turn
    name: "queue",
    on: ".clip-queued",
    still: hum({ 2: "  d" }, { eye: "^", mouth: "small" }),
    beats: [
      [360, hum({ 4: " d" }, { eye: "^", mouth: "small", legs: "left" })],
      [360, hum({ 3: "  d", 4: "" }, { eye: "^", mouth: "small", tail: "down" })],
      [360, hum({ 2: "   d", 4: " J" }, { eye: "^", mouth: "small", legs: "right" })],
      [360, hum({ 1: "    d", 3: "  J" }, { eye: "^", mouth: "small", tail: "down" })],
      [360, hum({ 2: "   J" }, { eye: "o", mouth: "small" })],
    ],
  },
  {
    // the voice talk: all ears, the tail wags
    name: "listen",
    on: ".clip-voice-listening",
    still: { arm: CHIN },
    beats: [
      [900, { arm: CHIN }],
      [220, { arm: CHIN, tail: "down" }],
      [220, { arm: CHIN }],
      [220, { arm: CHIN, tail: "down" }],
      [900, { arm: CHIN, eye: "^" }],
      [140, { arm: CHIN, eye: "-" }],
    ],
  },
  {
    // somebody speaks: the sound comes in, he nods along
    name: "hear",
    on: ".clip-voice-hearing",
    still: wave("  ("),
    beats: [
      [160, wave("      (")],
      [160, wave("    ( (")],
      [160, wave("  ( (", { tail: "down" })],
      [160, wave("( (", { tail: "down" })],
      [160, wave("(")],
      [260, wave("", { eye: "^", tail: "down" })],
    ],
  },
  {
    // speaks: the jaw goes with the syllables, a claw helps to explain
    name: "speak",
    on: ".clip-voice-speaking",
    still: wave(")", { mouth: "open" }),
    beats: [
      [130, wave(")", { mouth: "open" })],
      [110, wave(" )", { mouth: "smile" })],
      [170, wave(")  )", { mouth: "open", arm: WAVE })],
      [110, wave(" )  )", { mouth: "small", arm: WAVE_OUT })],
      [150, wave(") )", { mouth: "open", arm: WAVE })],
      [260, wave("  ) )", { eye: "-", tail: "down" })],
      [130, wave(")", { mouth: "open", eye: "^" })],
      [110, wave(" )", { mouth: "small", eye: "^" })],
      [150, wave(")  )", { mouth: "open", eye: "^", arm: WAVE_OUT })],
      [340, wave("    )", { eye: "^", tail: "down" })],
    ],
  },
];

/** The scenes as rules and keyframes for the figure `on`, in two parts: his game alone, with a picture
 *  for every step of the run, fills most of a sheet. */
export function dinoCss(on: string, text: Text): [game: string, rest: string] {
  const [game = "", ...rest] = SCENES.map((scene) => sceneCss(scene, { on, text, prefix: "dino", draw: drawDino, behind: { still: desert(0), plays: "animation: none;" } }));
  return [game, rest.join("\n")];
}
