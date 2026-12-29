// A theme decides how the desktop is drawn and arranged (docs/THEMES.md): how the programs are
// laid out, where the taskbar stands and what it holds, what the title bar of a program has, how
// things move. It is data, never code; what a theme cannot say in this data, it says in CSS.
//
// The desktop itself (which programs are open, minimised, in front; the views; the keys; the
// palette) is the core in `state.ts` and does not depend on a theme. A theme only arranges what the
// core hands it.
import { ASCII_CSS, ASCII_FIGURE_SHEETS } from "./asciiTheme";
import { tile, type Rect } from "./tiling";

/** How the programs that are shown are laid out. `nest`: splits that nest, with a view that zooms
 *  to a part of them (nest.ts; the desktop places these itself, not with `layoutRects`). */
export type LayoutKind = "tile" | "columns" | "rows" | "focus" | "cascade" | "nest";
export const LAYOUT_KINDS: readonly LayoutKind[] = ["tile", "columns", "rows", "focus", "cascade", "nest"];

/** Where the taskbar stands. `hidden`: not drawn; the palette (Ctrl+K) and the keys still work. */
export type BarPosition = "bottom" | "top" | "left" | "right" | "hidden";
export const BAR_POSITIONS: readonly BarPosition[] = ["bottom", "top", "left", "right", "hidden"];

/** What the taskbar holds, in the order a theme lists it. */
export type BarItem = "start" | "programs" | "clock" | "status" | "me";
export const BAR_ITEMS: readonly BarItem[] = ["start", "programs", "clock", "status", "me"];

/** The buttons of a program's title bar, in the order a theme lists them. */
export type ChromeButton = "minimise" | "maximise" | "close";
export const CHROME_BUTTONS: readonly ChromeButton[] = ["minimise", "maximise", "close"];

export type MotionStyle = "none" | "fade" | "slide" | "flicker" | "zoom";
export const MOTION_STYLES: readonly MotionStyle[] = ["none", "fade", "slide", "flicker", "zoom"];

/** How a Theme v2 shows the programs (D113): `desktop` (windows, taskbar and the layout kinds above),
 *  `single` (one program at a time with a navigation), `dashboard` (a grid of views from several
 *  programs). A version 1 theme is a `desktop` theme. */
export type ThemeEngine = "desktop" | "single" | "dashboard";
export const ENGINES: readonly ThemeEngine[] = ["desktop", "single", "dashboard"];

/** The CSS grid of an engine: one string per row of named cells (`.` an empty cell), and the
 *  track lists of its columns and rows. */
export interface ThemeRegions {
  areas: string[];
  columns?: string;
  rows?: string;
}

/** The registered views (D105) placed in the regions, per program key (`*`: every program, and the
 *  one grid of the dashboard); each view is `<plug-in>:<view id>`. */
export type PlacedViews = Record<string, Record<string, string[]>>;

export interface ThemeManifest {
  /** Stable key; stored in the person's preferences. */
  key: string;
  /** What the person sees in the list of themes (a built-in theme is translated by its key). */
  name: string;
  /** A built-in theme whose style sheet this one starts from (`dt-look-<base>`). */
  base?: "terminal" | "leitstand" | "schreibtisch";
  layout: { kind: LayoutKind };
  bar: { position: BarPosition; items: BarItem[] };
  chrome: { buttons: ChromeButton[]; titlebar: "top" | "hidden" };
  /** `style`: a window opens; `close`: it closes or is minimised; `overlay`: the overlay of the
   *  desktop client comes and goes. `ms` is the length of each. */
  motion: { style: MotionStyle; ms: number; close?: MotionStyle; overlay?: MotionStyle };
  /** Extra style sheet of this theme (custom themes; checked by `safeCss`). */
  css?: string;
  /** Its pictures in the gallery (#42), the hub's addresses of images of the theme; the hub adds
   *  them when it serves a theme, they are no field of the theme itself. */
  previews?: Partial<Record<"wide" | "narrow" | "overlay", string>>;
  /** 2 for a Theme v2 document (D113); left out it is version 1, which has none of the fields below. */
  version?: 2;
  engine?: ThemeEngine;
  regions?: ThemeRegions;
  views?: PlacedViews;
  /** Images of the theme by reference to hub files (`asset:<id>`, D114). */
  assets?: string[];
}

/** The engine a theme draws with (a version 1 theme: the desktop). */
export function themeEngine(theme: Pick<ThemeManifest, "engine">): ThemeEngine {
  return theme.engine ?? "desktop";
}

/** The names of a theme's regions, in the order they first appear in its grid. */
export function regionNames(theme: Pick<ThemeManifest, "regions">): string[] {
  const names = (theme.regions?.areas ?? []).flatMap((row) => row.trim().split(/\s+/));
  return [...new Set(names.filter((n) => n !== "." && n !== ""))];
}

/** The views a theme places in a region for a program: the program's own, else those for every
 *  program (`*`). */
export function placedViews(theme: Pick<ThemeManifest, "views">, program: string, region: string): string[] {
  return theme.views?.[program]?.[region] ?? theme.views?.["*"]?.[region] ?? [];
}

