// Clipper in the ASCII theme: the paper clip drawn with characters, in a bad mood and never without his
// cigarette. He is drawn at twice the density of the theme's text, so that the wire has a body, the
// eyes have lids and the mouth can be read in every picture. The scenes are written by hand, picture
// by picture, each with its own time; which one plays is decided by the classes Figure.tsx puts on him
// (his mood, the application, the voice talk). He is two layers: the wire with his face and what he
// holds (`::before`), and the cigarette with its smoke (`::after`), which has a clock of its own, so
// the smoke goes on rising whatever he does.
import { drawn, reel, sceneCss, type Puff, type Scene as FigureScene, type Side, type Text } from "./asciiFigure";

/** One picture of him. The wire stays; a scene changes his face and what stands to his right. */
export interface Pose {
  brows?: keyof typeof BROWS;
  eyes?: keyof typeof EYES;
  mouth?: keyof typeof MOUTHS;
  /** What stands to his right, by row (0 above his head to 23 at his feet). */
  side?: Side;
}

/** `row` is where the cigarette lies in the still picture of the smoke. */
export type Scene = FigureScene<Pose> & { row?: number };

export const CLIPPER_ROWS = 24;
export const CLIPPER_COLS = 52;
/** The column his wire begins at, the one behind it, and the row of the cigarette. */
const WIRE = 12;
const BESIDE = WIRE + 20;
const MOUTH_ROW = 10;
const CIG_ROW = MOUTH_ROW + 1;

/** The wire of a paper clip, long and straight: the large bend over his face, down on the left, the bend
 *  at the bottom, and up again to the small bend under his chin. Its gaps are even, so that they look
 *  like the wire's and not like a mouth. The letters and digits hold the places of the face. */
const BODY = [
  "   .=##########=.   ",
  ' .###"        "###. ',
  '.##"            "##.',
  "##BBBBBBBBBBBBBBBB##",
  "##BBBBBBBBBBBBBBBB##",
  "## 111111  111111 ##",
  "## 222222  222222 ##",
  "## 333333  333333 ##",
  "## 444444  444444 ##",
  "##                ##",
  "##   MMMMMMMMMM   ##",
  "##   MMMMMMMMMM   ##",
  "##   MMMMMMMMMM   ##",
  "##                ##",
  "##    .=####=.    ##",
  '##    ##"  "##    ##',
  "##    ##    ##    ##",
  "##    ##    ##    ##",
  "##    ##    ##    ##",
  "##    ##    ##    ##",
  '##    ##    ##    "#',
  '##    "#    ##      ',
  '"##.      .##"      ',
  '  "*######*"        ',
];

/** Two lines of sixteen: over both eyes. */
const BROWS = {
  cross: ["#m._        _.m#", '  "*#m.  .m#*"  '],
  bored: ["                ", " ######  ###### "],
  raised: ["#m._     .m##m. ", '  "*#m. "    "  '],
  up: [" _.m#      #m._ ", '#*"          "*#'],
} as const;

/** The four lines of an eye: the heavy lid, two of white with the pupil left out, the lower lid. */
const EYES = {
  left: ["######", "#  ###", "#  ###", '"####"'],
  right: ["######", "###  #", "###  #", '"####"'],
  shut: [".=##=.", "      ", "      ", '"####"'],
  roll: ["######", "##  ##", "######", '"####"'],
  wide: [".=##=.", "##  ##", "##  ##", '"####"'],
  hit: [".=##=.", "#\\\\//#", "#//\\\\#", '"####"'],
} as const;

/** Three lines of ten; the cigarette hangs in the left corner, on the middle one. */
const MOUTHS = {
  frown: [" .m####m. ", "####**####", '#*"    "*#'],
  flat: ["          ", "##########", ' """""""" '],
  smirk: ["       .m#", '########*"', ' """""    '],
  drag: ["          ", "######.   ", '  """*    '],
  blow: ["   .##.   ", "   #  #   ", '   "##"   '],
  oh: ["  .####.  ", "  ##  ##  ", '  "####"  '],
  ah: [".########.", "##      ##", '"########"'],
  teeth: [".########.", "#H|HHHH|H#", '"########"'],
} as const;

