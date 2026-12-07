/**
 * Assistant figures as data (#20, D105 step 3): a data plug-in's `persona` block brings a figure
 * (pixel layers), its lines per mood in English and German and what it holds per application. The
 * client keeps no figure of its own: `Figure.tsx` draws whatever the plug-ins the person is offered
 * bring, and a change in the registry (disable, update, roll back) reaches open pages through the
 * stream (`ui_plugins`) without a reload.
 */
import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import { PLUGINS_EVENT } from "../data/usePlugins";
import type { HubEvents } from "../data/hubEvents";
import { useResource } from "../data/useResource";

/** What the figure is doing, from the chat's own state (no model is asked). */
export type Mood = "idle" | "thinking" | "working" | "done" | "error" | "waiting";

export const MOODS: readonly Mood[] = ["idle", "thinking", "working", "done", "error", "waiting"];

type Texts = { en?: string; de?: string };
type Lines = { en: string[]; de: string[] };

export interface FigureLayer {
  /** Its role, which the stylesheet moves per mood (lid, shut, pupil, brow, ember, smoke, paper). */
  id: string;
  /** SVG path data (the hub's schema allows nothing else). */
  d: string;
  fill: string;
  /** Layers of one group move as one (`cig`: what the figure holds in its mouth). */
  group?: string;
}

/** A sprite sheet (#38, D114): frames of the figure's size in rows, one row per mood. */
export interface FigureSprite {
  /** The id of the persona's image (`/api/ui/assets/<id>`). */
  asset: string;
  fps: number;
  moods: Record<Mood, { row: number; count: number }>;
  /** The image loaded with the token (`blob:`), once it is there. */
  url?: string;
}

/** One figure a plug-in brings, as the client draws it: pixel layers or a sprite sheet. */
export interface FigureData {
  /** The plug-in it comes with. */
  plugin: string;
  /** The key of the persona it belongs to. */
  persona: string;
  name: string;
  label?: Texts;
  width: number;
  height: number;
  layers: FigureLayer[];
  sprite?: FigureSprite;
  lines: Record<Mood, Lines>;
  queueLines?: Lines;
  props: Record<string, string>;
}

function isLines(v: unknown): v is Lines {
  const l = v as Lines | null;
  return !!l && Array.isArray(l.en) && Array.isArray(l.de);
}

/** An asset id as the hub writes it: matches "0123456789abcdef0123456789abcdef", rejects "../x". */
const ASSET_ID = /^[0-9a-f]{32}$/;

function isSprite(v: unknown): v is FigureSprite {
  const sp = v as FigureSprite | null;
  return (
    !!sp &&
    typeof sp.asset === "string" &&
    ASSET_ID.test(sp.asset) &&
    typeof sp.fps === "number" &&
    !!sp.moods &&
    MOODS.every((m) => typeof sp.moods[m]?.row === "number" && typeof sp.moods[m]?.count === "number")
  );
}

/** The figures in the manifests a person is offered (`GET /api/ui/plugins`); a manifest without a
 *  complete figure brings none. */
export function figuresOf(manifests: readonly unknown[]): FigureData[] {
  return manifests.flatMap((raw): FigureData[] => {
    const m = raw as { id?: unknown; persona?: Record<string, unknown> } | null;
    const p = m?.persona;
    const fig = p?.figure as { width?: unknown; height?: unknown; layers?: unknown; sprite?: unknown } | undefined;
    const lines = p?.lines as Record<string, unknown> | undefined;
    const sprite = isSprite(fig?.sprite) ? { ...fig.sprite } : undefined;
    if (typeof m?.id !== "string" || !p || !fig || (!Array.isArray(fig.layers) && !sprite)) return [];
    if (typeof fig.width !== "number" || typeof fig.height !== "number") return [];
    if (!lines || !MOODS.every((mood) => isLines(lines[mood]))) return [];
    return [
      {
        plugin: m.id,
        persona: String(p.key ?? m.id),
        name: String(p.name ?? m.id),
        label: p.label as Texts | undefined,
        width: fig.width,
        height: fig.height,
        layers: Array.isArray(fig.layers) ? (fig.layers as FigureLayer[]) : [],
        sprite,
        lines: lines as Record<Mood, Lines>,
        queueLines: isLines(p.queue_lines) ? p.queue_lines : undefined,
        props: (p.props as Record<string, string> | undefined) ?? {},
      },
    ];
  });
}

/** The figures the person is offered, kept live by the registry's event; undefined until the
 *  first load answered (a failed load offers none). */
export function useFigures(api: ApiClient, events?: HubEvents): FigureData[] | undefined {
  const res = useResource("figures", async () => withSprites(api, figuresOf((await api.offeredPlugins()).plugins)), {
    live: { events: [PLUGINS_EVENT] },
    events,
  });
  return res.data ?? (res.error ? NONE : undefined);
}

