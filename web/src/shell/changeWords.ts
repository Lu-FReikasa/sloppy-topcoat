import type { TFunction } from "i18next";
import type { ChangeNote, SheetChange } from "../sheets/types";

/** The parts of a song the texts know by name (`sheets.kind.*`). */
const KINDS: ReadonlySet<string> = new Set([
  "intro", "verse", "pre_chorus", "chorus", "bridge", "solo", "riff", "interlude", "outro", "tab", "other",
]);
/** The hub's name for a part the sheet gives no name to (`_default_label`). */
const UNNAMED = "Other";

const FIELDS: ReadonlySet<string> = new Set(["title", "artist", "key", "capo"]);

export function kindName(kind: string | undefined, t: TFunction): string {
  return t(`sheets.kind.${kind !== undefined && KINDS.has(kind) ? kind : "other"}`);
}

export function partName(label: string | undefined, kind: string | undefined, t: TFunction): string {
  return label && label !== UNNAMED ? label : kindName(kind, t);
}

function fieldName(field: string, t: TFunction): string {
  return FIELDS.has(field) ? t(`sheetChange.field.${field}`) : field;
}

/** A change in one sentence of the person's language. The hub found it by comparing the two texts;
 *  no word of it comes from the model. */
export function changeWords(n: ChangeNote, t: TFunction): string {
  switch (n.what) {
    case "shift":
      return shiftWords(n, t);
    case "field":
      return fieldWords(n, t);
    case "part":
    case "repeat":
    case "label":
      return partWords(n, t);
    default:
      return t("sheetChange.words.at", {
        part: partName(n.part, n.kind, t),
        line: n.line ?? "?",
        what: lineWords(n, t),
      });
  }
}

function shiftWords(n: ChangeNote, t: TFunction): string {
  const by = n.count ?? 0;
  const what = t(`sheetChange.words.${by < 0 ? "down" : "up"}`, { count: Math.abs(by) });
  return n.old && n.new ? t("sheetChange.words.keys", { what, old: n.old, new: n.new }) : what;
}

function fieldWords(n: ChangeNote, t: TFunction): string {
  const field = fieldName(n.field ?? "", t);
  if (n.field === "capo") {
    const at = (v: string | undefined) => (v ? t("sheetChange.capoAt", { n: v }) : t("sheetChange.none"));
    return t("sheetChange.words.capo", { old: at(n.old), new: at(n.new) });
  }
  if (n.op === "added") return t("sheetChange.words.fieldAdded", { field, new: n.new });
  if (n.op === "removed") return t("sheetChange.words.fieldRemoved", { field, old: n.old });
  const or = (v: string | undefined) => v || t("sheetChange.none");
  return t("sheetChange.words.fieldChanged", { field, old: or(n.old), new: or(n.new) });
}

function partWords(n: ChangeNote, t: TFunction): string {
  const part = partName(n.part, n.kind, t);
  if (n.what === "label") {
    const [oldKind, newKind] = [kindName(n.old_kind, t), kindName(n.kind, t)];
    if (n.old === n.new) return t("sheetChange.words.kind", { part, old: oldKind, new: newKind });
    const key = n.old_kind === n.kind ? "renamed" : "renamedKind";
    return t(`sheetChange.words.${key}`, { old: partName(n.old, n.old_kind, t), new: part, oldKind, newKind });
  }
  if (n.op === "changed") return t("sheetChange.words.repeat", { part });
  const what =
    n.what === "repeat"
      ? t("sheetChange.words.again")
      : t(`sheetChange.words.${n.chords ? "lines" : "linesPlain"}`, { count: n.count ?? 0 });
  if (!n.side) return t("sheetChange.words.unplaced", { part, what });
  const place = t(`sheetChange.words.${n.side}`, { near: partName(n.near, n.near_kind, t) });
  return t("sheetChange.words.placed", { part, place, what });
}

function lineWords(n: ChangeNote, t: TFunction): string {
  const say = (key: string, more: Record<string, unknown> = {}) =>
    t(`sheetChange.words.${key}`, { old: n.old, new: n.new, ...more });
  switch (n.what) {
    case "line":
      return wholeLine((n.op === "added" ? n.new : n.old) ?? "", (n.op === "added" ? n.new_chords : n.old_chords) ?? "", t);
    case "comment":
      return n.op === "changed" ? say("comment") : say("commentOnly", { text: n.op === "added" ? n.new : n.old });
    case "chords":
      return chordWords(n, t);
    case "place":
      return say("place", { new: n.new_chords });
    case "both": {
      const or = (v: string | undefined) => v || t("sheetChange.words.noChords");
      return say("both", { oldChords: or(n.old_chords), newChords: or(n.new_chords) });
    }
    default:
      return say(n.what);
  }
}

function wholeLine(text: string, chords: string, t: TFunction): string {
  const said = text.trim();
  const key = said ? (chords ? "lineBoth" : "lineText") : chords ? "lineChords" : "lineEmpty";
  return t(`sheetChange.words.${key}`, { text: said, chords });
}

function chordWords(n: ChangeNote, t: TFunction): string {
  const chords = { old: n.old_chords, new: n.new_chords, nth: n.nth };
  const key = !n.old_chords ? "chordsAdded" : !n.new_chords ? "chordsRemoved" : n.nth ? "chordNth" : n.count === 1 ? "chord" : "chords";
  return t(`sheetChange.words.${key}`, chords);
}

/** What the change leaves alone, in words: the facts of the head, and how many parts (of a song that
 *  moved as a whole: those that are the same after the move). */
export function sameWords(c: SheetChange, t: TFunction, language: string): string[] {
  const fields = c.same_fields.map((f) => fieldName(f, t));
  const list = new Intl.ListFormat(language, { type: "conjunction" }).format(fields);
  return [fields.length > 0 ? `${list}.` : "", c.same_parts > 0 ? t(`sheetChange.${c.shift ? "movedParts" : "sameParts"}`, { count: c.same_parts }) : ""].filter(Boolean);
}