/** A pose as its lines, without the cigarette. */
export function drawClipper({ brows = "cross", eyes = "left", mouth = "frown", side = {} }: Pose): string[] {
  const lids = EYES[eyes];
  const brow = BROWS[brows];
  const lips = MOUTHS[mouth];
  const lines = BODY.map((line, row) =>
    line
      .replace("BBBBBBBBBBBBBBBB", brow[row - 3] ?? "")
      .replace(/([1-4])\1{5}/g, (_, n: string) => lids[Number(n) - 1] ?? "")
      .replace("MMMMMMMMMM", lips[row - MOUTH_ROW] ?? ""),
  );
  return drawn(lines.map((line) => " ".repeat(WIRE) + line), side, BESIDE);
}

/** The cigarette over the wire, as far as the corner of his mouth: ember, nine of paper, the filter. */
const CIGARETTE = "@MMMMMMMMM%%%%%";
/** The column of the ember, so that the smoke has room to its left. */
const CIG_COL = 2;
const PLUME_COLS = 11;
const PLUME_FRAMES = 12;
const PLUME_MS = 150;
const THICKNESS = " .:;oO0";

/** The smoke `up` rows over the ember, as density at column `x`: a thin thread that winds more the
 *  higher it is, gets wider and thinner, and moves up with `turn` (a whole turn leads back). */
function smokeAt(x: number, up: number, turn: number): number {
  const phase = 2 * Math.PI * (up / 7.5 - turn);
  const middle = 0.2 * up + (0.35 + 0.2 * up) * Math.sin(phase);
  const width = 0.8 + 0.13 * up;
  const body = Math.exp(-(((x - middle) / width) ** 2));
  // gaps travel up with it: puffs rather than a band
  return body * (1.05 - 0.06 * up) * (0.72 + 0.28 * Math.sin(phase * 2 + 1));
}

/** The smoke at a moment (0..1); `from` and `to` cut it, while he draws no new smoke comes. */
function plume(turn: number, from = 1, to = CIG_ROW): string[] {
  return Array.from({ length: CIG_ROW }, (_, row) => {
    const up = CIG_ROW - row;
    if (up < from || up > to) return "";
    const cells = Array.from({ length: PLUME_COLS + CIG_COL }, (_c, x) => {
      const step = Math.round(smokeAt(x - CIG_COL, up, turn) * (THICKNESS.length - 1));
      return THICKNESS[Math.max(0, Math.min(THICKNESS.length - 1, step))] ?? " ";
    });
    return cells.join("").trimEnd();
  });
}

/** The cigarette in his mouth and the smoke above it. */
const burn = (smoke: readonly string[], ember = "@"): string[] => [
  ...smoke,
  " ".repeat(CIG_COL) + ember + CIGARETTE.slice(1),
  ...Array<string>(CLIPPER_ROWS - CIG_ROW - 1).fill(""),
];

const BURNING: readonly Puff[] = Array.from({ length: PLUME_FRAMES }, (_, i) => [PLUME_MS, burn(plume(i / PLUME_FRAMES))]);
const STILL = burn(plume(0));
const burning = (from: number, count: number): Puff[] => Array.from({ length: count }, (_, i) => BURNING[(from + i) % PLUME_FRAMES]!);

/** On its way down, and on the ground beside him. */
const falling = (row: number, what: string): string[] => Array.from({ length: CLIPPER_ROWS }, (_, i) => (i === row ? " ".repeat(CIG_COL) + what : ""));
const GROUND_ROW = CLIPPER_ROWS - 1;
const onGround = (turn: number, to: number): string[] => {
  const smoke = plume(turn, 1, to).slice(CIG_ROW - to);
  return [...Array<string>(GROUND_ROW - to).fill(""), ...smoke, " ".repeat(CIG_COL) + CIGARETTE.slice(0, 10)];
};

/** Lines that stand on the ground, or from row `top` on. */
const stand = (lines: readonly string[], top = CLIPPER_ROWS - lines.length): Side => Object.fromEntries(lines.map((line, i) => [top + i, line]));

