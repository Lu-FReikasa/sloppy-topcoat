// The program Sheets (hub: api/sheets.py). A sheet is stored as it sounds; the view the hub returns
// is what one instrument shows (guitar with or without capo shapes, piano without capo).

import type { AgentProposal } from "../types";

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
  /** The whole text: the page's own (`complete`), or the cleaned sheet of an older research. */
  text: string;
  complete: boolean;
  /** The lyrics the chosen source was checked against (only that source has them). */
  reference: { title: string; artist: string; lyrics: string } | null;
}

/** One doubt about a sheet, computed by the hub; `detail` names where. */
export interface SheetFinding {
  code: string;
  detail: string[];
}

/** One thing the research corrected by itself. No sources: the person's own search named it. */
export interface SheetCorrection {
  kind: "umlaut" | "word" | "artist";
  old: string;
  new: string;
  sources: { title: string; url: string | null }[];
}

export interface VerseChoice {
  recordings: number;
  verses: { index: number; label: string; line: string; sung: number | null; keep: boolean }[];
}

export interface SheetDetail extends SheetSummary {
  view: SheetView;
  source_list: SheetSource[];
  checks: SheetFinding[];
  corrections: SheetCorrection[];
  verse_choice: VerseChoice | null;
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

/** A line before (`old`) and after (`new`), by its index in its part; null: not there. */
export interface ChangedLine {
  state: "same" | "changed" | "added" | "removed";
  old: number | null;
  new: number | null;
}

/** A part before and after, by its index in the sheet. One that stayed the same names no lines. */
export interface ChangedPart extends ChangedLine {
  lines: ChangedLine[];
}

/** One thing that changed, as the hub found it (hub: sheets/changes.py); which fields it has
 *  depends on `what`. `shell/changeWords.ts` says it in words. */
export interface ChangeNote {
  op: "changed" | "added" | "removed";
  what:
    | "field"
    | "shift"
    | "part"
    | "repeat"
    | "label"
    | "line"
    | "comment"
    | "chords"
    | "place"
    | "text"
    | "spacing"
    | "both";
  field?: string;
  old?: string;
  new?: string;
  old_kind?: string;
  old_chords?: string;
  new_chords?: string;
  /** The chords of the new line that stand in another place than before. */
  moved?: string;
  part?: string;
  kind?: string;
  line?: number;
  /** Which chord of its line, when the line has that chord more than once. */
  nth?: number;
  count?: number;
  chords?: boolean;
  side?: "after" | "before";
  near?: string;
  near_kind?: string;
  /** A new or deleted part: every line of it, in the chord names the card uses. */
  lines?: SheetLine[];
}

/** The sheet on one side of a change, as the person sees it. */
export type ChangedSide = Pick<SheetView, "title" | "artist" | "key" | "capo" | "sections">;

/** What changed between two texts of a sheet, for the approval card, the sheet and its history. */
export interface SheetChange {
  before: ChangedSide;
  after: ChangedSide;
  /** The chords are named as they sound: another capo gives other shapes. */
  sounding: boolean;
  /** The semitones the whole song was moved by; the notes on lines say what changed besides. */
  shift: number;
  parts: ChangedPart[];
  notes: ChangeNote[];
  same_fields: ("title" | "artist" | "key" | "capo")[];
  same_parts: number;
  /** false: the notes cannot say all of it. */
  complete: boolean;
}

/** A proposed change of a sheet. `open`: a click saves it; `changed` and `gone`: the hub would
 *  refuse the click; `saved`: as the entry `version` of the history; `closed`: refused or failed. */
export interface ProposedSheet {
  sheet_id: string;
  title: string;
  state: "open" | "changed" | "gone" | "saved" | "closed";
  version: number | null;
  change: SheetChange | null;
  proposal: AgentProposal;
}

export interface SheetVersionDetail extends SheetVersion {
  /** What changed to it from `against`; null for the first one. */
  change?: SheetChange | null;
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
