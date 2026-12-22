// D138 step 5: the Akten of the one conversation with Clipper (hub: akten.py, api/chat.py).

/** Where one turn is filed: in an Ablage or an Akte (``filed``), only suggested by the routing under the
 *  measured bar (``suggested``), waiting on a create card the person clicks (``proposed``), or in
 *  none. ``title`` is the Akte's title, or the proposed title of a new one. */
export interface TurnFiling {
  message_id: number;
  state: "filed" | "suggested" | "proposed" | "none";
  by: "routing" | "person";
  project_id: string | null;
  title: string;
  ablage: string | null;
  change_set_id: string | null;
}

export interface BoardCard {
  /** none for a proposed Akte that does not exist yet */
  id: string | null;
  title: string;
  ablage: string | null;
  /** the create card of a proposed Akte */
  change_set_id: string | null;
}

export interface AktenBoard {
  /** the Ablagen, places of their own for a turn no single Akte covers */
  areas: BoardCard[];
  new: BoardCard[];
  working: BoardCard[];
  waiting: BoardCard[];
  done: BoardCard[];
}

/** Told by whatever changes a filing or an Akte here, so the board reads again. */
export const AKTEN_CHANGED = "topcoat:akten-changed";

export function aktenChanged(): void {
  window.dispatchEvent(new Event(AKTEN_CHANGED));
}
