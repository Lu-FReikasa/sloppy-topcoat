import type { Translate } from "../i18n/translate";
import type { InboxItem, LabFindingRef } from "../types";

/** A lab digest item (D133): its button starts one admin task that looks into its findings. */
export const LAB_FINDING = "lab_finding";

/** Machines named in a title before it says "N machines" instead. */
const TITLE_NODES = 3;

function findingsOf(item: InboxItem): LabFindingRef[] {
  const list = item.ref.findings;
  return Array.isArray(list)
    ? list.filter((f) => f && typeof f === "object")
    : [];
}

/** All findings carry the parts the inbox writes in the person's language (#695); items made
 *  before that keep the hub's English text. */
function translatable(item: InboxItem): boolean {
  const list = findingsOf(item);
  return (
    list.length > 0 &&
    typeof item.ref.total === "number" &&
    list.every((f) => f.params && typeof f.params === "object")
  );
}

function str(value: unknown): string {
  return value === undefined || value === null ? "" : String(value);
}

/** One finding as a line: the machine, then what was found. */
function lineOf(f: LabFindingRef, t: Translate): string {
  const p = f.params ?? {};
  const kind = str(f.kind);
  const event = str(p.event);
  const text = t(`inbox.lab.line.${kind}`, {
    defaultValue: `${kind}: ${str(f.text)}`,
    label: str(p.label),
    count: str(p.count),
    usual: str(p.usual),
    component: str(p.component),
    event: event ? t(`inbox.lab.event.${event}`, { defaultValue: event }) : "",
    problem: str(p.problem),
    monitor: str(p.monitor),
  });
  return `${str(f.node)}: ${text}`;
}

/** The title of a lab digest item in the person's language, or the hub's own for an old item. */
export function labTitle(item: InboxItem, t: Translate): string {
  if (!translatable(item)) return item.title;
  const total = item.ref.total ?? 0;
  const nodes = [...new Set(findingsOf(item).map((f) => str(f.node)))].sort();
  const where =
    nodes.length <= TITLE_NODES
      ? nodes.join(", ")
      : t("inbox.lab.machines", { count: nodes.length });
  return total === 1
    ? t("inbox.lab.titleOne", { nodes: where })
    : t("inbox.lab.titleMany", { count: total, nodes: where });
}

/** The summary of a lab digest item: one line per finding shown, then how many more there are. */
export function labSummary(item: InboxItem, t: Translate): string {
  if (!translatable(item)) return item.summary;
  const list = findingsOf(item);
  const lines = list.map((f) => lineOf(f, t));
  const more = (item.ref.total ?? 0) - list.length;
  if (more > 0) lines.push(t("inbox.lab.more", { count: more }));
  return lines.join("\n");
}