/** A screen of fourteen by four and what is on it; the hand goes up and down on the keys. */
const laptop = (screen: readonly string[], hand: 0 | 1, face: Pose = {}): Pose => ({
  brows: "bored",
  eyes: "right",
  ...face,
  side: stand([
    "  .================.",
    ...[0, 1, 2, 3].map((i) => `  #${(screen[i] ?? "").padEnd(16)}#`),
    "  '================'",
    hand ? "==m.::::::::::::::::" : "  :.::::::::::::::::",
    hand ? '  "::::::::::::::::"' : '==m*::::::::::::::"',
    " ===================",
    "   ||            ||",
    "   ||            ||",
  ]),
});

/** A page with four lines of text, and the lens over one of them. */
const page = (at: readonly [row: number, col: number] | null, face: Pose = {}): Pose => {
  const text = ["  ===== ====== = ", "", "  === ======= == ", "", "  ====== ==== == ", "", "  == ===== ===== ", ""];
  const lens = [".##.", "#  #", '"##*'];
  const lines = text.map((line, row) => {
    const part = at && lens[row - at[0]];
    const full = line.padEnd(16).slice(0, 16);
    return part && at ? full.slice(0, at[1]) + part + full.slice(at[1] + 4) : full;
  });
  return { eyes: "right", ...face, side: stand([" .================.", ...lines.map((l, i) => `${i === 4 ? "=" : " "}#${l}#`), " '================'"]) };
};
const found = (face: Pose): Pose => {
  const { side } = page(null);
  return { eyes: "right", ...face, side: { ...side, 18: " #  .########.    #", 19: "=#  ##  !!  ##    #", 20: ' #  "########"    #' } };
};

/** Three machines with a lamp each. */
const LAMP = { off: ["    ", "    "], on: [".##.", '"##"'], look: [".??.", '"??"'], bad: ["\\\\//", "//\\\\"] } as const;
const rack = (lamps: readonly (keyof typeof LAMP)[], face: Pose = {}, tool: readonly string[] = []): Pose => {
  const unit = (lamp: keyof typeof LAMP, i: number) => [
    ` # ${LAMP[lamp][0]} ======== #${i === 2 ? (tool[0] ?? "") : ""}`,
    ` # ${LAMP[lamp][1]} ======== #${i === 2 ? (tool[1] ?? "") : ""}`,
    i === 2 ? " '================'" : " #----------------#",
  ];
  return { eyes: "right", ...face, side: stand([" .================.", ...lamps.flatMap(unit)]) };
};

/** A list on a board; the first `done` points are ticked. */
const list = (done: number, face: Pose = {}): Pose => {
  const point = (i: number) => {
    const ticked = i < done;
    return [` # ${ticked ? "   .#" : ".--. "} ======= #${i === done ? " /" : ""}`, ` # ${ticked ? '"#*" ' : "'--' "} =====   #${i === done ? "/" : ""}`, " #                #"];
  };
  return { eyes: "right", ...face, side: stand([" .====.######.====.", ...[0, 1, 2].flatMap(point).slice(0, -1), " '================'"]) };
};

/** An open book; `turn` is how far the leaf has gone (0 to 3). */
const book = (turn: 0 | 1 | 2 | 3, face: Pose = {}): Pose => {
  const leaf = [
    ["                  ", " .------..------. ", " # ==== || ==== # ", "=# ==   || ==== # ", " # ==== || ===  # "],
    ["             __.  ", " .------..-\"\"  /. ", " # ==== || == /=# ", "=# ==   || = / =# ", " # ==== ||==/ = # "],
    ["        .#        ", " .------.#------. ", " # ==== |# ==== # ", "=# ==   |# ===  # ", " # ==== |# ==== # "],
    ["  .__             ", ' .\\  ""-..------. ', " #=\\ == || ==== # ", "=#= \\ = || ===  # ", " # = \\==|| ==== # "],
  ][turn]!;
  return { brows: "bored", eyes: "right", ...face, side: stand([...leaf, " # ===  || ==== # ", ' "======""======" ']) };
};

