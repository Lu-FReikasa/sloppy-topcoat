import { useTranslation } from "react-i18next";
import { DueText, LabelChips, PriorityMark } from "./parts";
import { turnOf, type CaseTurns, type Turn } from "./turns";
import type { ProjectNode } from "./types";

type Column = "you" | "running" | "resting" | "done";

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

/** The board: by whose turn it is, not by status (lu, 2026-12-28). A card of the person's column
 *  says what is asked and has one button. "Close" finishes a task; every other button opens the
 *  entry, where the approval stands on its own card. */
export function BoardView({
  tasks,
  turns,
  showDone,
  selectedId,
  now,
  zone,
  onClose,
  onOpen,
  onWaiting,
}: {
  tasks: ProjectNode[];
  /** What the hub says about whose turn it is; null until it answered. */
  turns: CaseTurns | null;
  showDone: boolean;
  selectedId: string | null;
  now: Date;
  zone: string;
  onClose: (task: ProjectNode) => void;
  onOpen: (id: string) => void;
  onWaiting: () => void;
}) {
  const { t } = useTranslation();
  const columns: Column[] = ["you", "running", "resting"];
  if (showDone) columns.push("done");
  const cards = tasks.map((task) => ({ task, ...turnOf(task, turns) }));
  const elsewhere = turns?.elsewhere ?? 0;

  return (
    <div className="project-board-wrap">
      {elsewhere > 0 && (
        <p>
          <button type="button" onClick={onWaiting}>
            {t("project.board.elsewhere", { count: elsewhere })}
          </button>
        </p>
      )}
      <div className="project-board">
        {columns.map((column) => {
          const inColumn = cards.filter((c) => COLUMN_OF[c.turn] === column);
          if (column === "you")
            inColumn.sort((a, b) => URGENCY.indexOf(a.turn) - URGENCY.indexOf(b.turn));
          const name = t(`project.board.columns.${column}`);
          return (
            <section key={column} className={`project-column is-${column}`} aria-label={name}>
              <header>
                <h3>
                  {name} <span className="project-muted">({inColumn.length})</span>
                </h3>
              </header>
              {inColumn.length === 0 && (
                <p className="project-muted">{t("project.boardEmpty")}</p>
              )}
              <ul>
                {inColumn.map(({ task, turn, waits_for }) => (
                  <li
                    key={task.id}
                    className={`project-card${task.id === selectedId ? " is-selected" : ""}`}
                  >
                    <button
                      type="button"
                      className="project-open"
                      data-node-id={task.id}
                      onClick={() => onOpen(task.id)}
                    >
                      <span className="project-number">{task.number}</span>{" "}
                      {task.title}
                    </button>
                    <div className="project-cardmeta">
                      {column === "you" && (
                        <span className={`project-turn is-${turn}`}>
                          {t(`project.board.tags.${turn}`)}
                        </span>
                      )}
                      {waits_for && (
                        <span className="project-muted">
                          {t("project.board.waitsFor", { number: waits_for })}
                        </span>
                      )}
                      <PriorityMark priority={task.priority} />
                      <DueText node={task} now={now} zone={zone} />
                      <LabelChips labels={task.labels} />
                      {column === "you" && (
                        <button
                          type="button"
                          className="project-turn-action"
                          aria-label={`${t(`project.board.actions.${turn}`)}: ${task.ref}`}
                          onClick={() => (turn === "look" ? onClose(task) : onOpen(task.id))}
                        >
                          {t(`project.board.actions.${turn}`)}
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
  );
}
