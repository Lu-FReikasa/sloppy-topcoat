// The colours a person tunes per theme (#840, docs/THEMES.md "Tuning a theme's colours"). A theme
// declares what can be tuned through its base: each base draws its colours from a few tokens, and
// some of them live on the window's paper rather than on the root (the desk's slips). The values are
// stored per person and theme on the hub (`prefs.colours`, hub/ui/prefs.py) in a fixed shape: the hue
// 0-359 or a token as `#rrggbb`. This file turns them into a small style sheet, checked again here,
// so nothing but a colour reaches it.
import type { ThemeManifest } from "./theme";

export type ColourToken = "--bg" | "--surface" | "--text" | "--muted" | "--border" | "--accent" | "--accent-text";

/** What a person tuned for one theme: `hue`, and colour tokens as `#rrggbb`. */
export type TunedValues = Partial<Record<ColourToken, string>> & { hue?: number };

/** One control of a theme: the hue, or a colour token and where the base sets it. */
export interface Tunable {
  name: "hue" | ColourToken;
  /** `root`: on the desktop's root, read by everything; `paper`: on each window (the desk's slips). */
  scope: "root" | "paper";
}

/** The hue a person starts with (the hub's DEFAULT_HUE). */
export const DEFAULT_HUE = 140;

type Base = NonNullable<ThemeManifest["base"]>;

const ROOT_TOKENS: readonly ColourToken[] = ["--bg", "--surface", "--text", "--muted", "--border", "--accent", "--accent-text"];

const TUNABLES: Readonly<Record<Base, readonly Tunable[]>> = {
  // the terminal draws every colour from the hue, and the tokens from it
  terminal: [{ name: "hue", scope: "root" }, ...ROOT_TOKENS.map((name) => ({ name, scope: "root" as const }))],
  // the control room: the hue tints the housing, the tokens are its screens
  leitstand: [{ name: "hue", scope: "root" }, ...ROOT_TOKENS.map((name) => ({ name, scope: "root" as const }))],
  // the desk: the hue tints the cutting mat; the pages are dark ink on each slip of paper, so the
  // inks are tuned on the paper (the paper itself is each program's own and stays)
  schreibtisch: [
    { name: "hue", scope: "root" },
    ...(["--text", "--muted", "--border", "--accent", "--accent-text"] as const).map((name) => ({ name, scope: "paper" as const })),
  ],
};

/** The controls of a theme: those of its base (a custom theme starts from a base, D113). */
export function tunables(theme: Pick<ThemeManifest, "base">): readonly Tunable[] {
  return TUNABLES[theme.base ?? "terminal"];
}

/** Text and ground pairs whose contrast is shown next to the controls (WCAG ratio). */
export function contrastPairs(theme: Pick<ThemeManifest, "base">): readonly (readonly [string, string])[] {
  return theme.base === "schreibtisch"
    ? [
        ["--text", "--paper"],
        ["--muted", "--paper"],
        ["--accent", "--paper"],
        ["--accent-text", "--accent"],
      ]
    : [
        ["--text", "--bg"],
        ["--muted", "--bg"],
        ["--text", "--surface"],
        ["--accent-text", "--accent"],
      ];
}

// A colour as the hub stores it, six hex digits in lower case: matches "#1b2230", rejects "#FFF",
// "red" and "#000000;}x{".
// https://regex101.com/?regex=%5E%23%5B0-9a-f%5D%7B6%7D%24&testString=%231b2230%0A%23FFF%0Ared
const HEX = /^#[0-9a-f]{6}$/;
const HUE_MAX = 359;

const validHue = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= HUE_MAX;
const validHex = (v: unknown): v is string => typeof v === "string" && HEX.test(v.toLowerCase());

/** The values of `raw` this theme can take, each checked again: a hue 0-359, a token as `#rrggbb`. */
export function cleanTuned(theme: Pick<ThemeManifest, "base">, raw: unknown): TunedValues {
  if (!raw || typeof raw !== "object") return {};
  const src = raw as Record<string, unknown>;
  return tunables(theme).reduce<TunedValues>((out, { name }) => {
    const v = src[name];
    if (name === "hue") return validHue(v) ? { ...out, hue: Math.round(v) } : out;
    return validHex(v) ? { ...out, [name]: v.toLowerCase() } : out;
  }, {});
}

// A theme key, so the selector built from it stays one class: matches "terminal-nest", rejects
// "a b", "x{}" and "Terminal".
// https://regex101.com/?regex=%5E%5Ba-z%5D%5Ba-z0-9-%5D%7B0%2C39%7D%24&testString=terminal-nest%0Aa+b%0Ax%7B%7D%0ATerminal
const THEME_KEY = /^[a-z][a-z0-9-]{0,39}$/;

/** On the desk's paper the text is inked with `--ink` (the slip's own colour); the text token goes
 *  there too, or a tuned text would show only where a page names `--text`. */
const PAPER_ALIASES: Readonly<Partial<Record<string, readonly string[]>>> = { "--text": ["--ink"] };

/** The style sheet of the tuned colours. A theme's own style sheet is nested under
 *  `.dt-theme-<key>:is(.dt-root, #dt-theme)` (an id's weight, theme.ts `safeCss`); these selectors
 *  carry that weight and one class more, so the person's colours win without `!important`, over the
 *  base's rules and over the theme's own. */