/** A bubble in the upper right corner. */
const bubble = (inside: readonly [string, string], tail: readonly string[]): Side =>
  stand(["    .============.", `   #${inside[0].padEnd(14)}#`, `   #${inside[1].padEnd(14)}#`, "    '============'", ...tail], 0);
const DOTS = [
  ["", ""],
  ["  ##", "  ##"],
  ["  ##  ##", "  ##  ##"],
  ["  ##  ##  ##", "  ##  ##  ##"],
] as const;
const answer = (dots: 0 | 1 | 2 | 3, face: Pose = {}): Pose => ({ eyes: "right", ...face, side: bubble(DOTS[dots], ["   /#", "  /"]) });

/** A thought: it rises from his head in two small clouds, and so far none was any good. */
const thought = (steps: 0 | 1 | 2 | 3, inside: readonly [string, string], face: Pose = {}): Pose => {
  const low = steps > 0 ? [" .."] : [];
  const high = steps > 1 ? ["  .##.", '  "##"'] : ["", ""];
  const cloud = bubble(inside, [...high, ...low]);
  return { brows: "raised", eyes: "right", mouth: "flat", ...face, side: steps > 2 ? cloud : { 4: high[0]!, 5: high[1]!, 6: low[0] ?? "" } };
};
const WHAT = ["     .##*#.", "       .#*"] as const;
const NOTHING = ["", "  ##  ##  ##"] as const;
const NO = ["     \\\\  //", "     //  \\\\"] as const;

/** A board on a stick with a question, and the button that wants to be pressed. */
const sign = (lit: boolean, face: Pose): Pose => ({
  ...face,
  side: stand(
    [
      "  .===============.",
      "  #   .#####.     #",
      "  #       .##     #",
      "  #      ##       #",
      "  #      ..       #",
      "  #               #",
      `  # ${lit ? "[###########]" : "[           ]"} #`,
      "  '======##======='",
      '====.    ##',
      '    "*##m##',
      "         ##",
      "         ##",
    ],
  ),
});

/** His watch, the hand goes round, and a foot that taps. */
const HANDS = { up: ["  #  ", "  #  ", "     "], right: ["     ", "  ###", "     "], down: ["     ", "  #  ", "  #  "], left: ["     ", "###  ", "     "] } as const;
const watch = (hand: keyof typeof HANDS, foot: boolean, face: Pose = {}): Pose => {
  const [a, b, c] = HANDS[hand];
  return {
    eyes: "right",
    ...face,
    side: { 14: "       .#####.", 15: `      ## ${a} ##`, 16: `======## ${b} ##`, 17: `      ## ${c} ##`, 18: '       "#####"', 22: foot ? "  _.m#" : "", 23: foot ? '  "' : "  ====" },
  };
};

const RIM = [" .", " #", " #", " #", ' "'];
/** Arcs of sound at distances of the ear (or the mouth), five rows from `top`. */
const arcs = (top: number, at: readonly number[], open: "(" | ")", hand: readonly string[] = []): Side =>
  Object.fromEntries(
    RIM.map((_, i) => {
      const edge = i === 0 || i === 4;
      const cells = Array<string>(18).fill(" ");
      [...(hand[i] ?? "")].forEach((c, col) => (cells[col] = c));
      for (const col of at) cells[col + (edge === (open === "(") ? 1 : 0)] = edge ? (open === "(") === (i === 0) ? "/" : "\\" : "#";
      return [top + i, cells.join("").trimEnd()];
    }),
  );
const EAR = ["_.##.", "   ##", "   ##", "  ##", '=*"'];
/** Sound that comes to his ear, or none; the hand is behind the ear. */
const ear = (at: readonly number[], face: Pose = {}): Pose => ({ brows: "raised", eyes: "right", mouth: "flat", ...face, side: arcs(5, at, "(", EAR) });

/** A syllable: the mouth, how far the sound has gone, and the hand that goes with it. */
const POINT = { 15: "       .##", 16: "      .##", 17: '====m##"' };
const FIST = { 16: "     .###.", 17: "====m#####", 18: '     "###"' };
const say = (mouth: keyof typeof MOUTHS, at: readonly number[], face: Pose = {}, hand: Side = {}): Pose => ({ mouth, ...face, side: { ...arcs(9, at, ")"), ...hand } });

