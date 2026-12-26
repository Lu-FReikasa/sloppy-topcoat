import { useState } from "react";
import { fromDraft, runChanged, toDraft, type RunDraft } from "./RunFields";
import { fromInputValue, toInputValue } from "./time";
import type { ProjectNode, ProjectNodePatch, ProjectRepeatRule } from "./types";

type Unit = ProjectRepeatRule["unit"];
export type NodePatch = Omit<ProjectNodePatch, "revision">;

/** What the panel of an entry lets a person edit, as its fields hold it. */
export interface NodeDraft {
  title: string;
  body: string;
  start: string;
  due: string;
  end: string;
  priority: number;
  percent: number;
  estimate: string;
  milestone: boolean;
  run: RunDraft;
  repeat: { on: boolean; every: number; unit: Unit };
  /** Where the entry should move to; "Move" sends it, never "Save". */
  parent: string;
}
export type NodeField = keyof NodeDraft;

/** The fields as the stored entry fills them. */
export function draftOf(node: ProjectNode, zone: string): NodeDraft {
  const rule = node.repeat_rule as ProjectRepeatRule | null | undefined;
  return {
    title: node.title,
    body: node.body,
    start: toInputValue(node.start_at, zone),
    due: toInputValue(node.due_at, zone),
    end: toInputValue(node.end_at, zone),
    priority: node.priority ?? 0,
    percent: node.percent_done ?? 0,
    estimate: node.estimate_minutes == null ? "" : String(node.estimate_minutes),
    milestone: !!node.is_milestone,
    run: toDraft(node.run),
    repeat: { on: !!rule, every: rule?.every ?? 1, unit: rule?.unit ?? "week" },
    parent: node.parent_id ?? "",
  };
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Whether a save that went through carried a new value for the field. "Save" never sends where the
 *  entry should move. */
const carried = (sent: NodeDraft | null, was: NodeDraft, key: NodeField): boolean =>
  sent !== null && key !== "parent" && !same(sent[key], was[key]);

/** The draft after the entry changed on the hub, from `was` to `now`: a field nobody typed in shows
 *  the new value, a typed one stays. `sent` is what a save that went through carried; its new values
 *  are the stored ones now, also where the hub wrote them a little differently. `clashes` are the
 *  typed fields that changed on the hub as well, other than through that save. */
export function rebase(
  draft: NodeDraft,
  was: NodeDraft,
  now: NodeDraft,
  sent: NodeDraft | null = null,
): { draft: NodeDraft; clashes: NodeField[] } {
  const next = { ...draft };
  const clashes: NodeField[] = [];
  const settle = <K extends NodeField>(key: K) => {
    const typed = draft[key];
    const saved = carried(sent, was, key);
    if (same(typed, was[key]) || same(typed, now[key]) || (saved && same(typed, sent?.[key])))
      next[key] = now[key];
    else if (!saved && key !== "parent" && !same(was[key], now[key])) clashes.push(key);
  };
  for (const key of Object.keys(draft) as NodeField[]) settle(key);
  return { draft: next, clashes };
}

/** The repeat rule a unit and a count make; months and years stay on their day of the month. */
function repeatRule(every: number, unit: Unit, zone: string): ProjectRepeatRule {
  return { every, unit, mode: unit === "month" || unit === "year" ? "monthly" : "after", tz: zone };
}

/** What a save sends: only the fields that differ from the stored entry. */
export function patchOf(draft: NodeDraft, node: ProjectNode, zone: string): NodePatch {
  const patch: NodePatch = {};
  const stored = draftOf(node, zone);
  const title = draft.title.trim();
  if (title !== node.title) patch.title = title;
  if (draft.body !== node.body) patch.body = draft.body;
  if (node.kind !== "task") return patch;
  if (draft.start !== stored.start) patch.start_at = fromInputValue(draft.start, zone);
  if (draft.due !== stored.due) patch.due_at = fromInputValue(draft.due, zone);
  if (draft.end !== stored.end) patch.end_at = fromInputValue(draft.end, zone);
  if (draft.priority !== stored.priority) patch.priority = draft.priority;
  if (draft.percent !== stored.percent) patch.percent_done = draft.percent;
  const minutes = draft.estimate === "" ? null : Number(draft.estimate);
  if (minutes !== (node.estimate_minutes ?? null)) patch.estimate_minutes = minutes;
  if (draft.milestone !== stored.milestone) patch.is_milestone = draft.milestone;
  if (runChanged(draft.run, node.run)) patch.run = fromDraft(draft.run);
  const { on, every, unit } = draft.repeat;
  const changed = on ? !same(draft.repeat, stored.repeat) : stored.repeat.on;
  if (changed) patch.repeat_rule = on ? repeatRule(every, unit, zone) : null;
  return patch;
}

/** The typed state of an open entry. It outlives a change of the entry on the hub (its status, a
 *  move, a version brought back, another window's save): see {@link rebase}. */
export function useNodeDraft(node: ProjectNode, zone: string) {
  const [state, setState] = useState(() => ({
    stored: draftOf(node, zone),
    revision: node.revision,
    zone,
    draft: draftOf(node, zone),
    sent: null as NodeDraft | null,
    clashes: [] as NodeField[],
  }));
  let shown = state;
  // an answer that was overtaken by a newer one changes nothing: revisions only go up
  if (node.revision > state.revision || state.zone !== zone) {
    const stored = draftOf(node, zone);
    const { draft, clashes } = rebase(state.draft, state.stored, stored, state.sent);
    // a clash stays until the field was saved or is the stored one again; another time zone alone
    // is none
    const open = state.clashes.filter((key) => !carried(state.sent, state.stored, key));
    shown = {
      stored,
      revision: Math.max(node.revision, state.revision),
      zone,
      draft,
      sent: null,
      clashes: [...new Set([...open, ...(state.zone === zone ? clashes : [])])],
    };
    setState(shown);
  }
  const { draft } = shown;
  return {
    draft,
    clashes: shown.clashes.filter((key) => !same(draft[key], shown.stored[key])),
    set: <K extends NodeField>(key: K, value: NodeDraft[K]) =>
      setState((s) => ({ ...s, draft: { ...s.draft, [key]: value } })),
    /** A save of `draft` went through: the entry that comes back holds it. The page may have read
     *  that entry already (a live change): then what was saved is no clash. */
    markSaved: () =>
      setState((s) => ({
        ...s,
        sent: draft,
        clashes: s.clashes.filter((key) => !same(draft[key], s.stored[key])),
      })),
    /** Drops what was typed in the clashing fields. */
    takeStored: () =>
      setState((s) => ({
        ...s,
        draft: { ...s.draft, ...Object.fromEntries(s.clashes.map((key) => [key, s.stored[key]])) },
        clashes: [],
      })),
  };
}
