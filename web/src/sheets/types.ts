// The program Sheets (hub: api/sheets.py). A sheet is stored as it sounds; the view the hub returns
// is what one instrument shows (guitar with or without capo shapes, piano without capo).

export type Instrument = "guitar" | "piano";

export interface SheetSummary {
  id: string;
  title: string;
  artist: string;
  instrument: Instrument;
  key: string | null;
  capo: number;
  capo_view: boolean;
  /** Semitones the sheet opens transposed by (per person, remembered; 0 = the original key). */
  view_transpose: number;
  version_note: string;
  /** The number of its text in the sheet's history: a change made on an older one is refused. */
  version: number;
  sources: number;
  report_id: string | null;
  updated_at: string | null;
  created_at?: string | null;
}

export interface SheetSegment {
  chord: string | null;
  text: string;
}

export interface SheetLine {
  segments?: SheetSegment[];
  comment?: string;
}

export interface SheetSection {
  index: number;
  kind: string;
  label: string;
  repeat_of: number | null;
  lines: SheetLine[];
}

export interface SheetView {
  title: string;
  artist: string;
  instrument: Instrument;
  key: string | null;
  key_estimated: boolean;
  shown_key: string | null;
  capo: number;
  capo_view: boolean;
  transpose: number;
  /** The key the view names without the transposition. */
  original_key: string | null;
  flow: { index: number; kind: string; label: string; repeat_of: number | null }[];
  sections: SheetSection[];
  chordpro: string;
}

export interface SheetSource {
  url: string | null;
  title: string | null;
  version: string | null;
  note: string | null;
}

export interface SheetDetail extends SheetSummary {
  view: SheetView;
  source_list: SheetSource[];
}

export interface SheetDifference {
  kind: string;
  where: string;
  a: string;
  b: string;
  note: string;
}

export interface SheetComparison {
  against: { source?: number; url?: string | null; sheet?: string };
  key_a: string | null;
  key_b: string | null;
  shift: number;
  capo_a: number;
  capo_b: number;
  lyrics_similarity: number;
  chords_similarity: number;
  differences: SheetDifference[];
  counts: Record<string, number>;
}

export interface SheetResearchJob {
  id: string;
  profile: string;
  song: string;
  artist: string;
  instrument: Instrument;
  wish: string;
  status: "running" | "done" | "failed";
  steps: string[];
  sheet_id: string | null;
  report_id: string | null;
  error: string;
  started: string;
  finished: string | null;
}

export interface SheetViewParams {
  instrument?: Instrument;
  capo_view?: boolean;
  transpose?: number;
}

export interface SheetPatch {
  instrument?: Instrument;
  capo_view?: boolean;
  capo?: number;
  transpose?: number;
  /** The transposition the sheet opens with; changes no chord. */
  view_transpose?: number;
  title?: string;
  artist?: string;
  /** The `version` the change was made on; refused (409 sheet_changed) when the sheet moved on. */
  base_version?: number;
}

/** One entry of a sheet's history, without its text. */
export interface SheetVersion {
  number: number;
  title: string;
  artist: string;
  key: string | null;
  capo: number;
  version_note: string;
  /** agent: a proposal the person confirmed; hub: a migration or a maintenance script. */
  author: "person" | "agent" | "research" | "restore" | "hub";
  reason: string;
  restored_from: number | null;
  conversation_id: string | null;
  message_id: number | null;
  proposal_id: string | null;
  at: string;
}

export interface SheetVersionDetail extends SheetVersion {
  chordpro: string;
  /** The version `diff` starts from; null: the first one, compared with nothing. */
  against: number | null;
  diff: string[];
}

/** A deleted sheet, until it is taken back or deleted for good. */
export interface TrashedSheet extends SheetSummary {
  deleted_at: string;
}

/** A song of a setlist, named by one of its sheets. It plays the version in use of that song
 *  (#159); `newest` is kept from the time an item could pin a version and is no longer read. */
export interface SetlistItem {
  sheet_id: string;
  newest: boolean;
}

/** The order of songs for one evening (rehearsal or gig). */
export interface Setlist {
  id: string;
  name: string;
  items: SetlistItem[];
  updated_at: string | null;
  created_at: string | null;
}

/** The person's scope for sheet changes (hub sheet_scope.py, D150). */
export interface SheetScope {
  id: string;
  /** the cases its card named: 1 a typed message that names the sheet, 2 the wider ones too */
  covers: number;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  uses: number;
  last_used_at: string | null;
}

/** The scope in force, if any, how many days a new one runs and which cases it covers. */
export interface SheetScopeState {
  scope: SheetScope | null;
  days: number;
  covers: number;
}
