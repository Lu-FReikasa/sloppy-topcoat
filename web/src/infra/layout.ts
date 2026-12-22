// Where each card of the cabling stands. Switched networks are trees (spanning tree sees to it), so
// a small tidy tree is enough: no graph library. Cards have their own heights, a column per depth.
import type { InfraEntry, InfraLink } from "./types";

export const CARD_W = 272;
const GAP_X = 56;
const GAP_Y = 12;
const HEAD_H = 58;
const ROW_H = 26;

/** One card: a device or machine with the guests that run on it, or the clients of one switch or
 *  access point together. */
export interface Card {
  id: string;
  /** Null for a group of clients. */
  entry: InfraEntry | null;
  rows: InfraEntry[];
  link: InfraLink | null;
  parent: string | null;
  open: boolean;
  x: number;
  y: number;
  h: number;
}

/** The entry that stands for `e` on the cabling: its host, for a guest whose host is known. A program
 *  on a virtual machine stands with the machine below that one, or it would be on no card at all. */
export function carrier(e: InfraEntry, byId: Map<string, InfraEntry>): InfraEntry {
  const host = e.host ? byId.get(e.host) : undefined;
  return host ? carrier(host, byId) : e;
}

/** Whether following `id` upwards comes back to `id` (two devices that name each other). */
function loops(id: string, parentOf: Map<string, string>): boolean {
  const seen = new Set([id]);
  for (let at = parentOf.get(id); at !== undefined; at = parentOf.get(at)) {
    if (seen.has(at)) return true;
    seen.add(at);
  }
  return false;
}

/** The cards of the cabling with their places, and the entries nobody knows the place of. */
export function cabling(
  entries: InfraEntry[],
  open: ReadonlySet<string>,
): { cards: Card[]; unplaced: InfraEntry[]; width: number; height: number } {
  const byId = new Map(entries.map((e) => [e.id, e]));
  const guests = new Map<string, InfraEntry[]>();
  const groups = new Map<string, InfraEntry[]>();
  const own: InfraEntry[] = [];
  const unplaced: InfraEntry[] = [];
  const isDevice = (e: InfraEntry) => ["switch", "ap", "gateway"].includes(e.kind);
  const used = new Set(entries.flatMap((e) => e.links.map((l) => l.to)));
  for (const e of entries) {
    const up = e.links.find((l) => byId.has(l.to));
    const on = carrier(e, byId);
    if (on !== e) push(guests, on.id, e);
    else if (!up && !used.has(e.id) && !(isDevice(e) && e.online)) unplaced.push(e);
    else if (up && e.kind === "client") push(groups, up.to, e);
    else own.push(e);
  }

  const parentOf = new Map<string, string>();
  const cards = new Map<string, Card>();
  const card = (id: string, entry: InfraEntry | null, rows: InfraEntry[], link: InfraLink | null) => {
    const parent = link?.to ?? null;
    if (parent) parentOf.set(id, parent);
    if (parent && loops(id, parentOf)) parentOf.delete(id);
    const isOpen = entry !== null || open.has(id);
    const h = HEAD_H + (isOpen ? rows.length * ROW_H : 0) + (isOpen && rows.length ? 8 : 0);
    cards.set(id, { id, entry, rows, link, parent: parentOf.get(id) ?? null, open: isOpen, x: 0, y: 0, h });
  };
  for (const e of own) card(e.id, e, guests.get(e.id) ?? [], e.links.find((l) => byId.has(l.to)) ?? null);
  for (const e of unplaced) if (guests.has(e.id)) card(e.id, e, guests.get(e.id) ?? [], null);
  for (const [to, rows] of groups) {
    const sorted = [...rows].sort((a, b) => a.name.localeCompare(b.name));
    card(`group:${to}`, null, sorted, { ...(rows[0]?.links[0] as InfraLink), to, port: null });
  }

  const children = new Map<string, Card[]>();
  const roots: Card[] = [];
  for (const c of cards.values()) {
    if (c.parent && cards.has(c.parent)) push(children, c.parent, c);
    else roots.push(c);
  }
  // machines first, then devices, the clients last
  const order = (c: Card) => (c.entry === null ? 2 : c.entry.kind === "host" ? 0 : 1);
  let y = 0;
  let width = 0;
  const place = (c: Card, depth: number): void => {
    c.x = depth * (CARD_W + GAP_X);
    width = Math.max(width, c.x + CARD_W);
    const top = y;
    const kids = (children.get(c.id) ?? []).sort(
      (a, b) => order(a) - order(b) || (a.link?.port ?? 999) - (b.link?.port ?? 999),
    );
    kids.forEach((k) => place(k, depth + 1));
    c.y = top; // beside its first child: a core switch with many ports stays in sight
    y = Math.max(y, top + c.h + GAP_Y);
  };
  roots.sort((a, b) => (children.get(b.id)?.length ?? 0) - (children.get(a.id)?.length ?? 0));
  roots.forEach((r) => place(r, 0));
  return {
    cards: [...cards.values()],
    unplaced: unplaced.filter((e) => !cards.has(e.id)),
    width,
    height: Math.max(0, y - GAP_Y),
  };
}

function push<T>(map: Map<string, T[]>, key: string, value: T): void {
  map.set(key, [...(map.get(key) ?? []), value]);
}
