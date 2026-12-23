// What the figures of the ASCII theme share: a scene as data, the things a figure holds, and how a
// scene becomes CSS. A figure is two layers of text: itself (`::before`) and what goes on behind it
// (`::after`: Clipper's cigarette and its smoke, the desert the dino runs through), each a film of
// pictures stepped by keyframes.

/** What stands to a figure's right, by row. */
export type Side = Readonly<Record<number, string>>;

/** A picture and how long it stands, in ms. */
export type Beat<Pose> = readonly [number, Pose];

/** A picture of the layer behind, as its lines. */
export type Puff = readonly [number, readonly string[]];

export interface Scene<Pose> {
  name: string;
  /** Where it plays, as a selector on the figure. */
  on: string;
  beats: readonly Beat<Pose>[];
  /** The picture that stays when nothing moves (after a scene that plays once, or with less motion). */
  still: Pose;
  once?: boolean;
  /** The colour of the figure, `--wire`; the accent without one. */
  colour?: string;
  /** The layer behind in this scene, in step with the beats; without it the figure's usual one plays. */
  behind?: { beats: readonly Puff[]; still: readonly string[] };
}

/** Writes lines as a CSS string. */
export type Text = (lines: readonly string[]) => string;

/** A figure's lines with what stands beside them from column `at` on. */
export function drawn(lines: readonly string[], side: Side, at: number): string[] {
  return lines.map((line, row) => (line.padEnd(at) + (side[row] ?? "")).trimEnd());
}

/** What a figure can hold or show; the things stand on the ground, on row 9. Eleven columns at most. */
export const SIDE = {
  laptop: (code: string, hand: 0 | 1): Side => ({
    6: "  .-------.",
    7: `  |${code.padEnd(7)}|`,
    8: `${hand ? "-." : "--"}'-------'`,
    9: `${hand ? " '" : "  "}[:::::::]`,
  }),
  page: ([a, b, c]: readonly [string, string, string]): Side => ({
    5: " .-------.",
    6: ` |${a}|`,
    7: `-|${b}|`,
    8: ` |${c}|`,
    9: " '-------'",
  }),
  rack: (a: string, b: string, c: string, tool = ""): Side => ({
    5: " .-------.",
    6: ` |[${a}] ===|`,
    7: ` |[${b}] ===|`,
    8: ` |[${c}] ===|${tool}`,
    9: " '-------'",
  }),
  /** A list with the first `done` points ticked and the pen at the next one. */
  list: (done: number): Side => {
    const point = (i: number) => ` |[${i < done ? "x" : " "}] ---|${i === done ? "/" : ""}`;
    return { 5: " .--[ ]--.", 6: point(0), 7: point(1), 8: point(2), 9: " '-------'" };
  },
  book: (upper: string, lower: string): Side => ({ 6: " .---.---.", 7: `-|${upper}|`, 8: ` |${lower}|`, 9: " '---^---'" }),
  answer: (dots: string): Side => ({ 1: "  .-------.", 2: `  | ${dots.padEnd(5)} |`, 3: "  '/------'" }),
  /** A thought on its way up; the text stands in it once it has arrived. */
  thought: (steps: 0 | 1 | 2 | 3, text: string): Side => ({
    1: steps > 2 ? `   ( ${text} )` : "",
    2: steps > 1 ? "  o" : "",
    3: steps > 0 ? " ." : "",
  }),
  sign: (cursor: string): Side => ({ 4: " .-------.", 5: ` | y/n ${cursor} |`, 6: "-'---.---'", 7: "     |", 8: "     |" }),
};

/** A film as an animation and its keyframes; every picture is a CSS string already. */
export function reel(name: string, beats: readonly (readonly [number, string])[], once = false): { plays: string; frames: string } {
  const total = beats.reduce((sum, [ms]) => sum + ms, 0);
  const starts = beats.map((_, i) => beats.slice(0, i).reduce((sum, [ms]) => sum + ms, 0));
  const frames = beats.map(([, content], i) => `${((starts[i]! / total) * 100).toFixed(2)}%{content:${content}}`);
  return {
    plays: `animation: ${name} ${total}ms step-end ${once ? "1" : "infinite"};`,
    frames: `@keyframes ${name} {${frames.join("")}}`,
  };
}

/** One scene as its rules and keyframes for the figure `on`. */
export function sceneCss<Pose>(
  scene: Scene<Pose>,
  figure: {
    on: string;
    text: Text;
    /** Starts the names of the keyframes. */
    prefix: string;
    draw: (pose: Pose) => string[];
    /** The layer behind where the scene brings none: a picture and the animation that plays. */
    behind: { still: readonly string[]; plays: string };
    /** Further declarations for the layer behind. */
    more?: string;
  },
): string {
  const { text, prefix, draw, more = "" } = figure;
  const at = figure.on + scene.on;
  const own = reel(`${prefix}-${scene.name}`, scene.beats.map(([ms, pose]) => [ms, text(draw(pose))]), scene.once);
  const film = scene.behind && reel(`${prefix}-${scene.name}-behind`, scene.behind.beats.map(([ms, lines]) => [ms, text(lines)]), scene.once);
  // every scene says what goes on behind: a more specific one would else keep the idle scene's film
  const still = scene.behind?.still ?? figure.behind.still;
  return [
    `${at}::before { content: ${text(draw(scene.still))}; ${own.plays} --wire: ${scene.colour ?? "var(--accent)"}; }`,
    own.frames,
    `${at}::after { content: ${text(still)}; ${film?.plays ?? figure.behind.plays} ${more} }`,
    ...(film ? [film.frames] : []),
  ].join("\n");
}