const NONE: FigureData[] = [];

/** The sprite sheets loaded with the token, by asset id. An image never changes (a new one has a
 *  new id), so each is loaded once per page and its URL kept. */
const SPRITES = new Map<string, Promise<string | undefined>>();

/** The figures with their sprite sheets loaded; a sheet that does not load leaves the figure
 *  without one (it is not drawn). */
export async function withSprites(api: Pick<ApiClient, "themeAsset">, figures: FigureData[]): Promise<FigureData[]> {
  return Promise.all(
    figures.map(async (f) => {
      if (!f.sprite) return f;
      const id = f.sprite.asset;
      const load = SPRITES.get(id) ?? api.themeAsset(id).catch(() => undefined);
      SPRITES.set(id, load);
      const url = await load;
      if (!url) SPRITES.delete(id);
      return { ...f, sprite: { ...f.sprite, url } };
    }),
  );
}

/** The key of the person's default persona (null: none chosen, or not loaded yet). `enabled`
 *  false asks nothing (a page that would not show a figure anyway). */
export function useDefaultPersonaKey(api: ApiClient, enabled = true): string | null {
  const [key, setKey] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    const load = async () => {
      try {
        const lib = await api.personas();
        if (!live) return;
        const all = [...lib.templates, ...lib.own];
        setKey(all.find((p) => p.id === lib.default_id)?.key ?? null);
      } catch {
        // no persona known: no figure of its own
      }
    };
    void load();
    return () => {
      live = false;
    };
  }, [api, enabled]);
  return key;
}

/** The figure of a persona, if a plug-in brings one. */
export function figureOfPersona(figures: readonly FigureData[] | undefined, key: string | null): FigureData | null {
  return (key && figures?.find((f) => f.persona === key)) || null;
}

/** The assistant figure at a window: the person's persona's own, else the first one offered;
 *  null when no plug-in brings a figure. */
export function assistantFigure(
  figures: readonly FigureData[] | undefined,
  personaKey: string | null,
): FigureData | null {
  return figureOfPersona(figures, personaKey) ?? figures?.[0] ?? null;
}

/** The lines of a language, English when the language has none. */
function linesIn(lines: Lines | undefined, lang: string): string[] {
  if (!lines) return [];
  const own = lang.startsWith("de") ? lines.de : lines.en;
  return own.length > 0 ? own : lines.en;
}

/** Which line of a mood is said: the same seed always gives the same line (testable, and the line
 *  does not change while one looks at it). */
export function lineOf(figure: FigureData, mood: Mood, seed: number, lang: string): string {
  const lines = linesIn(figure.lines[mood], lang);
  return lines.length > 0 ? (lines[Math.abs(seed) % lines.length] ?? "") : "";
}

/** What it says while its task waits in the queue, with its ticket number. */
export function queueLineOf(figure: FigureData, seed: number, n: number, lang: string): string {
  const lines = linesIn(figure.queueLines, lang);
  const line = lines.length > 0 ? (lines[Math.abs(seed) % lines.length] ?? "") : "";
  // the ticket placeholder: matches "{{n}}" and "{{ n }}", not "{n}" or "{{count}}"
  return line.replace(/\{\{\s*n\s*\}\}/g, String(n));
}

/** What a screen reader says for it. */
export function labelOf(figure: FigureData, lang: string): string {
  const l = figure.label;
  return (lang.startsWith("de") ? l?.de : l?.en) ?? l?.en ?? l?.de ?? figure.name;
}

interface MoodInput {
  /** An answer is being made. */
  running: boolean;
  /** The hub is checking something for it (tool steps came in). */
  checking: boolean;
  /** The status of the last answer shown. */
  last?: string;
  /** A card waits for the person's click (a proposal, a theme). */
  waiting?: boolean;
}

/** The mood for the chat's state: work beats everything, then a failure, then a click that waits. */
export function moodOf({ running, checking, last, waiting }: MoodInput): Mood {
  if (running) return checking ? "working" : "thinking";
  if (last === "error" || last === "interrupted") return "error";
  if (waiting) return "waiting";
  if (last === "complete") return "done";
  return "idle";
}

/** A ticket's number has two digits: 10..99. */
const TICKET_FIRST = 10;
const TICKET_RANGE = 90;
const HASH_FACTOR = 31;
const HASH_MODULUS = 9973;

/** Its ticket number for a task: two digits from its id, the same each time. */
export function ticketNumber(id: string): number {
  const h = [...id].reduce((acc, c) => (acc * HASH_FACTOR + c.charCodeAt(0)) % HASH_MODULUS, 0);
  return TICKET_FIRST + (h % TICKET_RANGE);
}