const THUMB: Side = { 14: "       ##", 15: "      .##", 16: "    .m####m", 17: "    ######*", 18: "====######*", 19: '    "####*"' };
const FINE: Pose = { brows: "raised", eyes: "right", mouth: "smirk", side: THUMB };
const FALLEN: Pose = { brows: "up", eyes: "hit" };
const ALARM: Side = { 1: "    ##", 2: "    ##", 3: "    ##", 5: "    ##" };

/** Smoke he blows out to the right, picture by picture. */
const CLOUD: readonly Side[] = [
  { 11: "  .:" },
  { 10: "   .:-", 11: "  :-=+=", 12: "    .:" },
  { 9: "     .:-:", 10: "   :=+**+-", 11: "   -+***+=:", 12: "     .:-" },
  { 8: "       .--:.", 9: "     :=+**+=:", 10: "    -+*+=+*+-", 11: "      :-=+-." },
  { 6: "         .::.", 7: "       :=++=-.", 8: "      -+=::-+=.", 9: "       :=++=-", 10: "         .:." },
  { 3: "          .:.", 4: "        :-==-:", 5: "       -=:  :=-", 6: "        :-  -:", 7: "          .:." },
  { 1: "           . .", 2: "         .:  :.", 4: "         :    .", 5: "           . ." },
  { 1: "           .  ." },
];

/** The idle scene: he stares, looks away, takes a drag, holds it, and blows the smoke out. */
const STARE = 16;
const DRAG = 7;