/** How the `single` engine lets the person move between programs (#40). It comes from where the
 *  theme puts its bar, so it needs no field of its own: `left`/`right` a sidebar, `top`/`bottom` a
 *  row of tabs, `hidden` only the palette (a search line above the program, and Ctrl+K). */
type SingleNav = "sidebar" | "tabs" | "palette";

export function singleNav(theme: Pick<ThemeManifest, "bar">): SingleNav {
  const at = theme.bar.position;
  return at === "left" || at === "right" ? "sidebar" : at === "hidden" ? "palette" : "tabs";
}

const SINGLE_CHROME = new WeakMap<ThemeManifest["chrome"], ThemeManifest["chrome"]>();

/** The title bar of the `single` engine's program: the theme's, without window buttons. The same
 *  object for the same theme, so the program is not drawn again for it. */
export function singleChrome(chrome: ThemeManifest["chrome"]): ThemeManifest["chrome"] {
  let own = SINGLE_CHROME.get(chrome);
  if (!own) {
    own = { ...chrome, buttons: [] };
    SINGLE_CHROME.set(chrome, own);
  }
  return own;
}

const STANDARD_BAR: BarItem[] = ["start", "programs", "status", "me"];
const STANDARD_CHROME: ThemeManifest["chrome"] = {
  buttons: ["minimise", "maximise", "close"],
  titlebar: "top",
};

/** The built-in style sheets a theme can start from (`base`): `desktop.css`, `leitstand.css` and
 *  `schreibtisch.css`. */
export const BASES: readonly NonNullable<ThemeManifest["base"]>[] = ["terminal", "leitstand", "schreibtisch"];

/** Terminal Nest (#16): the terminal in panes, like a terminal multiplexer. Its own look is a style
 *  sheet like a custom theme's, within the same limits (`cssProblems`): one thin title line per
 *  program, the taskbar as one line at the top, crisp one-pixel borders between the panes. The fill
 *  of the pane in front is its hue at 68 % lightness: dark text on it stays at 4.5:1 for every hue
 *  (at 60 % the blues and purples, Research among them, fell to 3.2:1; contrast.test.ts). On a
 *  narrow screen (below NARROW_PX) the title line, the taskbar and their buttons keep the 40 px of
 *  touch.css, which the thin lines would otherwise beat. */
const TERMINAL_NEST_CSS = `--radius: 0;
font-family: ui-monospace, "JetBrains Mono", "SFMono-Regular", "DejaVu Sans Mono", Consolas, monospace;
.dt-stage { background: var(--border); }
.dt-overlay .dt-stage { background: transparent; }
.dt-program { border: 0; box-shadow: none; outline: 1px solid var(--border); outline-offset: -1px; }
.dt-program.dt-focused { outline-color: hsl(var(--pg-hue) 70% 68%); z-index: 1; }
.dt-titlebar { min-height: 0; height: 1.35rem; padding: 0 0 0 0.6ch; gap: 1ch; font-size: 0.8rem; background: var(--bg); border-bottom: 1px solid var(--border); }
.dt-focused .dt-titlebar { background: hsl(var(--pg-hue) 70% 68%); color: var(--accent-text); }
.dt-focused .dt-title, .dt-focused .dt-code { color: var(--accent-text); }
.dt-title { font-weight: 400; }
.dt-lamp, .dt-titlebar .dt-icon { display: none; }
.dt-titlebar-buttons button { min-width: 2.2ch; height: 1.35rem; padding: 0 0.4ch; border: 0; background: transparent; color: inherit; font-size: 0.8rem; }
.dt-titlebar-buttons button:hover { background: var(--track); color: var(--text); }
.dt-taskbar { min-height: 0; height: 1.6rem; padding: 0; gap: 0; border-top: 0; border-bottom: 1px solid var(--border); font-size: 0.8rem; }
.dt-taskbar button { min-height: 0; height: 1.6rem; border: 0; border-radius: 0; padding: 0 1ch; }
.dt-task { width: auto; max-width: 14rem; border-bottom: 0; }
.dt-task.dt-front, .dt-task.dt-front .dt-icon { background: hsl(var(--pg-hue) 70% 68%); color: var(--accent-text); }
.dt-start { background: var(--accent); color: var(--accent-text); }
.dt-clock { padding-block: 0; }
.dt-program.dt-scaled .dt-titlebar { font-style: italic; }
@media (prefers-reduced-motion: reduce) { .dt-program { animation: none; } }
@media (max-width: 759px) { .dt-titlebar, .dt-taskbar, .dt-taskbar button, .dt-titlebar-buttons button { height: auto; min-height: 40px; } .dt-taskbar button, .dt-titlebar-buttons button { min-width: 40px; } }`;

/** The themes that come with the web build: the first three are the style sheets above; the rest
 *  is data like any other theme's. */