export function tunedCss(theme: Pick<ThemeManifest, "base" | "key">, tuned: unknown): string {
  const values = cleanTuned(theme, tuned);
  const at = (scope: Tunable["scope"]) =>
    tunables(theme)
      .filter((t) => t.scope === scope && t.name !== "hue" && values[t.name as ColourToken])
      .flatMap((t) => [t.name, ...(scope === "paper" ? (PAPER_ALIASES[t.name] ?? []) : [])].map((n) => `${n}: ${values[t.name as ColourToken]};`))
      .join(" ");
  if (!THEME_KEY.test(theme.key)) return "";
  const root = `.dt-root.dt-theme-${theme.key}:is(.dt-root, #dt-tune)`;
  const rules = [
    at("root") && `${root} { ${at("root")} }`,
    at("paper") && `${root} .dt-program.dt-program { ${at("paper")} }`,
  ].filter(Boolean);
  return rules.join("\n");
}

// A colour as getComputedStyle gives it, with an optional alpha: matches "rgb(27, 34, 48)" and
// "rgba(255, 255, 255, 0.55)", rejects "hsl(1 2% 3%)" and "#ffffff".
// https://regex101.com/?regex=%5Ergba%3F%5C%28%5Cs*%28%5B%5Cd.%5D%2B%29%5B%2C%5Cs%5D%2B%28%5B%5Cd.%5D%2B%29%5B%2C%5Cs%5D%2B%28%5B%5Cd.%5D%2B%29%28%3F%3A%5Cs*%5B%2C%2F%5D%5Cs*%28%5B%5Cd.%5D%2B%25%3F%29%29%3F%5Cs*%5C%29%24&testString=rgb%2827%2C+34%2C+48%29%0Argba%28255%2C+255%2C+255%2C+0.55%29%0Ahsl%281+2%25+3%25%29
const RGB = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/;
const PERCENT = 100;

/** The alpha of a computed colour: "0.5" or "50%" as 0.5, absent as 1. */
function alphaOf(raw: string | undefined): number {
  if (raw === undefined) return 1;
  return raw.endsWith("%") ? parseFloat(raw) / PERCENT : parseFloat(raw);
}

/** An `rgb()`/`rgba()` colour as the browser computes it, or null; a see-through one is null too
 *  (no ground to measure against) unless `anyAlpha` (a colour field shows it without its alpha). */
export function parseRgb(css: string, anyAlpha = false): [number, number, number] | null {
  const m = RGB.exec(css.trim());
  if (!m || (!anyAlpha && alphaOf(m[4]) < 1)) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

// WCAG 2 relative luminance (https://www.w3.org/TR/WCAG21/#dfn-relative-luminance)
const CHANNEL_MAX = 255;
const LINEAR_KNEE = 0.03928;
const LINEAR_SLOPE = 12.92;
const GAMMA_OFFSET = 0.055;
const GAMMA_SCALE = 1.055;
const GAMMA = 2.4;
const WEIGHTS = [0.2126, 0.7152, 0.0722] as const;
const FLARE = 0.05;
const HEX_BASE = 16;
const HEX_DIGITS = 2;

const linear = (c: number): number => {
  const s = c / CHANNEL_MAX;
  return s <= LINEAR_KNEE ? s / LINEAR_SLOPE : ((s + GAMMA_OFFSET) / GAMMA_SCALE) ** GAMMA;
};

function luminance(rgb: readonly number[]): number {
  return WEIGHTS.reduce((sum, w, i) => sum + w * linear(rgb[i] ?? 0), 0);
}

/** The WCAG contrast ratio of two colours (1 to 21). */
export function contrast(a: readonly number[], b: readonly number[]): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + FLARE) / (lo + FLARE);
}

/** `rgb(…)` as `#rrggbb` (the colour field's value). */
export function toHex(rgb: readonly number[]): string {
  return `#${rgb.slice(0, 3).map((c) => Math.round(c).toString(HEX_BASE).padStart(HEX_DIGITS, "0")).join("")}`;
}

/** What a shell (the desktop, the web navigation) needs for the theme it shows: the hue and the
 *  style sheet to draw with, what was tuned, and how to tune it. A change is shown at once and goes
 *  to the hub a moment later (`lazy`), so dragging a control does not send every step. */
export function themeTuning(
  theme: Pick<ThemeManifest, "base" | "key">,
  prefs: { hue?: number; colours?: Record<string, TunedValues | null> } | null | undefined,
  setPrefs: (patch: { colours: Record<string, TunedValues | null> }, opts: { lazy: boolean }) => unknown,
  defaultHue: number,
): { hue: number; tuned: TunedValues; css: string; onTune: (values: TunedValues | null) => void } {
  const all = prefs?.colours ?? {};
  const raw = all[theme.key];
  const tuned = cleanTuned(theme, raw);
  return {
    hue: tuned.hue ?? prefs?.hue ?? defaultHue,
    tuned,
    css: tunedCss(theme, raw),
    // the whole map goes along, so a lazy change that is still waiting keeps the other themes;
    // a reset is null for the hub (it drops that theme)
    onTune: (values) => {
      const clean = values ? cleanTuned(theme, values) : null;
      const next = clean && Object.keys(clean).length > 0 ? clean : null;
      void setPrefs({ colours: { ...all, [theme.key]: next } }, { lazy: true });
    },
  };
}
