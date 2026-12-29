// The gallery of themes (D113, #42): every theme a person can choose, each as a picture. A theme
// with preview pictures (images of the theme named preview:wide|narrow|overlay, made with fake data
// by `npm run theme-previews`, D114) shows them; any other theme, the built-in ones among them, a
// sketch drawn from its data (where the taskbar stands, how windows are laid out, the colours of its
// base and its own colour variables). Settings › Appearance picks a theme with it; Settings ›
// Themes puts its actions under each card.
import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { useStoredWindowMode, type WindowMode } from "./windowMode";
import { useTranslation } from "react-i18next";
import { boardGrid } from "./dashboardGrid";
import { cssPlain, cssProblems, isBuiltin, layoutRects, regionNames, themeEngine, type ThemeManifest } from "./theme";
import type { Rect } from "./tiling";


interface PreviewLoader {
  themeAsset(id: string): Promise<string>;
}

/** The colours a sketch is drawn with: the base's, then the theme's own variables. */
const BASE_COLOURS: Record<string, Record<string, string>> = {
  terminal: { bg: "#0b0f14", surface: "#141a22", border: "#2a3441", accent: "#46c37b", text: "#d7dde5" },
  leitstand: { bg: "#0d1420", surface: "#16202f", border: "#2d3b52", accent: "#f0a43a", text: "#dfe6f0" },
  schreibtisch: { bg: "#d9cfbd", surface: "#fffaf0", border: "#b9ab92", accent: "#3b6ea5", text: "#2b2620" },
};
const VARIABLES = ["bg", "surface", "border", "accent", "text"] as const;
// A colour, nothing that could load or reach out (the sheet is checked already; this is a second
// fence, since the value goes into a style attribute): matches "#0d1117" or "hsl(140 60% 40%)",
// rejects "red; background: x" (no ";" or ":"). https://regex101.com/?regex=%5E%5B%23a-z0-9()%2C.%25%5Cs%2F-%5D%7B1%2C60%7D%24&flags=i
const COLOUR = /^[#a-z0-9(),.%\s/-]{1,60}$/i;
// What a colour must not hold even when COLOUR lets it pass: matches "url(x)" or "var(--a)",
// rejects "#fff". https://regex101.com/?regex=url%5Cs*%5C(%7Cexpression%7Cvar%5Cs*%5C(&flags=i
const NOT_A_COLOUR = /url\s*\(|expression|var\s*\(/i;
// The hub's address of an image: matches "/api/ui/assets/0123456789abcdef0123456789abcdef",
// rejects "/api/ui/assets/x". https://regex101.com/?regex=%5C%2Fapi%5C%2Fui%5C%2Fassets%5C%2F(%5B0-9a-f%5D%7B32%7D)%24
const ASSET_URL = /\/api\/ui\/assets\/([0-9a-f]{32})$/;

/** A top-level declaration `--<name>: <value>;` of a sheet; matches "--bg: #000;" in
 *  "--bg: #000;\n.dt-x { … }", rejects "--bgx: 1;". */
function declared(flat: string, name: string): string | undefined {
  const m = new RegExp(`(?:^|[;{}\\s])--${name}\\s*:\\s*([^;{}]+);`).exec(flat);
  return m?.[1]?.trim();
}

/** The sketch's colours of a theme: its base's, with its own top-level variables over them. */
export function sketchColours(theme: ThemeManifest): Record<string, string> {
  const base = theme.base ?? (isBuiltin(theme.key) && theme.key in BASE_COLOURS ? theme.key : "terminal");
  const out: Record<string, string> = { ...(BASE_COLOURS[base] ?? BASE_COLOURS.terminal) };
  if (!theme.css || cssProblems(theme.css).length > 0) return out;
  const flat = cssPlain(theme.css);
  const own = VARIABLES.map((name) => [name, declared(flat, name)] as const).filter(
    (pair): pair is readonly [(typeof VARIABLES)[number], string] =>
      pair[1] !== undefined && COLOUR.test(pair[1]) && !NOT_A_COLOUR.test(pair[1]),
  );
  return { ...out, ...Object.fromEntries(own) };
}

/** Where the sketch's windows stand on the stage (0..1), and which of them is the one in front: the
 *  desktop's three windows as the person's arrangement places them (D152); one at a time, one program
 *  over the whole stage; the dashboard's regions as its grid places them (in equal cells: column and row sizes are
 *  left out, a `16rem` would not fit a picture this small), stacked when the grid is refused, as the
 *  engine stacks them. */
export function sketchRects(theme: ThemeManifest, mode: WindowMode = "tiles"): { rects: Rect[]; front: number | null } {
  const engine = themeEngine(theme);
  if (mode === "single" && engine !== "dashboard") return { rects: [{ x: 0, y: 0, w: 1, h: 1 }], front: 0 };
  if (engine === "dashboard") {
    const names = regionNames(theme);
    if (names.length === 0) return { rects: [{ x: 0, y: 0, w: 1, h: 1 }], front: null };
    if (!boardGrid(theme))
      return { rects: names.map((_, i) => ({ x: 0, y: i / names.length, w: 1, h: 1 / names.length })), front: null };
    // a valid grid: every row has the same number of cells and every region is a rectangle
    const rows = (theme.regions?.areas ?? []).map((row) => row.trim().split(/\s+/));
    const cols = rows[0]?.length ?? 1;
    const rects = names.map((name) => {
      const cells = rows.flatMap((row, y) => row.flatMap((cell, x) => (cell === name ? [{ x, y }] : [])));
      const x0 = Math.min(...cells.map((c) => c.x));
      const y0 = Math.min(...cells.map((c) => c.y));
      const x1 = Math.max(...cells.map((c) => c.x));
      const y1 = Math.max(...cells.map((c) => c.y));
      return { x: x0 / cols, y: y0 / rows.length, w: (x1 - x0 + 1) / cols, h: (y1 - y0 + 1) / rows.length };
    });
    return { rects, front: null };
  }
  return { rects: layoutRects(mode === "free" ? "cascade" : "tile", SKETCH_WINDOWS), front: SKETCH_WINDOWS - 1 };
}

/** A small drawing of a theme from its data: the stage, its windows (or panes) as its engine and
 *  layout place them, their title bars when it has them, and the taskbar where it stands. */
const FULL = 100; // the sketch, in %
const BAR_THICKNESS = 9; // the taskbar, % of the sketch
const SKETCH_WINDOWS = 3;
const GAP_X = 1.5; // the space around a window, % of the sketch
const GAP_Y = 2;

function ThemeSketch({ theme }: { theme: ThemeManifest }) {
  const c = sketchColours(theme);
  const mode = useStoredWindowMode();
  const { rects, front } = sketchRects(theme, mode ?? undefined);
  const bar = theme.bar.position;
  const side = bar === "left" || bar === "right";
  const across = bar === "top" || bar === "bottom";
  const stage = {
    x: bar === "left" ? BAR_THICKNESS : 0,
    y: bar === "top" ? BAR_THICKNESS : 0,
    w: side ? FULL - BAR_THICKNESS : FULL,
    h: across ? FULL - BAR_THICKNESS : FULL,
  };
  const style = {
    "--sk-bg": c.bg,
    "--sk-surface": c.surface,
    "--sk-border": c.border,
    "--sk-accent": c.accent,
    "--sk-text": c.text,
  } as CSSProperties;
  return (
    <div className="theme-sketch" style={style} aria-hidden="true" data-testid="theme-sketch">
      {rects.map((r, i) => (
        <span
          key={i}
          className={`theme-sketch-window${i === front ? " front" : ""}`}
          style={{
            left: `${stage.x + r.x * stage.w + GAP_X}%`,
            top: `${stage.y + r.y * stage.h + GAP_Y}%`,
            width: `${r.w * stage.w - 2 * GAP_X}%`,
            height: `${r.h * stage.h - 2 * GAP_Y}%`,
          }}
        >
          {theme.chrome.titlebar === "top" && <span className="theme-sketch-title" />}
        </span>
      ))}
      {bar !== "hidden" && <span className={`theme-sketch-bar at-${bar}`} />}
    </div>
  );
}

/** One preview picture of a theme, loaded with the token (an <img> cannot send it). */
function PreviewImage({ api, url, alt, className }: { api: PreviewLoader; url: string; alt: string; className: string }) {
  const [src, setSrc] = useState<string | null>(null);
  const id = ASSET_URL.exec(url)?.[1] ?? null;
  useEffect(() => {
    if (!id) return;
    let live = true;
    let made: string | null = null;
    const load = async () => {
      try {
        const u = await api.themeAsset(id);
        made = u;
        if (live) setSrc(u);
        else URL.revokeObjectURL(u);
      } catch {
        /* no picture: the card keeps its empty frame */
      }
    };
    void load();
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [api, id]);
  if (!src) return <span className={`${className} theme-preview-wait`} aria-hidden="true" />;
  return <img className={className} src={src} alt={alt} />;
}

/** The picture of a theme: its preview pictures, or the sketch. */
function ThemePicture({ api, theme, name }: { api: PreviewLoader; theme: ThemeManifest; name: string }) {
  const { t } = useTranslation();
  const previews = theme.previews ?? {};
  if (!previews.wide) return <ThemeSketch theme={theme} />;
  return (
    <div className="theme-previews">
      <PreviewImage
        api={api}
        url={previews.wide}
        className="theme-preview-wide"
        alt={t("themes.gallery.preview", { name, kind: t("themes.gallery.kinds.wide") })}
      />
      {(["narrow", "overlay"] as const).map((k) =>
        previews[k] ? (
          <PreviewImage
            key={k}
            api={api}
            url={previews[k]!}
            className={`theme-preview-small theme-preview-${k}`}
            alt={t("themes.gallery.preview", { name, kind: t(`themes.gallery.kinds.${k}`) })}
          />
        ) : null,
      )}
    </div>
  );
}

interface Props {
  api: PreviewLoader;
  themes: readonly ThemeManifest[];
  /** The key of the theme in use (marked; with `onPick` it is the pressed card). */
  current?: string;
  /** Choose a theme by clicking its picture (Settings); without it the cards are not buttons. */
  onPick?: (key: string) => void;
  /** What stands under a card (Settings › Themes: change, workshop, copy, delete). */
  actions?: (theme: ThemeManifest) => ReactNode;
  testId?: string;
}

/** The themes by their family (without regard to case), in the order of their first member; a
 *  theme without a family stands alone. */
export function themeFamilies(themes: readonly ThemeManifest[]): ThemeManifest[][] {
  const groups = new Map<string, ThemeManifest[]>();
  for (const th of themes) {
    const id = th.family ? `f:${th.family.toLowerCase()}` : `k:${th.key}`;
    groups.set(id, [...(groups.get(id) ?? []), th]);
  }
  return [...groups.values()];
}

export function ThemeGallery({ api, themes, current, onPick, actions, testId }: Props) {
  const { t } = useTranslation();
  // without onPick (Settings › Themes) the variant looked at is the card's own state
  const [looked, setLooked] = useState<Record<string, string>>({});
  const nameOf = (th: ThemeManifest) => (isBuiltin(th.key) ? t(`desktop.looks.${th.key}`) : th.name);
  const variantOf = (th: ThemeManifest) =>
    isBuiltin(th.key) ? t(`themes.variants.${th.key}`, { defaultValue: nameOf(th) }) : (th.variant ?? th.name);
  return (
    <ul className="theme-gallery" aria-label={t("themes.gallery.label")} data-testid={testId}>
      {themeFamilies(themes).map((group) => {
        const first = group[0]!;
        const many = group.length > 1;
        const th =
          group.find((x) => x.key === looked[first.key]) ?? group.find((x) => x.key === current) ?? first;
        const builtin = isBuiltin(th.key);
        const name = many ? (first.family ?? nameOf(first)) : nameOf(th);
        const chosen = th.key === current;
        const caption = (
          <span className="tg-card-caption">
            <strong>{name}</strong>{" "}
            <span className="muted small">{builtin ? t("themes.builtin") : th.key}</span>
            {chosen && <span className="tg-card-current">{t("themes.gallery.current")}</span>}
          </span>
        );
        const picture = <ThemePicture api={api} theme={th} name={nameOf(th)} />;
        return (
          <li key={first.key} className={`tg-card${chosen ? " chosen" : ""}`} data-theme={th.key}>
            {onPick ? (
              <button type="button" className="tg-card-pick" aria-pressed={chosen} onClick={() => onPick(th.key)}>
                {picture}
                {caption}
              </button>
            ) : (
              <div className="tg-card-pick">
                {picture}
                {caption}
              </div>
            )}
            {many && (
              <div className="tg-card-actions" role="group" aria-label={t("themes.gallery.variants", { name })}>
                {group.map((v) => (
                  <button
                    key={v.key}
                    type="button"
                    className={v.key === th.key ? "primary" : undefined}
                    aria-current={v.key === th.key || undefined}
                    onClick={() => {
                      setLooked((l) => ({ ...l, [first.key]: v.key }));
                      onPick?.(v.key);
                    }}
                  >
                    {variantOf(v)}
                  </button>
                ))}
              </div>
            )}
            {actions && <div className="tg-card-actions">{actions(th)}</div>}
          </li>
        );
      })}
    </ul>
  );
}