export const BUILTIN_THEMES: readonly ThemeManifest[] = [
  {
    key: "terminal",
    name: "Terminal",
    base: "terminal",
    layout: { kind: "tile" },
    bar: { position: "bottom", items: STANDARD_BAR },
    chrome: STANDARD_CHROME,
    motion: { style: "none", ms: 0 },
  },
  {
    key: "leitstand",
    name: "Leitstand",
    base: "leitstand",
    layout: { kind: "tile" },
    bar: {
      position: "bottom",
      items: ["start", "programs", "clock", "status", "me"],
    },
    chrome: STANDARD_CHROME,
    // the control room powers its displays up in its own style sheet (dt-power)
    motion: { style: "none", ms: 0 },
  },
  {
    key: "schreibtisch",
    name: "Schreibtisch",
    base: "schreibtisch",
    layout: { kind: "tile" },
    bar: { position: "bottom", items: STANDARD_BAR },
    chrome: STANDARD_CHROME,
    motion: { style: "fade", ms: 120 },
  },
  {
    key: "terminal-nest",
    name: "Terminal Nest",
    base: "terminal",
    layout: { kind: "nest" },
    bar: { position: "top", items: ["start", "programs", "clock", "status", "me"] },
    chrome: { buttons: ["minimise", "close"], titlebar: "top" },
    motion: { style: "zoom", ms: 140, close: "fade" },
    css: TERMINAL_NEST_CSS,
  },
  {
    // the dashboard engine (D113, #41): the inbox, a chat, the running work and the machines at
    // one glance; a region shows only what the person may open (no machines for someone who is not
    // an admin: a new research there instead), and the ↗ of a pane opens its program over the grid
    key: "dashboard",
    name: "Dashboard",
    base: "terminal",
    version: 2,
    engine: "dashboard",
    regions: {
      areas: ["inbox chat", "work machines"],
      columns: "minmax(18rem, 2fr) 3fr",
      rows: "repeat(2, minmax(0, 1fr))",
    },
    views: {
      "*": {
        inbox: ["chat:page.home"],
        chat: ["chat:page.chat"],
        work: ["project:page.project"],
        machines: ["admin:page.overview", "project:page.research"],
      },
    },
    layout: { kind: "tile" },
    bar: { position: "bottom", items: ["start", "programs", "clock", "status", "me"] },
    chrome: STANDARD_CHROME,
    motion: { style: "fade", ms: 120 },
  },
  {
    // the `single` engine (#40): one program at a time, the programs in a sidebar, like a classic
    // web app; the title bar keeps only the program's name and its settings
    key: "terminal-single",
    name: "Terminal Single",
    version: 2,
    engine: "single",
    base: "terminal",
    layout: { kind: "tile" },
    bar: { position: "left", items: ["start", "programs", "status", "me"] },
    chrome: { buttons: [], titlebar: "top" },
    motion: { style: "fade", ms: 100 },
  },
  {
    // an old text terminal, drawn with ASCII characters only (asciiTheme.ts); its opening and
    // closing are in its own sheet, `close` and `overlay` there too (leaveMs waits for them)
    key: "ascii",
    name: "ASCII",
    base: "terminal",
    layout: { kind: "tile" },
    bar: { position: "bottom", items: ["start", "programs", "clock", "status", "me"] },
    chrome: STANDARD_CHROME,
    motion: { style: "none", ms: 260 },
    css: ASCII_CSS,
  },
];

const DEFAULT_THEME_KEY = "terminal";
const BUILTIN_BY_KEY = new Map(BUILTIN_THEMES.map((t) => [t.key, t]));
const FALLBACK = BUILTIN_BY_KEY.get(DEFAULT_THEME_KEY)!;

/** Further sheets of a built-in theme, for what does not belong to a copy of it: how it draws the
 *  assistant figures. Each is held to the same rules as a theme's own (`safeCss`). */
const FIGURE_SHEETS = new Map([["ascii", ASCII_FIGURE_SHEETS]]);

/** The parts a theme's bar shows. The name menu is always among them (at the end when the theme
 *  leaves it out): it is the only way to language, look, hue and sign-out. */
export function barItems(theme: Pick<ThemeManifest, "bar">): BarItem[] {
  const items = theme.bar.items;
  return items.includes("me") ? items : [...items, "me"];
}

export function isBuiltin(key: string): boolean {
  return BUILTIN_BY_KEY.has(key);
}

/** The theme to draw with: a custom one of this key, else a built-in one, else the terminal. */
export function resolveTheme(key: string | null | undefined, custom: readonly ThemeManifest[] = []): ThemeManifest {
  return custom.find((t) => t.key === key) ?? BUILTIN_BY_KEY.get(key ?? "") ?? FALLBACK;
}

/** The themes a person can choose from: the built-in ones, then the custom ones. */
export function allThemes(custom: readonly ThemeManifest[] = []): ThemeManifest[] {
  const own = custom.filter((t) => !isBuiltin(t.key));
  return [...BUILTIN_THEMES, ...own];
}

// ---------- layout engines ----------

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

/** Where each of `n` shown programs stands, as fractions of the stage. The last one is in front for
 *  `cascade` (the others lie under it); all other engines keep the programs apart. `nest` keeps a
 *  tree of its own (nest.ts); asked here, it tiles. */
