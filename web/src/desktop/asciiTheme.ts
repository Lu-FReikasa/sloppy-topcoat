// The style sheet of the built-in theme "ASCII": an old text terminal, drawn only with the printable
// characters of 7-bit ASCII. It is data like any theme's sheet (docs/THEMES.md) and stays within the
// same limits; the functions here only write its long parts (the frames of the animations).
//
// How things are drawn without a script:
// - frames, rules and meters are lines cut into character cells by gradients, so they follow the
//   person's hue; where a row of "-" crosses a column of "|", a "+" appears;
// - pictures that change (the torus, the logo, the spinners) are text: `content` stepped by keyframes;
// - the rain is a mask of falling letters on a layer that only moves, one line per step, so the
//   browser draws it once and shifts it.

import { clipperCss } from "./asciiClipper";
import { dinoCss } from "./asciiDino";
import { TORUS, torusFrame } from "../talk/torus";

const ESCAPE = /[\\"]/g;

/** Lines of text as a CSS string. The empty alternative text keeps it from screen readers. */
function cssText(lines: readonly string[]): string {
  return `"${lines.map((l) => l.trimEnd().replace(ESCAPE, "\\$&")).join("\\a ")}" / ""`;
}

/** A small deterministic generator (0 to 1): the sheet is the same on every load. */
function scatter(seed: number): () => number {
  let s = seed;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

/** `@keyframes` that show one text after the other; `hold` is the share the last one stays. */
function film(name: string, frames: readonly string[], hold = 0): string {
  const moving = hold > 0 ? frames.length - 1 : frames.length;
  const at = (i: number) => ((i / moving) * (1 - hold) * 100).toFixed(2);
  return `@keyframes ${name} {\n${frames.map((f, i) => `${at(i)}% { content: ${f}; }`).join("\n")}\n}`;
}

// ---------- the torus ----------

const torus = Array.from({ length: TORUS.frames }, (_, i) => cssText(torusFrame((i / TORUS.frames) * 2 * Math.PI)));

// ---------- the logo, deciphered ----------

const LOGO = [
  "#####  ###  ####   ####  ###   ###  #####",
  "  #   #   # #   # #     #   # #   #   #  ",
  "  #   #   # ####  #     #   # #####   #  ",
  "  #   #   # #     #     #   # #   #   #  ",
  "  #    ###  #      ####  ###  #   #   #  ",
];
const NOISE = "!$%&*+=?/<>01X#";
const LOGO_FRAMES = 12;

/** The logo out of noise: each cell shows other characters until its own moment comes. */
function logoFilm(): string[] {
  const next = scatter(7);
  const moment = LOGO.map((l) => [...l].map(() => Math.floor(next() * (LOGO_FRAMES - 1))));
  return Array.from({ length: LOGO_FRAMES }, (_, f) =>
    cssText(LOGO.map((l, y) => [...l].map((c, x) => (f > moment[y]![x]! ? c : NOISE[Math.floor(next() * NOISE.length)]!)).join(""))),
  );
}

const logo = logoFilm();

// ---------- images (masks: only their shape counts, the colour is the theme's) ----------

const ENCODE = /[%#<>"'()]/g;

function svg(width: number, height: number, body: string): string {
  const doc = `<svg xmlns='http://www.w3.org/2000/svg' width='${width}' height='${height}'>${body}</svg>`;
  return `url("data:image/svg+xml,${doc.replace(ENCODE, (c) => `%${c.charCodeAt(0).toString(16)}`)}")`;
}

const LINE = 16;
const RAIN_ROWS = 40;
const RAIN = RAIN_ROWS * LINE;
const LETTERS = "0123456789ABCDEFGHKLMNPRSTXYZ+-*/=:.;$#";

/** A tile of falling drops: letters in a column, bright at the lower end. The group is drawn once
 *  more one tile higher, so a drop that leaves the tile at the bottom goes on at its top. */
function rain(seed: number, cols: number, drops: number): string {
  const next = scatter(seed);
  const CELL = 10;
  const body = Array.from({ length: drops }, (_, i) => {
    const x = Math.floor(((i + next() * 0.8) / drops) * cols) * CELL;
    const top = Math.floor(next() * RAIN_ROWS);
    const length = 6 + Math.floor(next() * 13);
    const letters = Array.from({ length }, () => LETTERS[Math.floor(next() * LETTERS.length)]!);
    return `<text x='${x + 5}' y='${top * LINE}' textLength='${length * LINE}'>${letters.join("")}</text>`;
  }).join("");
  return svg(
    cols * CELL,
    RAIN,
    `<linearGradient id='f' x2='0' y2='1'><stop stop-opacity='0'/><stop offset='.85' stop-opacity='.55'/><stop offset='1'/></linearGradient>` +
      `<g id='r' fill='url(#f)' font-family='Consolas,monospace' font-size='15' style='writing-mode:vertical-rl;text-orientation:upright'>${body}</g><use href='#r' y='-${RAIN}'/>`,
  );
}

const HASH = svg(8, 12, "<path d='M2.5 1v10M5.5 1v10M0.5 4h7M0.5 8h7' stroke='#000'/>");

// ---------- frames ----------

/** A frame of "-", "|" and "+" as a background: `top` and `bottom` say how far inside the edge its
 *  rows lie, the columns stand in the middle of the outermost character. */
function frame(line: string, ground: string, top: number, bottom = top): string {
  const dash = `linear-gradient(90deg, transparent 1px, ${line} 1px 7px, transparent 7px)`;
  const bar = `linear-gradient(transparent 1px, ${line} 1px 14px, transparent 14px)`;
  return (
    `background: ${dash} 0 ${top}px / 8px 1px round no-repeat, ${dash} 0 calc(100% - ${bottom}px) / 8px 1px round no-repeat, ` +
    `${bar} 4px ${top - 7}px / 1px 16px no-repeat repeat, ${bar} calc(100% - 4px) ${top - 7}px / 1px 16px no-repeat repeat, ${ground};`
  );
}

const spinner = film("ascii-spin", ["|", "/", "-", "\\"].map((c) => cssText([`[${c}]`])));
const turner = film("ascii-turn", ["|", "/", "-", "\\"].map((c) => cssText([c])));
const scanner = film(
  "ascii-scan",
  ["=   ", "==  ", " == ", "  ==", "   =", "  ==", " == ", "==  "].map((c) => cssText([`[${c}]`])),
);

export const ASCII_CSS = `--radius: 0;
--bg: hsl(var(--ws-hue) 40% 4%);
--surface: hsl(var(--ws-hue) 40% 6%);
--text: hsl(var(--ws-hue) 60% 80%);
--muted: hsl(var(--ws-hue) 32% 60%);
--border: hsl(var(--ws-hue) 40% 38%);
--accent: hsl(var(--ws-hue) 85% 70%);
--accent-text: hsl(var(--ws-hue) 60% 5%);
--track: hsl(var(--ws-hue) 40% 11%);
font-family: Consolas, "Cascadia Mono", "DejaVu Sans Mono", ui-monospace, monospace;
* { border-radius: 0; }
::selection { background: var(--accent); color: var(--accent-text); }
*::-webkit-scrollbar { width: 10px; height: 10px; }
*::-webkit-scrollbar-track { background: repeating-linear-gradient(transparent 0 6px, var(--border) 6px 7px, transparent 7px 12px) center / 2px 100% no-repeat; }
*::-webkit-scrollbar-thumb { background: repeating-linear-gradient(var(--accent) 0 2px, transparent 2px 4px); }

/* the pages: one size of letters, titles marked by signs, buttons in brackets */
h1, h2, h3 { font-size: 1rem; }
h1::before { content: "# " / ""; color: var(--accent); }
h2::before { content: "## " / ""; color: var(--accent); }
h3::before { content: "### " / ""; color: var(--accent); }
button, input, select, textarea { border-style: dashed; }
input, textarea { caret-color: var(--accent); }
th, td { border-bottom-style: dashed; }
button:not([class]), button.primary { border-color: transparent; background: none; padding-inline: 0.5ch; }
button:not([class])::before, button.primary::before { content: "[ " / ""; white-space: pre; }
button:not([class])::after, button.primary::after { content: " ]" / ""; white-space: pre; }
button.primary { color: var(--accent); font-weight: 700; }
button:not([class]):hover:not(:disabled), button.primary:hover:not(:disabled) { background: var(--accent); color: var(--accent-text); }
input[type="checkbox"], input[type="radio"] { appearance: none; flex: none; width: 3ch; height: 1.3em; margin: 0; padding: 0; border: 0; background: none; font: inherit; line-height: 1.3; color: var(--accent); white-space: pre; }
input[type="checkbox"]::before { content: "[ ]" / ""; }
input[type="checkbox"]:checked::before { content: "[x]" / ""; }
input[type="radio"]::before { content: "( )" / ""; }
input[type="radio"]:checked::before { content: "(*)" / ""; }
.home-entry, .memory-item, .report-card, .talk-assistant, .talk-composer { border-style: dashed; }
.talk-head, .dt-banner, .ws-top, .ws-crumb { border-bottom-style: dashed; }
.ws-side { border-right-style: dashed; }
.chat-window[data-app] { box-shadow: none; }
.talk-user { background: none; color: var(--text); border: 1px dashed var(--accent); }
/* not the lists that go without markers: they have no room for one */
.talk-msg ul:not(.answer-origins, .report-evidence, .check-parts) { list-style-type: "* "; }
summary::marker { content: "+ "; }
details[open] > summary::marker { content: "- "; }
.app-tag { border: 0; padding: 0; }
.app-tag::before, .badge::before { content: "[" / ""; }
.app-tag::after, .badge::after { content: "]" / ""; }
.badge { padding: 0; }
.nav-dot { width: auto; height: auto; border: 0; background: none; color: var(--bad); }
.nav-dot::before { content: "(!)" / ""; }
[aria-current="page"] .nav-dot, .dt-front .nav-dot { color: inherit; }
.home-mark, .open-chats-act { font-size: 0; filter: none; }
.home-mark::before { content: ">" / ""; font-size: 14px; }
.home-mark:has(.home-live)::before { content: "|" / ""; color: var(--ok); animation: ascii-turn 0.6s step-end infinite; }
.home-mark:has(.home-ok)::before { content: "+" / ""; color: var(--ok); }
.home-entry.is-open .home-mark::before { content: "v" / ""; }
.open-chats-act::before { content: "[^]" / ""; font-size: 14px; }
.open-chats-act:last-child::before { content: "[x]" / ""; }
.open-chats-run { width: auto; height: auto; background: none; animation: none; }
.open-chats-run::before { content: "|" / ""; color: var(--accent); animation: ascii-turn 0.6s step-end infinite; }

/* an empty chat: its picture is drawn with characters already (IdleArt.tsx) */
.idle-art[data-cols="120"] {
  font-size: min(var(--art-px, 7px), 1.3cqw);
  width: 120ch;
  height: calc(44 * 1.1em);
}
.idle-art { font-size: 14px; color: var(--accent); opacity: 1; }

/* the desktop: two depths of rain behind the windows */
.dt-stage { background: var(--bg); }
.dt-overlay .dt-stage { background: transparent; }
.dt-stage::before, .dt-stage::after { content: ""; position: absolute; z-index: -1; inset: -${RAIN}px 0 0; pointer-events: none; background: var(--accent); }
.dt-stage::before { opacity: 0.16; mask: ${rain(11, 34, 20)}; animation: ascii-rain 9s steps(${RAIN_ROWS}) infinite; }
.dt-stage::after { opacity: 0.38; mask: ${rain(23, 47, 14)}; animation: ascii-rain 5s steps(${RAIN_ROWS}) infinite; }
@keyframes ascii-rain { to { transform: translateY(${RAIN}px); } }

/* nothing open: the logo and the torus in a box */
.dt-stage > .dt-empty { position: absolute; inset: 0; margin: auto; width: max-content; max-width: 100%; height: max-content; padding: 28px 40px; ${frame("var(--border)", "var(--bg)", 11)} }
.dt-stage > .dt-empty::before { content: ${logo[LOGO_FRAMES - 1]}; white-space: pre; line-height: 1.1; color: var(--accent); animation: ascii-logo 9s step-end infinite; }
.dt-stage > .dt-empty::after { content: ${torus[4]}; order: -1; width: ${TORUS.cols}ch; height: ${TORUS.rows * 1.1}em; white-space: pre; line-height: 1.1; color: var(--text); animation: ascii-torus 4.2s step-end infinite; }

/* windows */
.dt-program { border: 0; padding: 0 9px 14px; ${frame("var(--border)", "var(--bg)", 11, 6)} }
.dt-program.dt-focused { ${frame("var(--accent)", "var(--bg)", 11, 6)} }
.dt-titlebar, .dt-focused .dt-titlebar { min-height: 0; height: 22px; padding: 0 7px; gap: 8px; border: 0; background: none; }
.dt-title { flex: 0 1 auto; padding: 0 1ch; background: var(--bg); color: var(--muted); font-weight: 400; }
.dt-titlebar .dt-icon { display: none; }
.dt-focused .dt-title { background: var(--accent); color: var(--accent-text); animation: ascii-type 0.28s steps(14); }
.dt-lamp { display: inline; width: auto; height: auto; background: var(--bg); color: var(--border); white-space: pre; }
.dt-lamp::before { content: "[    ]" / ""; }
.dt-focused .dt-lamp { color: var(--accent); }
.dt-focused .dt-lamp::before { content: "[ == ]" / ""; animation: ascii-scan 1.4s step-end infinite; }
.dt-titlebar-buttons { margin-left: auto; gap: 0; background: var(--bg); }
.dt-titlebar-buttons button { min-width: 0; height: 22px; padding: 0 1px; border: 0; background: none; color: var(--muted); font-size: 0; filter: none; }
.dt-titlebar-buttons button::before { content: "[>]" / ""; font-size: 14px; }
.dt-titlebar-buttons button::after { content: none; }
.dt-titlebar-buttons .dt-settings::before { content: "[*]" / ""; }
.dt-titlebar-buttons .dt-pin::before { content: "[!]" / ""; }
.dt-titlebar-buttons .dt-minimise::before { content: "[_]" / ""; }
.dt-titlebar-buttons .dt-maximise::before { content: "[^]" / ""; }
.dt-titlebar-buttons .dt-close::before { content: "[x]" / ""; }
.dt-titlebar-buttons button:hover { background: var(--accent); color: var(--accent-text); }
.dt-titlebar-buttons .dt-close:hover { background: var(--bad); }

/* a window is printed line by line, and falls together to one line */
.dt-program { animation: ascii-print var(--dt-ms) steps(18); }
.dt-program.dt-closing { animation: ascii-collapse var(--dt-ms) steps(10) forwards; }
.dt-arriving { animation: ascii-print var(--dt-ms) steps(24); }
.dt-leaving { animation: ascii-collapse var(--dt-ms) steps(10) forwards; }
@keyframes ascii-print { from { clip-path: inset(0 0 100% 0); } to { clip-path: inset(0 0 0 0); } }
@keyframes ascii-collapse { from { clip-path: inset(0 0 0 0); } to { clip-path: inset(50% 0 49% 0); } }
@keyframes ascii-type { from { clip-path: inset(0 100% 0 0); } to { clip-path: inset(0 0 0 0); } }
@keyframes ascii-blink { 50% { opacity: 0; } }

/* the views of a program */
.dt-nav, .dt-program-body > .open-chats { background: none; border-right-style: dashed; }
.dt-program-body > .open-chats { border-top-style: dashed; }
@container program (max-width: 640px) { .dt-nav, .dt-program-body > .open-chats { border-bottom-style: dashed; } }
.dt-nav button { border: 0; padding-left: 0.5ch; }
.dt-nav button::before { content: "  " / ""; white-space: pre; }
.dt-nav button::after, .ws-nav-views button::before, .ws-nav-views button::after { content: none; }
/* the views stand under their application: "button:not([class])" above took their indent */
.ws-nav-views button { padding-left: 2rem; }
.dt-nav button:hover::before { content: "- " / ""; }
.dt-nav button[aria-current="page"] { background: var(--accent); color: var(--accent-text); }
.dt-nav button[aria-current="page"]::before { content: "> " / ""; }

/* the taskbar: numbered like a terminal multiplexer, the numbers are those of Alt+1 to Alt+9 */
.dt-taskbar { min-height: 34px; padding: 8px 8px 0; border: 0; gap: 1ch; counter-reset: program; background: linear-gradient(90deg, transparent 1px, var(--border) 1px 7px, transparent 7px) 0 3px / 8px 1px repeat-x, linear-gradient(90deg, transparent 1px, var(--border) 1px 7px, transparent 7px) 0 6px / 8px 1px repeat-x, var(--bg); }
.dt-overlay .dt-taskbar { background-color: var(--bg); }
.dt-taskbar button { min-height: 0; height: 22px; padding: 0 0.5ch; border: 0; background: none; line-height: 22px; }
.dt-tasks { gap: 0.5ch; }
.dt-task { width: auto; max-width: 13rem; gap: 0; }
.dt-task .dt-icon { display: none; }
.dt-task .dt-label { display: inline; }
.dt-task::before { counter-increment: program; content: counter(program) ":" / ""; }
.dt-task.dt-open::after { content: "+" / ""; }
.dt-task.dt-min::after { content: "-" / ""; }
.dt-task.dt-front::after { content: "*" / ""; }
.dt-task.dt-front, .dt-start.dt-front, .dt-taskbar button:hover { background: var(--accent); color: var(--accent-text); }
.dt-start { color: var(--accent); }
.dt-start::before { content: "[" / ""; }
.dt-start::after { content: "]" / ""; }
.dt-clock::before { content: "[" / ""; }
.dt-clock::after { content: "]" / ""; }

/* lamps and busy marks */
.conn-dot, .conn-lost .conn-dot { width: auto; height: auto; border: 0; background: none; color: var(--ok); }
.conn-dot::before { content: "(*)" / ""; }
.conn-live .conn-dot::before { animation: ascii-beat 2s step-end infinite; }
.conn-lost .conn-dot { color: var(--bad); }
.conn-lost .conn-dot::before { content: "(!)" / ""; animation: ascii-blink 1s step-end infinite; }
@keyframes ascii-beat { 0% { content: "( )" / ""; } 25% { content: "(.)" / ""; } 50% { content: "(o)" / ""; } 75% { content: "(.)" / ""; } }
.activity-dot, .activity-running .activity-dot, .activity-ok .activity-dot, .activity-item.activity-failed .activity-dot { width: auto; height: auto; margin-top: 0; background: none; animation: none; color: var(--muted); }
.activity-dot::before { content: "[ ]" / ""; white-space: pre; }
.activity-ok .activity-dot { color: var(--ok); }
.activity-ok .activity-dot::before { content: "[+]" / ""; }
.activity-item.activity-failed .activity-dot { color: var(--bad); }
.activity-item.activity-failed .activity-dot::before { content: "[!]" / ""; }
.activity-running .activity-dot { color: var(--accent); }
.activity-running .activity-dot::before, .activity.is-live > summary::before { content: "[-]" / ""; animation: ascii-spin 0.6s step-end infinite; }
.activity.is-live > summary::before { width: auto; height: auto; background: none; color: var(--accent); }

/* meters: [####....] */
.usage-track, .activity-progress { height: 12px; background: linear-gradient(90deg, transparent 3px, var(--border) 3px 5px, transparent 5px) 0 9px / 8px 2px repeat-x; }
.chat-now { border-top-style: dashed; }
.chat-now-machine i { width: auto; height: auto; background: none; box-shadow: none; animation: none; font-style: normal; color: var(--ok); }
.chat-now-machine i::before { content: "(*)" / ""; }
.chat-now-machine.is-off i { color: inherit; }
.chat-now-machine.is-off i::before { content: "( )" / ""; }
.chat-now-machine.is-busy i { color: var(--accent); }
.chat-now-machine.is-busy i::before { content: "[-]" / ""; animation: ascii-spin 0.6s step-end infinite; }
.chat-now-bar { height: 12px; border-radius: 0; mask: ${HASH} 0 0 / 8px 12px repeat-x; }
.usage-fill, .activity-progress > span { mask: ${HASH} 0 0 / 8px 12px repeat-x; }

.card { ${frame("var(--border)", "var(--surface)", 6)} border: 0; }
.dt-me-menu { ${frame("var(--border)", "var(--surface)", 6)} border: 0; box-shadow: none; padding: 1.1rem; }
.dt-palette { ${frame("var(--accent)", "var(--surface)", 6)} border: 0; box-shadow: none; padding: 14px 12px; animation: ascii-print 0.16s steps(8); }
.dt-palette input { border-bottom: 1px dashed var(--muted); caret-color: var(--accent); }
.dt-palette li::before { content: "  " / ""; white-space: pre; }
.dt-palette li.dt-pal-current::before { content: "> " / ""; }
@media (max-width: 759px) { .dt-taskbar button, .dt-titlebar-buttons button { height: auto; min-height: 40px; min-width: 40px; } .dt-titlebar { height: auto; min-height: 40px; } .dt-program { background: var(--bg); padding: 0; } }
${spinner}
${turner}
${scanner}
${film("ascii-logo", logo, 0.86)}
${film("ascii-torus", torus)}`;

/** The pages before sign-in (components/ShellPage.tsx): the logo in place of the name, the torus
 *  above it where the window is tall enough. Plain rules beside the theme's sheet, whose keyframes
 *  they use; not part of the theme, so a copy of it does not grow. */
export const ASCII_SHELL_CSS = `.shell-root .shell-mark { display: flex; flex-direction: column; align-items: center; font-size: 0; }
.shell-root .shell-mark::before, .shell-root .shell-mark::after { white-space: pre; font-size: 13px; line-height: 1.1; text-align: left; }
.shell-root .shell-mark::after { content: ${logo[LOGO_FRAMES - 1]}; color: var(--accent); animation: ascii-logo 9s step-end infinite; }
@media (min-height: 760px) { .shell-root .shell-mark::before { content: ${torus[4]}; width: ${TORUS.cols}ch; height: ${TORUS.rows * 1.1}em; color: var(--text); animation: ascii-torus 4.2s step-end infinite; } }
.shell-root .shell-card { animation: ascii-print 0.4s steps(18); }
@media (prefers-reduced-motion: reduce) { .shell-root *, .shell-root *::before, .shell-root *::after { animation: none !important; } }`;

const CLIPPER = '.clipper[data-figure="clipper"]';
const DINO = '.clipper[data-figure="dino"]';
const DRAWN = '.clipper:is([data-figure="clipper"], [data-figure="dino"])';

/** Clipper and the voice page: a second sheet, so that a copy of the theme (which the hub limits like
 *  any custom one) stays within its length. */
const FIGURES = `/* the figures: Clipper's scenes are in asciiClipper.ts, the dino's in asciiDino.ts; a figure of another plug-in keeps its own picture */
${DRAWN} { display: grid; width: 29ch; height: 11em; font: 11px/1.1 Consolas, "Cascadia Mono", "DejaVu Sans Mono", monospace; text-align: left; }
${DRAWN} svg, ${DRAWN} .clipper-prop { display: none; }
${DRAWN}::before, ${DRAWN}::after { display: block; grid-area: 1 / 1; width: 29ch; height: 100%; white-space: pre; }
/* the dino has a row of ground below him; the desert is quieter than he is */
${DINO} { height: 12.1em; }
${DINO}::before { color: var(--wire); }
${DINO}::after { color: var(--muted); }
/* the cigarette: the ember, the paper and the filter have their own colour, the smoke the quiet one */
/* Clipper is drawn finer than the text. His eyes are white and his mouth is lighter than the wire; the ember, the paper and the filter have
   their own colour, and the smoke is grey */
${CLIPPER} { width: 52ch; height: 24em; font-size: 7px; line-height: 1; font-weight: 700; }
${CLIPPER}::before, ${CLIPPER}::after { width: 52ch; color: transparent; background-clip: text; background-repeat: no-repeat; }
${CLIPPER}::before {
  background-image: linear-gradient(#f2f6f0, #f2f6f0), linear-gradient(#f2f6f0, #f2f6f0), linear-gradient(#ffc9a3, #ffc9a3), linear-gradient(var(--wire), var(--wire));
  background-position: 15ch 6em, 23ch 6em, 17ch 10em, 0 0;
  background-size: 6ch 2em, 6ch 2em, 10ch 3em, 100% 100%;
}
${CLIPPER}::after {
  background-image: linear-gradient(#ff7a2f, #ff7a2f), linear-gradient(#f4f1e6, #f4f1e6), linear-gradient(#d9954a, #d9954a), linear-gradient(#c3cbc6, #c3cbc6);
  background-position: calc(var(--cig-col) * 1ch) calc(var(--cig) * 1em), calc((var(--cig-col) + 1) * 1ch) calc(var(--cig) * 1em), calc((var(--cig-col) + 10) * 1ch) calc(var(--cig) * 1em), 0 0;
  background-size: 1ch 1em, 9ch 1em, 5ch 1em, 100% 100%;
}
.clip-burning::after { content: "##########" / ""; display: block; overflow: hidden; width: calc(1ch + 9ch * var(--burn)); color: var(--ok); }
.clipper-ticket { left: auto; right: 0; top: 0; padding: 0 1ch; background: var(--bg); color: var(--text); border: 1px dashed var(--warn); box-shadow: none; transform: none; }
.clipper-line i { width: auto; height: auto; border: 0; font-style: normal; }
.clipper-line i::before { content: "@" / ""; }
/* in the rail of a chat he is a little smaller */
.dt-figure ${CLIPPER} { font-size: 6px; }
.dt-root .dt-figure ${DRAWN}.clipper { display: grid; padding: 0; }
.dt-figure { border-right-style: dashed; background: none; }
/* at a window he sits on the edge of the message box, not over its buttons */
.clipper-talk.is-perch .clipper-talk-figure { bottom: 122px; background: var(--bg); }
.clipper-perch { right: 190px; bottom: 126px; max-height: calc(100% - 136px); }
.clipper-talk.is-column .clipper-column-head { min-height: 130px; padding-left: 190px; }
.clipper-comic, .clipper-pixel-line, .clipper-pixel-line.is-clipper { background: var(--bg); color: var(--text); color-scheme: dark; border: 1px dashed var(--accent); box-shadow: none; }
.clipper-pixel-line.is-me { background: var(--bg); color: var(--accent); border: 1px dashed var(--border); box-shadow: none; }
.clipper-pixel-line.is-failed, .clipper-pixel-line.is-clipper.is-failed { color: var(--bad); }
.clipper-comic::after { content: none; }
.clipper-comic::before { content: "--" / ""; right: -2ch; background: none; width: auto; height: auto; color: var(--accent); }
.clipper-comic { overflow: visible; }
.clipper-mini-ask textarea { background: var(--bg); color: var(--text); border: 1px dashed var(--muted); }
.clipper-mini-ask button { background: var(--bg); color: var(--accent); border: 0; }

/* the voice page: the Talk key in a box, bars of characters beside it */
.voice-talk.primary { ${frame("var(--accent)", "var(--surface)", 8)} color: var(--accent); }
.voice-talk.primary::before, .voice-talk.primary::after { content: none; }
.voice-talk-sign { width: auto; height: auto; background: none; }
.voice-talk-sign::before { content: "(o)" / ""; }
.voice-talk[aria-pressed="true"] .voice-talk-sign::before { content: "[#]" / ""; }
.voice-talk-connecting .voice-talk-sign::before { content: "[|]" / ""; animation: ascii-spin 0.6s step-end infinite; }
.voice-bars i { width: 1ch; background: repeating-linear-gradient(currentColor 0 2px, transparent 2px 4px); }
.voice-transcript { border-top-style: dashed; }
.voice-list button::before, .voice-list button::after { content: none; }
.voice-list button[aria-current="true"] { background: var(--accent); color: var(--accent-text); }
.voice-list button[aria-current="true"] .muted { color: inherit; }`;

/** The further sheets of the theme: what the figures and the voice page share, then the scenes, each
 *  sheet within a style sheet's limit. */
export const ASCII_FIGURE_SHEETS: readonly string[] = [FIGURES, ...clipperCss(CLIPPER, cssText), ...dinoCss(DINO, cssText)];
