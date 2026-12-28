import type { ProjectNode, ProjectSavedView } from "./types";

/** Whose turn it is on a task, as the hub says it (hub turns.py). */
export type Turn = "click" | "answer" | "running" | "stuck" | "look" | "idle" | "done";

export interface TaskTurn {
  turn: Turn;
  /** the number of the unfinished entry an idle task waits for */
  waits_for: string | null;
}

export interface CaseTurns {
  turns: Record<string, TaskTurn>;
  /** what waits for the person in this Akte and belongs to no task */
  elsewhere: number;
}

/** A task's turn: the hub's word, and until it is there (or for a task it does not know yet) what
 *  the status alone says. A finished task is finished, whatever an older answer said. */
export function turnOf(task: ProjectNode, known: CaseTurns | null): TaskTurn {
  const told = known?.turns[task.id];
  const finished = task.status === "done" || task.status === "dropped";
  if (told && (!finished || told.turn === "click" || told.turn === "answer")) return told;
  const turn: Turn = finished
    ? "done"
    : task.status === "in_progress"
      ? "running"
      : task.status === "blocked"
        ? "stuck"
        : task.status === "in_review"
          ? "look"
          : "idle";
  return { turn, waits_for: null };
}

/** The tasks that wait for the person's click or answer, whatever their status says. */
export function askedTasks(known: CaseTurns | null): Set<string> {
  return new Set(
    Object.entries(known?.turns ?? {})
      .filter(([, told]) => told.turn === "click" || told.turn === "answer")
      .map(([id]) => id),
  );
}

export type Column = "you" | "running" | "resting" | "done";

const COLUMN_OF: Record<Turn, Column> = {
  click: "you",
  answer: "you",
  stuck: "you",
  look: "you",
  running: "running",
  idle: "resting",
  done: "done",
};

/** The order in the person's column: what a click releases first, what is only to be read last. */
const URGENCY: readonly Turn[] = ["click", "answer", "stuck", "look"];

/** The columns of the board with their cards, both in the order they are shown. */
export function boardColumns(tasks: ProjectNode[], turns: CaseTurns | null, showDone: boolean) {
  const cards = tasks.map((task) => ({ task, ...turnOf(task, turns) }));
  const names: Column[] = ["you", "running", "resting"];
  if (showDone) names.push("done");
  return names.map((name) => ({
    name,
    cards: cards
      .filter((c) => COLUMN_OF[c.turn] === name)
      .sort((a, b) => URGENCY.indexOf(a.turn) - URGENCY.indexOf(b.turn)),
  }));
}

/** The built-in view "Waiting for an answer" is the board: its filter only knew unanswered
 *  questions, and so it showed nothing of what waits for the person. */
export function isForYou(view: ProjectSavedView): boolean {
  return view.builtin && view.title === "Waiting for an answer";
}