export function layoutRects(kind: LayoutKind, n: number): Rect[] {
  if (n <= 0) return [];
  switch (kind) {
    case "columns":
      return Array.from({ length: n }, (_, i) => ({
        x: i / n,
        y: 0,
        w: 1 / n,
        h: 1,
      }));
    case "rows":
      return Array.from({ length: n }, (_, i) => ({
        x: 0,
        y: i / n,
        w: 1,
        h: 1 / n,
      }));
    case "focus": {
      if (n === 1) return [{ x: 0, y: 0, w: 1, h: 1 }];
      const side = n - 1;
      return [
        { x: 0, y: 0, w: 0.64, h: 1 },
        ...Array.from({ length: side }, (_, i) => ({
          x: 0.64,
          y: i / side,
          w: 0.36,
          h: 1 / side,
        })),
      ];
    }
    case "cascade": {
      if (n === 1) return [{ x: 0, y: 0, w: 1, h: 1 }];
      const step = clamp(0.3 / (n - 1), 0.03, 0.08);
      const size = 1 - step * (n - 1);
      return Array.from({ length: n }, (_, i) => ({
        x: i * step,
        y: i * step,
        w: size,
        h: size,
      }));
    }
    case "tile":
    case "nest":
    default:
      return tile(n);
  }
}

// ---------- checking a manifest ----------

const KEY = /^[a-z][a-z0-9-]{0,39}$/;

/** What is wrong with a theme document, or an empty list. A theme the hub stores passes this; the
 *  web build checks it again before it draws one. */
export function themeProblems(value: unknown): string[] {
  const out: string[] = [];
  if (typeof value !== "object" || value === null) return ["the theme must be an object"];
  const m = value as Record<string, unknown>;
  if (typeof m.key !== "string" || !KEY.test(m.key)) out.push("key: lower case letters, digits, '-'");
  if (typeof m.name !== "string" || m.name.trim() === "" || m.name.length > 60) out.push("name: 1 to 60 characters");
  if (m.base !== undefined && !BASES.includes(m.base as NonNullable<ThemeManifest["base"]>))
    out.push(`base: one of ${BASES.join(", ")}`);
  const layout = m.layout as { kind?: unknown } | undefined;
  if (!layout || !LAYOUT_KINDS.includes(layout.kind as LayoutKind))
    out.push(`layout.kind: one of ${LAYOUT_KINDS.join(", ")}`);
  const bar = m.bar as { position?: unknown; items?: unknown } | undefined;
  if (!bar || !BAR_POSITIONS.includes(bar.position as BarPosition))
    out.push(`bar.position: one of ${BAR_POSITIONS.join(", ")}`);
  if (
    !bar ||
    !Array.isArray(bar.items) ||
    bar.items.some((i) => !BAR_ITEMS.includes(i as BarItem)) ||
    new Set(bar.items).size !== bar.items.length
  )
    out.push(`bar.items: a list without repeats of ${BAR_ITEMS.join(", ")}`);
  const chrome = m.chrome as { buttons?: unknown; titlebar?: unknown } | undefined;
  if (
    !chrome ||
    !Array.isArray(chrome.buttons) ||
    chrome.buttons.some((b) => !CHROME_BUTTONS.includes(b as ChromeButton)) ||
    new Set(chrome.buttons).size !== chrome.buttons.length
  )
    out.push(`chrome.buttons: a list without repeats of ${CHROME_BUTTONS.join(", ")}`);
  if (!chrome || (chrome.titlebar !== "top" && chrome.titlebar !== "hidden"))
    out.push("chrome.titlebar: top or hidden");
  const motion = m.motion as { style?: unknown; ms?: unknown; close?: unknown; overlay?: unknown } | undefined;
  if (!motion || !MOTION_STYLES.includes(motion.style as MotionStyle))
    out.push(`motion.style: one of ${MOTION_STYLES.join(", ")}`);
  for (const part of ["close", "overlay"] as const) {
    if (motion?.[part] !== undefined && !MOTION_STYLES.includes(motion[part] as MotionStyle))
      out.push(`motion.${part}: one of ${MOTION_STYLES.join(", ")}`);
  }
  if (!motion || typeof motion.ms !== "number" || motion.ms < 0 || motion.ms > 2000) out.push("motion.ms: 0 to 2000");
  if (m.css !== undefined) {
    if (typeof m.css !== "string") out.push("css: text");
    else out.push(...cssProblems(m.css));
  }
  out.push(...v2Problems(m));
  return out;
}

const AREA_ROW = /^ *(\.|[a-z][a-z0-9-]{0,23})( +(\.|[a-z][a-z0-9-]{0,23}))* *$/;
const TRACKS = /^[a-z0-9.%(), +*-]+$/;
const TRACK_FUNCTIONS = new Set(["minmax", "repeat", "fit-content", "calc"]);
const VIEW_REF = /^[a-z][a-z0-9-]{1,39}:[a-z][a-z0-9.-]{1,59}$/;
const PROGRAM_KEY = /^(\*|[a-z][a-z0-9-]{1,39})$/;
const REGION = /^[a-z][a-z0-9-]{0,23}$/;
const ASSET_REF = /^asset:[A-Za-z0-9_-]{1,64}$/;

/** What keeps `grid-template-areas` from being a grid: rows of different length, or a name whose
 *  cells are no rectangle. The same as the hub's `grid_problems`. */
