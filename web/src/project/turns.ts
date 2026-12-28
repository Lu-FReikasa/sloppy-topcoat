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

/** The built-in view "Waiting for an answer" is the board: its filter only knew unanswered
 *  questions, and so it showed nothing of what waits for the person. */
export function isForYou(view: ProjectSavedView): boolean {
  return view.builtin && view.title === "Waiting for an answer";
}
