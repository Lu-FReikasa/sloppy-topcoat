import { contrast, parseRgb, toHex } from "../desktop/tune";
import { colours, DARK, LIGHT, type Palette } from "./trustedStyle";

/** What the shell takes from the theme around an approval card (D113): the ground and the text it
 *  stands on, its accent, whether its letters are typewriter ones, how round its corners are. The
 *  theme gives numbers, never CSS: each colour is read as the browser computed it, checked against
 *  the ground it is read on and written out as `#rrggbb`. One value that fails and the card keeps
 *  the shell's own palette; a half-taken one would mix grounds that were never checked together. */
export interface TrustedLook {
  palette: Palette;
  mono: boolean;
  corner: Corner;
}

const CORNERS = [0, 4, 8] as const;
type Corner = (typeof CORNERS)[number];

/** WCAG AA for body text; the main button's ground against the card's is held to it as well, so
 *  the two buttons never look alike. */
const AA = 4.5;
/** WCAG 1.4.11 for the edge of a button. */
const EDGE = 3;
const HALF = 0.5;

type Rgb = readonly number[];

/** The style sheet for a card in this look: it stands behind the shell's own, whose selectors it
 *  repeats, and holds nothing but literals from here. */
export function lookCss(look: TrustedLook): string {
  const radius = `${look.corner}px`;
  return `${colours(look.palette)}
.trusted, .trusted button, .trusted a.button, .trusted input, .trusted select, .trusted textarea, .trusted fieldset { border-radius: ${radius}; }
.trusted { font-family: ${look.mono ? "monospace, monospace" : "system-ui, sans-serif"}; }`;
}

/** Reads the look where `host` stands; null: keep the shell's own palette. */
export function readLook(host: HTMLElement): TrustedLook | null {
  const at = host.parentElement;
  if (!at?.closest(".dt-root")) return null;
  const probe = document.createElement("span");
  probe.hidden = true;
  at.appendChild(probe);
  try {
    const read = (name: string): Rgb | null => {
      probe.style.color = "";
      probe.style.color = `var(${name}, transparent)`;
      return parseRgb(getComputedStyle(probe).color);
    };
    // the desk's theme writes on paper; its surface is a see-through layer over it
    const palette = paletteOf((name) => read(name), read("--surface") ?? read("--paper"));
    if (!palette) return null;
    const style = getComputedStyle(at);
    return {
      palette,
      mono: /(?:^|[\s,])(?:ui-)?monospace\s*$/i.test(style.fontFamily),
      corner: cornerOf(style.getPropertyValue("--radius")),
    };
  } finally {
    probe.remove();
  }
}

/** The theme's colours as the card's palette, or null when one of them cannot be used. */
export function paletteOf(read: (name: string) => Rgb | null, ground: Rgb | null): Palette | null {
  const [text, accent, onAccent] = [read("--text"), read("--accent"), read("--accent-text")];
  if (!ground || !text || !accent || !onAccent) return null;
  if (contrast(text, ground) < AA || contrast(accent, ground) < AA || contrast(onAccent, accent) < AA) return null;
  const own = contrast(ground, [0, 0, 0]) > contrast(ground, [255, 255, 255]) ? LIGHT : DARK;
  const on = (rgb: Rgb | null, least: number): string | null => (rgb && contrast(rgb, ground) >= least ? toHex(rgb) : null);
  const signal = (name: string, fallback: string): string => on(read(name), AA) ?? on(fromHex(fallback), AA) ?? toHex(text);
  const muted = on(read("--muted"), AA) ?? toHex(text);
  const track = read("--track");
  const code = track && contrast(text, track) >= AA && contrast(fromHex(muted), track) >= AA ? toHex(track) : toHex(ground);
  return {
    bg: toHex(ground),
    text: toHex(text),
    muted,
    border: on(read("--border"), EDGE) ?? muted,
    accent: toHex(accent),
    onAccent: toHex(onAccent),
    bad: signal("--bad", own.bad),
    ok: signal("--ok", own.ok),
    warn: signal("--warn", own.warn),
    code,
    scheme: own.scheme,
  };
}

function fromHex(hex: string): Rgb {
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
}

/** The nearest of the shell's corners; anything but a plain length in pixels is the roundest. */
function cornerOf(raw: string): Corner {
  const m = /^\s*(\d+(?:\.\d+)?)(?:px)?\s*$/.exec(raw);
  const roundest = CORNERS[CORNERS.length - 1]!;
  if (!m) return roundest;
  const px = Number(m[1]);
  return CORNERS.find((c, i) => px <= c + ((CORNERS[i + 1] ?? c) - c) * HALF) ?? roundest;
}