export function gridProblems(areas: readonly string[]): string[] {
  const rows = areas.map((r) => r.trim().split(/\s+/));
  if (new Set(rows.map((r) => r.length)).size > 1) return ["regions.areas: every row needs the same number of cells"];
  const cells = new Map<string, [number, number][]>();
  rows.forEach((row, y) =>
    row.forEach((name, x) => {
      if (name !== ".") cells.set(name, [...(cells.get(name) ?? []), [y, x]]);
    }),
  );
  const out: string[] = [];
  for (const [name, at] of cells) {
    const ys = at.map((c) => c[0]);
    const xs = at.map((c) => c[1]);
    const box = (Math.max(...ys) - Math.min(...ys) + 1) * (Math.max(...xs) - Math.min(...xs) + 1);
    if (box !== at.length) out.push(`regions.areas: '${name}' is not a rectangle`);
  }
  return out;
}

/** The version 2 fields (D113), checked as the hub checks them, except whether a placed view is
 *  registered (the hub refuses an unknown one when the theme is saved; an engine skips a view it
 *  cannot find). */
function v2Problems(m: Record<string, unknown>): string[] {
  const out: string[] = [];
  const v2 = ["engine", "regions", "views", "assets"].filter((f) => m[f] !== undefined);
  if (m.version === undefined) {
    if (v2.length > 0) out.push(`${v2.join(", ")}: only in a theme of version 2`);
    return out;
  }
  if (m.version !== 2) out.push("version: 2 or left out");
  if (!ENGINES.includes(m.engine as ThemeEngine)) out.push(`engine: one of ${ENGINES.join(", ")}`);
  let names = new Set<string>();
  if (m.regions !== undefined) {
    const r = m.regions as { areas?: unknown; columns?: unknown; rows?: unknown } | null;
    const areas = r?.areas;
    if (
      !Array.isArray(areas) ||
      areas.length < 1 ||
      areas.length > 12 ||
      areas.some((a) => typeof a !== "string" || a.length > 240 || !AREA_ROW.test(a))
    )
      out.push("regions.areas: 1 to 12 rows of cell names");
    else {
      out.push(...gridProblems(areas as string[]));
      names = new Set(regionNames({ regions: { areas: areas as string[] } }));
    }
    for (const field of ["columns", "rows"] as const) {
      const v = r?.[field];
      if (v === undefined) continue;
      if (typeof v !== "string" || v.length > 200 || !TRACKS.test(v)) out.push(`regions.${field}: a CSS track list`);
      else
        for (const fn of v.matchAll(/([a-z-]*)\(/g))
          if (!TRACK_FUNCTIONS.has(fn[1] ?? "")) out.push(`regions.${field}: ${fn[1] || "("}() is not allowed`);
    }
  }
  if (m.views !== undefined) {
    const views = m.views as Record<string, unknown> | null;
    if (typeof views !== "object" || views === null || Array.isArray(views)) out.push("views: an object");
    else {
      // the schema's limits (maxProperties), as the hub refuses them
      if (Object.keys(views).length > 50) out.push("views: at most 50 programs");
      for (const [program, placed] of Object.entries(views)) {
        if (!PROGRAM_KEY.test(program)) out.push(`views.${program}: a program key or *`);
        if (typeof placed !== "object" || placed === null || Array.isArray(placed)) {
          out.push(`views.${program}: an object of regions`);
          continue;
        }
        if (Object.keys(placed).length > 24) out.push(`views.${program}: at most 24 regions`);
        for (const [region, refs] of Object.entries(placed as Record<string, unknown>)) {
          if (!REGION.test(region) || !names.has(region))
            out.push(`views.${program}.${region}: the theme has no region '${region}'`);
          if (
            !Array.isArray(refs) ||
            refs.length < 1 ||
            refs.length > 8 ||
            new Set(refs).size !== refs.length ||
            refs.some((v) => typeof v !== "string" || !VIEW_REF.test(v))
          )
            out.push(`views.${program}.${region}: 1 to 8 views as <plug-in>:<view id>`);
        }
      }
    }
  }
  if (m.assets !== undefined) {
    const a = m.assets;
    if (
      !Array.isArray(a) ||
      a.length > 64 ||
      new Set(a).size !== a.length ||
      a.some((x) => typeof x !== "string" || !ASSET_REF.test(x))
    )
      out.push("assets: references asset:<id> to files of the hub");
  }
  return out;
}

/** The patterns of the version 2 fields, for the test that compares them with the hub's schema. */
export const V2_PATTERNS = {
  areaRow: AREA_ROW.source,
  tracks: TRACKS.source,
  viewRef: VIEW_REF.source,
  programKey: PROGRAM_KEY.source,
  region: REGION.source,
  assetRef: ASSET_REF.source,
} as const;

const MAX_CSS = 40_000;

const HEX = /[0-9a-fA-F]/;

/** The character a CSS escape at `css[i] === "\\"` stands for and where the text goes on (CSS
 *  Syntax 4.3.7: up to six hex digits and one white space after them, else the character). */
function cssEscape(css: string, i: number): [string, number] {
  const j = i + 1;
  if (j >= css.length) return ["�", j];
  if (HEX.test(css[j] ?? "")) {
    let k = j;
    while (k < css.length && k - j < 6 && HEX.test(css[k] ?? "")) k += 1;
    const code = parseInt(css.slice(j, k), 16);
    if (css.startsWith("\r\n", k)) k += 2;
    else if (k < css.length && " \t\n\r\f".includes(css[k] ?? "")) k += 1;
    if (code === 0 || (code >= 0xd800 && code <= 0xdfff) || code > 0x10ffff) return ["�", k];
    return [String.fromCodePoint(code), k];
  }
  return [css.slice(j, j + 1), j + 1];
}

/** Whether a character continues a CSS name (ident, number unit, hash, at-keyword). */
function nameChar(ch: string): boolean {
  return /^[A-Za-z0-9_-]$/.test(ch) || (ch.codePointAt(0) ?? 0) >= 0x80;
}

/** `cssPlain`, whether an unquoted `url(` holds a quote, a `(` or a `/*`, and whether the braces
 *  pair up. The browser reads an
 *  unquoted `url(…)` as one token up to `)`: inside it `/*` starts no comment and a quote no string
 *  (a quote or `(` makes it a bad url that runs to `)`). Read any other way, a comment or string
 *  seen there would hide what follows from the checks, so such a sheet is refused instead of
 *  guessed at.
 *
 *  `unbalanced`: a `}` that closes nothing, a `{` that is never closed, or a comment that is never
 *  closed, counted as the browser tokenizes (not inside strings, comments, unquoted `url(…)` or
 *  escapes). A theme's rules are nested in its root (`safeCss`); only a sheet whose blocks close
 *  where they open stays inside it. The same as the hub's `_css_read` (ui/themes.py). */
function cssRead(css: string): {
  flat: string;
  badUrl: boolean;
  unbalanced: boolean;
  /** where each counted `{` (by its index in `css`) is closed */
  closes: Map<number, number>;
  /** the indices of `css` read as plain code: not in a string, comment, url or escape */
  code: Set<number>;
} {
  const out: string[] = [];
  const closes = new Map<number, number>();
  const code = new Set<number>();
  const opens: number[] = [];
  let i = 0;
  let quote = "";
  // "" outside, "pending" after url( and white space, "open" inside an unquoted url
  let url: "" | "pending" | "open" = "";
  let badUrl = false;
  let depth = 0;
  let unbalanced = false;
  const n = css.length;
  while (i < n) {
    const c = css[i] ?? "";
    if (c === "\\") {
      if (i + 1 < n && "\n\r\f".includes(css[i + 1] ?? "")) {
        // inside a string the pair continues the line; outside one the backslash is a lone
        // delimiter and the line break stays
        if (quote) i += css.startsWith("\r\n", i + 1) ? 3 : 2;
        else {
          out.push(c);
          i += 1;
          if (url) url = "open";
        }
        continue;
      }
      const [ch, next] = cssEscape(css, i);
      // an escaped quote is a name character, never the start or end of a string
      out.push(ch === '"' || ch === "'" ? "\uFFFD" : ch);
      i = next;
      if (url) url = "open";
      continue;
    }
    if (quote) {
      if (c === quote || "\n\r\f".includes(c)) quote = ""; // an unescaped line break ends a (bad) string
      out.push(c);
      i += 1;
      continue;
    }
    if (url) {
      if (c === ")") url = "";
      else if ((c === '"' || c === "'") && url === "pending") {
        url = ""; // url("…"): an ordinary string follows
        continue;
      } else if (c === '"' || c === "'" || c === "(" || css.startsWith("/*", i)) badUrl = true;
      else if (!" \t\n\r\f".includes(c)) url = "open";
      out.push(c);
      i += 1;
      continue;
    }
    if (c === '"' || c === "'") {
      quote = c;
      out.push(c);
      i += 1;
      continue;
    }
    if (css.startsWith("/*", i)) {
      const end = css.indexOf("*/", i + 2);
      if (end < 0) unbalanced = true;
      i = end < 0 ? n : end + 2;
      out.push(" ");
      continue;
    }
    if (c === "(" && out.slice(-3).join("").toLowerCase() === "url") {
      if (out.length < 4 || !nameChar(out[out.length - 4] ?? "")) url = "pending";
    }
    if (c === "{") {
      depth += 1;
      opens.push(i);
    } else if (c === "}") {
      depth -= 1;
      if (depth < 0) unbalanced = true;
      const open = opens.pop();
      if (open !== undefined) closes.set(open, i);
    }
    code.add(i);
    out.push(c);
    i += 1;
  }
  return { flat: out.join(""), badUrl, unbalanced: unbalanced || depth !== 0, closes, code };
}

/** The style sheet as the browser reads it: comments out, escapes decoded, in one pass that knows
 *  strings (a `/*` inside a string starts no comment, an escaped `\/*` none either) and unquoted
 *  `url(…)` (`cssRead`). The checks look at this, so neither an escape nor a comment can hide a
 *  name from them. An escaped quote reads as U+FFFD. The same as the hub's `_css_read(css)[0]`. */
export function cssPlain(css: string): string {
  return cssRead(css).flat;
}

/** Functions that load what a string or URL names (`image-set("…")` needs no `url()`). */
// Not after a name character (ASCII letter, digit, "_", "-" or anything from U+0080): there the
// browser reads one longer name, not this function. The same as the hub's `_AFTER_NAME`.
const LOADING_FUNCTIONS =
  /(?<![0-9A-Za-z_\u0080-\u{10FFFF}-])(?:-webkit-)?(?:image-set|image|cross-fade|src|element)\(/iu;
const DATA_IMAGE = /^data:image\/(png|jpeg|gif|webp|svg\+xml)[;,]/i;
/** An image of the theme (D114): `asset:<id>` or the hub's address of it, and nothing after it. The
 *  same as the hub's `_ASSET_URL`. */
const ASSET_URL = /^\s*(['"]?)(?:asset:|\/api\/ui\/assets\/)[0-9a-f]{32}\1\s*\)/;

/** Why a style sheet may not be used. A theme's CSS can restyle everything it can reach, but it
 *  cannot load anything, run anything or hide from the check (it looks at the sheet as the browser
 *  reads it, `cssPlain`): no `@import`, no `url(` to anywhere but an inline `data:` image, no
 *  `image-set(`/`image(`/`cross-fade(`/`src(`/`element(`, no `expression(`, `javascript:`,
 *  `behavior`, `-moz-binding`; and its braces and comments must close (`cssRead`). */
export function cssProblems(css: string): string[] {
  const out: string[] = [];
  if (css.length > MAX_CSS) out.push(`css: at most ${MAX_CSS} characters`);
  const { flat, badUrl, unbalanced } = cssRead(css);
  if (unbalanced) out.push("css: every { needs its } and every comment its end");
  if (/@import/i.test(flat)) out.push("css: @import is not allowed");
  if (/@charset|@namespace/i.test(flat)) out.push("css: @charset and @namespace are not allowed");
  for (const m of flat.matchAll(/(?<![0-9A-Za-z_\u0080-\u{10FFFF}-])url\(/giu)) {
    const after = flat.slice((m.index ?? 0) + m[0].length);
    if (!badUrl && ASSET_URL.test(after)) continue;
    const start = /^\s*(['"]?)\s*(data:[^'")\s]*)/i.exec(after);
    if (badUrl || !start || !DATA_IMAGE.test(start[2] ?? "")) {
      out.push("css: url() may only hold an inline data:image or an asset:<id>");
      break;
    }
  }
  if (LOADING_FUNCTIONS.test(flat))
    out.push("css: image-set(), image(), cross-fade(), src() and element() are not allowed");
  if (/expression\s*\(|javascript:|behavior\s*:|-moz-binding|<\/?\s*style|<\s*script/i.test(flat))
    out.push("css: script-like constructs are not allowed");
  return out;
}

/** Takes the `@keyframes` blocks out of a style sheet (they cannot be nested in a rule): returns
 *  them and what is left. The keyframes go on the page outside the theme's root, so each must be
 *  exactly one `@keyframes <name> { … }` as the browser reads it: found where the browser reads
 *  code (`cssRead`: not in a string, comment, url or escape), a plain name before the block, and
 *  the block cut at its own `}`. `broken`: a `@keyframes` that cannot be taken out like that; the
 *  sheet must not be used. */
export function splitKeyframes(css: string): {
  keyframes: string;
  rest: string;
  broken: boolean;
} {
  const { closes, code } = cssRead(css);
  let keyframes = "";
  let rest = "";
  let broken = false;
  let i = 0; // where the rest goes on
  const start = /@(-webkit-)?keyframes\b/gi;
  for (;;) {
    const m = start.exec(css);
    if (!m) break;
    if (!code.has(m.index)) continue;
    // a `;` or anything else before the `{` would end the rule there and leave what follows on
    // the page outside the theme's root
    const after = m.index + m[0].length;
    const name = /^[ \t\n\r\f]+(?:[A-Za-z0-9_-]+|"[^"\\\n\r\f]*"|'[^'\\\n\r\f]*')[ \t\n\r\f]*\{/;
    const prelude = name.exec(css.slice(after));
    const close = prelude ? closes.get(after + prelude[0].length - 1) : undefined;
    if (close === undefined) {
      broken = true;
      break;
    }
    // a space where the block stood: the parts around it must not join into one name (`ur` + `l(`)
    rest += css.slice(i, m.index) + " ";
    keyframes += css.slice(m.index, close + 1) + "\n";
    i = close + 1;
    start.lastIndex = i;
  }
  return { keyframes, rest: rest + css.slice(i), broken };
}

/** How long a window (`close`) or the overlay (`overlay`) waits for its leaving animation before it
 *  goes: the theme's length when the theme animates it (a preset, or its own rule for
 *  `.dt-closing` / `.dt-leaving`), nothing when it does not or the person asked their system for
 *  less motion. */
export function leaveMs(theme: ThemeManifest, part: "close" | "overlay", reduced: boolean): number {
  if (reduced) return 0;
  const preset = theme.motion[part] ?? "none";
  const own = (theme.css ?? "").includes(part === "close" ? "dt-closing" : "dt-leaving");
  return preset !== "none" || own ? Math.min(Math.max(theme.motion.ms, 0), 2000) : 0;
}

/** Classes that stand on the root element itself (where the bar is, the base look, solo, overlay). */
const ROOT_MODIFIER = /(^|[{};,]\s*)\.(dt-(?:bar-[a-z]+|look-[a-z0-9-]+|solo|overlay|arriving|leaving|gone))(?![\w-])/gm;

/** A theme's selectors as they are meant inside the nesting under its root. The root element
 *  carries `.dt-root`, `.dt-theme-<key>` and its modifiers itself, so nested they would ask for a
 *  descendant of the root and match nothing; written by a model or a person they mean the root
 *  (live 2026-11-15: the variables stood in `.dt-theme-<key> { … }` and the desktop's background in
 *  `.dt-root { … }`, none of it was drawn). `:root` means the root too. */
export function rootSelectors(css: string, key: string): string {
  const own = new RegExp(`\\.dt-theme-${key.replace(/[^a-z0-9-]/g, "")}(?![\\w-])`, "g");
  return css
    .replace(/:root\b/g, "&")
    .replace(own, "&")
    .replace(/\.dt-root(?![\w-])/g, "&")
    .replace(ROOT_MODIFIER, "$1&.$2");
}

/** The CSS of a theme as it is put on the page, or "" when it is not safe. Every rule is limited to
 *  the root of the theme by CSS nesting, so a theme cannot restyle the login page or anything
 *  outside the desktop; its declarations apply to that root itself (the place for colours and sizes
 *  as variables). `@keyframes` stand outside, as they must.
 *
 *  The root selector weighs as much as an id (`:is(.dt-root, #dt-theme)`): a theme rule then wins
 *  over the rule of its base look for the same part, whatever selector the base used (the desk's
 *  `.dt-look-schreibtisch .dt-focused .dt-titlebar` beat a theme's `.dt-titlebar` before, and the
 *  theme could not know). The order among the theme's own rules stays as written. */
export function safeCss(theme: ThemeManifest): string {
  const own = nestedCss(theme);
  const figures = BUILTIN_BY_KEY.get(theme.key) === theme ? (FIGURE_SHEETS.get(theme.key) ?? []) : [];
  return own && [own, ...figures.map((css) => nestedCss({ key: theme.key, css }))].join("\n");
}

function nestedCss(theme: Pick<ThemeManifest, "key" | "css">): string {
  if (!theme.css || cssProblems(theme.css).length > 0) return "";
  const { keyframes, rest, broken } = splitKeyframes(theme.css);
  // each part on its own must close what it opens: the cut between them must not leave a block
  // of the keyframes open across the root's nesting, or a `}` of the rest closing it
  if (broken || cssRead(keyframes).unbalanced || cssRead(rest).unbalanced) return "";
  const out = `${keyframes}.dt-theme-${theme.key}:is(.dt-root, #dt-theme) {\n${rootSelectors(rest, theme.key)}\n}`;
  // what goes on the page is checked again: moving the keyframes out must not make a name
  return cssProblems(out).some((p) => !p.startsWith("css: at most")) ? "" : out;
}

/** The `dt-` classes the desktop really draws (the markup of ProgramWindow, Taskbar, Desktop and
 *  CommandPalette and Dashboard). A rule for any other `.dt-` class matches nothing. */
export const DT_CLASSES: readonly string[] = [
  "dt-root", "dt-solo", "dt-overlay", "dt-arriving", "dt-leaving", "dt-gone", "dt-meter", "dt-moving", "dt-snap-preview", "dt-tile", "dt-settings", "dt-overlay-hint", "dt-screen", "dt-pin", "dt-grip",
  "dt-grip-n", "dt-grip-s", "dt-grip-e", "dt-grip-w", "dt-grip-ne", "dt-grip-nw", "dt-grip-se", "dt-grip-sw", "dt-stage", "dt-view", "dt-banner", "dt-empty", "dt-note",
  "dt-program", "dt-focused", "dt-maxi", "dt-closing", "dt-scaled", "dt-unframed", "dt-titlebar", "dt-lamp", "dt-code", "dt-title", "dt-icon",
  "dt-titlebar-buttons", "dt-minimise", "dt-maximise", "dt-close", "dt-program-body", "dt-nav", "dt-figure",
  "dt-taskbar", "dt-start", "dt-tasks", "dt-task", "dt-open", "dt-min", "dt-front", "dt-label",
  "dt-signal", "dt-signal-red", "dt-signal-amber", "dt-signal-green",
  "dt-clock", "dt-clock-zone", "dt-me", "dt-me-menu",
  "dt-palette", "dt-palette-backdrop", "dt-palette-list", "dt-pal-current",
  "dt-engine-dashboard", "dt-dashboard", "dt-dashboard-stacked", "dt-pane", "dt-pane-program", "dt-pane-open",
  "dt-arrange", "dt-single", "dt-single-sidebar", "dt-single-tabs", "dt-single-palette", "dt-single-nav", "dt-single-find",
];

/** What is probably wrong in a style sheet that is still valid: rules for classes the desktop does
 *  not have, and declarations a line break ended without `;` (the next line is then swallowed). Not
 *  a refusal, a hint for the person who reads the card. */
export function cssWarnings(css: string): { classes: string[]; lines: number[] } {
  const flat = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const known = new Set(DT_CLASSES);
  const classes = [
    ...new Set(
      [...flat.matchAll(/\.(dt-[a-z0-9-]+)/gi)]
        .map((m) => m[1]!.toLowerCase())
        .filter((c) => !known.has(c) && !/^dt-(theme|look|bar)-/.test(c)),
    ),
  ].map((c) => `.${c}`);
  const lines: number[] = [];
  flat.split("\n").forEach((raw, i) => {
    const line = raw.trim();
    if (/^[a-z-][\w-]*\s*:[^{}]*$/i.test(line) && !/[;,{}]$/.test(line)) lines.push(i + 1);
  });
  return { classes, lines };
}
