// "Open this place" on a machine (D139 item 4): a proposal card of Administration names a file of a
// node, the lines to change and the lines instead. The click opens Homelab › Files on nodes there, with the
// suggestion beside the file. Nothing is changed. Kept until the page takes it, as in `bus.ts`.
import { requestOpen } from "../layout/intent";

export interface MachinePlace {
  nodeId: string;
  path: string;
  from: number;
  to: number;
  /** The lines as they were when the card was made, and the lines instead (empty: remove them). */
  old: string;
  new: string;
}

/** Fired when a place is waiting. */
export const PLACE_EVENT = "topcoat:machine-place";

let pending: MachinePlace | null = null;

/** The waiting place, once. */
export function takePlace(): MachinePlace | null {
  const place = pending;
  pending = null;
  return place;
}

/** Go where an executed card points (its result's output); false when it names no place. */
export function openPlace(output: unknown): boolean {
  if (!output || typeof output !== "object") return false;
  const o = output as Record<string, unknown>;
  if (typeof o.node_id !== "string") return false;
  if (o.place === "node_settings") {
    requestOpen({ module: "page.node", props: { id: o.node_id } });
    return true;
  }
  if (typeof o.path !== "string" || typeof o.old !== "string") return false;
  const from = Number(o.from);
  const to = Number(o.to);
  if (!(from >= 1 && to >= from)) return false;
  pending = {
    nodeId: o.node_id,
    path: o.path,
    from,
    to,
    old: o.old,
    new: typeof o.new === "string" ? o.new : "",
  };
  requestOpen({ module: "page.machine-files", props: {} });
  window.dispatchEvent(new Event(PLACE_EVENT));
  return true;
}

export function linesOf(text: string): string[] {
  return text.split(/\r\n|\n|\r/);
}

/** Where the lines of the card stand in the file now (they may have moved since): the match nearest
 *  to where they were, or null when they are not there any more. Trailing blanks do not count, as in
 *  the hub's own look (`place_proposals.find`). */
export function locate(
  lines: readonly string[],
  place: MachinePlace,
): { from: number; to: number } | null {
  const have = lines.map((l) => l.trimEnd());
  const want = linesOf(place.old).map((l) => l.trimEnd());
  let best: number | null = null;
  for (let i = 0; i + want.length <= have.length; i++) {
    if (!want.every((l, k) => have[i + k] === l)) continue;
    const n = i + 1;
    if (best === null || Math.abs(n - place.from) < Math.abs(best - place.from))
      best = n;
  }
  return best === null ? null : { from: best, to: best + want.length - 1 };
}
