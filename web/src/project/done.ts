import type { ProjectNode } from "./types";

const KEY = "topcoat.cases.showDone";

/** The person's "Show done" switch, kept on this device. Off unless they turned it on. */
export function storedShowDone(): boolean {
  try {
    return window.localStorage.getItem(KEY) === "1";
  } catch {
    return false; // storage is switched off
  }
}

export function storeShowDone(on: boolean): void {
  try {
    window.localStorage.setItem(KEY, on ? "1" : "0");
  } catch {
    // the switch still works until the page is left
  }
}

/** Whether a filter asks about the status itself: then it shows what it matches. */
export function filterNamesDone(filter: string): boolean {
  return /\b(status|done)\b/i.test(filter);
}

const finished = (n: ProjectNode) =>
  n.kind === "task" && (n.status === "done" || n.status === "dropped");

/** What still asks for somebody: a task not finished, an open question, a release. */
const unfinished = (n: ProjectNode) =>
  (n.kind === "task" && !finished(n)) ||
  (n.report_kind === "question" && !n.answer && n.current !== false) ||
  n.message?.state === "awaiting_click";

/** The nodes without the finished tasks and what hangs under them (results, answers). A finished
 *  task with something unfinished below it stays, so nothing open disappears with it; so does one
 *  in `asked`, the tasks the hub says wait for the person. */
export function withoutDone(
  nodes: ProjectNode[],
  asked: ReadonlySet<string> = new Set(),
): ProjectNode[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const above = (n: ProjectNode): ProjectNode[] => {
    const out: ProjectNode[] = [];
    const seen = new Set([n.id]);
    let at: ProjectNode | undefined = n;
    for (;;) {
      const id: string | null | undefined = at.message?.in_reply_to ?? at.parent_id;
      at = id && !seen.has(id) ? byId.get(id) : undefined;
      if (!at) return out;
      seen.add(at.id);
      out.push(at);
    }
  };
  const needed = new Set<string>(asked);
  for (const n of nodes) if (unfinished(n) || asked.has(n.id)) for (const up of above(n)) needed.add(up.id);
  const gone = new Set(nodes.filter((n) => finished(n) && !needed.has(n.id)).map((n) => n.id));
  return nodes.filter(
    (n) => !gone.has(n.id) && (unfinished(n) || !above(n).some((up) => gone.has(up.id))),
  );
}