export const SCENES: readonly Scene[] = [
  {
    name: "idle",
    on: "",
    still: {},
    beats: [
      [PLUME_MS * 8, {}],
      [PLUME_MS, { eyes: "shut" }],
      [PLUME_MS * (STARE - 9), { eyes: "right" }],
      [PLUME_MS * DRAG, { eyes: "shut", mouth: "drag" }],
      [PLUME_MS * 3, { mouth: "flat" }],
      ...CLOUD.map((side, i) => [PLUME_MS * (i > 3 ? 2 : 1), { mouth: i < 4 ? "blow" : "frown", eyes: i < 5 ? "left" : "right", side }] as const),
      [PLUME_MS * 5, { brows: "bored", eyes: "roll" }],
      [PLUME_MS, { eyes: "shut" }],
    ],
    // in step with the beats above: while he draws the thread breaks off and the ember glows
    behind: {
      still: STILL,
      beats: [
        ...burning(0, STARE),
        ...Array.from({ length: DRAG }, (_, i): Puff => [PLUME_MS, burn(plume((STARE + i) / PLUME_FRAMES, 2 + i * 2), i % 2 ? "@" : "O")]),
        ...Array.from({ length: 6 }, (_, i): Puff => [PLUME_MS, burn(plume((STARE + DRAG + i) / PLUME_FRAMES, 1, i * 2))]),
        ...burning(STARE + DRAG + 6, 15),
      ],
    },
  },
  {
    // a thought comes, and it was nothing
    name: "think",
    on: ".clip-thinking",
    still: thought(3, WHAT),
    beats: [
      [450, thought(0, WHAT)],
      [350, thought(1, WHAT)],
      [350, thought(2, WHAT)],
      [1000, thought(3, WHAT)],
      [700, thought(3, NOTHING, { eyes: "roll", brows: "bored" })],
      [150, thought(3, NOTHING, { eyes: "shut", brows: "bored" })],
      [900, thought(3, NO, { brows: "cross", mouth: "frown" })],
    ],
  },
  {
    // types a line with one hand, expects it to fail, and is right
    name: "type",
    on: ".clip-working",
    still: laptop([" > ### ####", " >   ## ##"], 0),
    beats: [
      [200, laptop([" > #"], 0)],
      [160, laptop([" > ###"], 1)],
      [160, laptop([" > ### ##"], 0)],
      [200, laptop([" > ### ####", " > "], 1)],
      [160, laptop([" > ### ####", " >   ##"], 0)],
      [420, laptop([" > ### ####", " >   ## ##"], 1)],
      [800, laptop(["    \\\\  //", "      ##", "    //  \\\\"], 0, { brows: "cross" })],
      [200, laptop([" > ### #", " >"], 1, { brows: "cross" })],
      [200, laptop([" > ### ####", " >   ####"], 0)],
      [700, laptop(["         .#", "        ##", '    "#.##', '      "*'], 0, { brows: "raised", mouth: "flat" })],
    ],
  },
  {
    // reads line by line with the lens and finds what he feared
    name: "read",
    on: ".clip-working.clip-app-research",
    still: page([3, 7]),
    beats: [
      [360, page([0, 1])],
      [360, page([0, 10])],
      [360, page([2, 2])],
      [360, page([2, 11])],
      [360, page([4, 4])],
      [500, found({ brows: "raised", mouth: "flat" })],
      [900, found({ eyes: "roll", brows: "bored" })],
    ],
  },
  {
    // goes down the rack; the last lamp is out, of course; a turn of the spanner
    name: "check",
    on: ".clip-working.clip-app-admin",
    still: rack(["on", "on", "off"]),
    beats: [
      [420, rack(["look", "off", "off"])],
      [420, rack(["on", "look", "off"])],
      [420, rack(["on", "on", "look"])],
      [800, rack(["on", "on", "bad"], { eyes: "roll", brows: "bored" })],
      [220, rack(["on", "on", "bad"], {}, ["m#", "*"])],
      [220, rack(["on", "on", "bad"], {}, [".", "##"])],
      [220, rack(["on", "on", "bad"], {}, ["m#", "*"])],
      [800, rack(["on", "on", "on"], { brows: "raised", mouth: "flat" })],
    ],
  },
  {
    name: "tick",
    on: ".clip-working.clip-app-project",
    still: list(1),
    beats: [
      [450, list(0)],
      [450, list(1)],
      [450, list(2)],
      [500, list(3, { brows: "raised", mouth: "flat" })],
      [600, list(3, { eyes: "roll", brows: "bored" })],
    ],
  },
  {
    // turns a page, bored
    name: "leaf",
    on: ".clip-working.clip-app-wiki",
    still: book(0),
    beats: [
      [900, book(0)],
      [150, book(1)],
      [150, book(2)],
      [150, book(3, { eyes: "left" })],
      [900, book(0, { eyes: "left" })],
      [150, book(0, { eyes: "shut" })],
    ],
  },
  {
    // writes an answer
    name: "write",
    on: ".clip-working.clip-app-chat",
    still: answer(3),
    beats: [
      [250, answer(0)],
      [320, answer(1)],
      [320, answer(2)],
      [600, answer(3)],
      [500, answer(3, { eyes: "roll", brows: "bored" })],
      [150, answer(3, { eyes: "shut", brows: "bored" })],
    ],
  },
  {
    // done. The most he gives is a raised brow, half a smile and a thumb; plays once
    name: "cheer",
    on: ".clip-done",
    still: FINE,
    once: true,
    beats: [
      [400, { eyes: "right" }],
      [500, { eyes: "roll", brows: "bored" }],
      [150, { eyes: "shut", brows: "bored" }],
      [300, { eyes: "right", brows: "raised", mouth: "flat" }],
      [250, { eyes: "right", brows: "raised", mouth: "smirk", side: { 18: "====####m", 19: '    "####"' } }],
      [400, FINE],
    ],
  },
  {
    // holds up a sign that asks, and lets you know that he waits
    name: "ask",
    on: ".clip-waiting",
    colour: "var(--warn)",
    still: sign(true, {}),
    beats: [
      [450, sign(true, {})],
      [450, sign(false, {})],
      [450, sign(true, { eyes: "right" })],
      [450, sign(false, { eyes: "right" })],
      [450, sign(true, { eyes: "roll", brows: "bored" })],
      [450, sign(false, { eyes: "roll", brows: "bored" })],
      [150, sign(true, { eyes: "shut" })],
    ],
  },
  {
    // the cigarette falls out of his mouth and burns on at his feet; plays once
    name: "drop",
    on: ".clip-error",
    colour: "var(--bad)",
    still: FALLEN,
    once: true,
    beats: [
      [500, { brows: "up", eyes: "wide", mouth: "oh", side: ALARM }],
      [450, { brows: "up", eyes: "wide", mouth: "oh", side: ALARM }],
      [700, { eyes: "shut" }],
      [600, FALLEN],
    ],
    row: GROUND_ROW,
    behind: {
      still: onGround(0, 8),
      beats: [
        [500, STILL],
        [110, falling(12, "  @MMMMMMM%%")],
        [110, falling(16, "    @MMMMM%%")],
        [110, falling(20, " %%MMMMMMM@")],
        [120, onGround(0, 0)],
        ...[2, 4, 6, 8].map((to, i): Puff => [325, onGround(i / PLUME_FRAMES, to)]),
      ],
    },
  },
  {
    // looks at his watch and taps a foot
    name: "queue",
    on: ".clip-queued",
    still: watch("up", false),
    beats: [
      [400, watch("up", false)],
      [400, watch("right", true)],
      [400, watch("down", false, { eyes: "roll", brows: "bored" })],
      [400, watch("left", true, { eyes: "roll", brows: "bored" })],
    ],
  },
  {
    // the voice talk: he waits for a word, the hand behind the ear
    name: "listen",
    on: ".clip-voice-listening",
    still: ear([]),
    beats: [
      [2000, ear([])],
      [150, ear([], { eyes: "shut" })],
      [1300, ear([], { eyes: "left" })],
      [900, ear([], { eyes: "roll", brows: "bored" })],
    ],
  },
  {
    // somebody speaks: the sound comes in, and he has heard it before
    name: "hear",
    on: ".clip-voice-hearing",
    still: ear([8]),
    beats: [
      [160, ear([16])],
      [160, ear([13])],
      [160, ear([10, 16])],
      [160, ear([7, 13])],
      [160, ear([10], { brows: "cross" })],
      [160, ear([7], { brows: "cross" })],
      [260, ear([], { eyes: "shut", brows: "cross" })],
    ],
  },
  {
    // speaks round the cigarette: syllables of different length, a breath between two sentences, a
    // finger that makes the point
    name: "speak",
    on: ".clip-voice-speaking",
    still: say("ah", [3]),
    beats: [
      [130, say("oh", [2])],
      [110, say("flat", [5])],
      [170, say("ah", [2, 8], {}, POINT)],
      [120, say("teeth", [5, 11], {}, POINT)],
      [140, say("oh", [2, 8, 14], {}, POINT)],
      [280, say("frown", [11], { eyes: "shut" })],
      [130, say("ah", [2], { eyes: "right", brows: "raised" }, FIST)],
      [150, say("oh", [5], { eyes: "right", brows: "raised" }, FIST)],
      [130, say("teeth", [2, 8], { eyes: "right", brows: "raised" }, FIST)],
      [400, say("frown", [11], { eyes: "roll", brows: "bored" })],
    ],
  },
];

/** The scenes as rules and keyframes for the figure `on`, a sheet for each: at this density every one
 *  takes a good part of what a sheet may hold. */
export function clipperCss(on: string, text: Text): string[] {
  const burns = reel("ascii-burn", BURNING.map(([ms, lines]) => [ms, text(lines)]));
  const scenes = SCENES.map((scene) =>
    sceneCss(scene, { on, text, prefix: "ascii", draw: drawClipper, behind: { still: STILL, plays: burns.plays }, more: `--cig: ${scene.row ?? CIG_ROW}; --cig-col: ${CIG_COL};` }),
  );
  return [burns.frames, ...scenes];
}

/** What the tests look at: every picture of the cigarette. */
export const SMOKES: readonly (readonly string[])[] = [
  ...BURNING.map(([, lines]) => lines),
  ...SCENES.flatMap((s) => (s.behind ? [s.behind.still, ...s.behind.beats.map(([, lines]) => lines)] : [])),
];
