import { useEffect, useRef, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import { DueText, LabelChips, PriorityMark } from "./parts";
import { boardColumns, type CaseTurns } from "./turns";
import type { ProjectNode } from "./types";

/** A closed card makes room for the next one, so a second click of the pointer this soon after a
 *  "Close" would finish a task nobody looked at. */
const TOO_SOON_MS = 900;

/** The board: by whose turn it is, not by status (lu, 2026-12-28). A card of the person's column
 *  and of "Stuck" says what is asked and has one button. "Close" finishes a task; every other button opens what
 *  asks: the question, the message or the task, or "Waiting for you" for a proposal. */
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
  const columns = boardColumns(tasks, turns, showDone);
  const elsewhere = turns?.elsewhere ?? 0;

  // a closed card is gone with its button: the focus goes to the card that takes its place, or to
  // the column, never to the page
  const board = useRef<HTMLDivElement>(null);
  const closed = useRef<{ id: string; at: number; next: string | null } | null>(null);
  useEffect(() => {
    const last = closed.current;
    if (!last?.id || document.activeElement !== document.body) return;
    const cards = [...(board.current?.querySelectorAll<HTMLElement>("[data-node-id]") ?? [])];
    if (cards.some((el) => el.dataset.nodeId === last.id)) return;
    last.id = "";
    const next = cards.find((el) => el.dataset.nodeId === last.next);
    (next ?? board.current?.querySelector<HTMLElement>(".project-column"))?.focus({
      preventScroll: true,
    });
  }, [tasks, turns]);
  const close = (task: ProjectNode, next: ProjectNode | undefined, click: MouseEvent) => {
    const at = click.timeStamp;
    if (click.detail > 0 && closed.current && at - closed.current.at < TOO_SOON_MS) return;
    closed.current = { id: task.id, at, next: next?.id ?? null };
    onClose(task);
  };

  return (
    <div className="project-board-wrap">
      {elsewhere > 0 && (
        <p>
          <button type="button" onClick={onWaiting}>
            {t("project.board.elsewhere", { count: elsewhere })}
          </button>
        </p>
      )}
      <div className="project-board" ref={board}>
        {columns.map(({ name: column, cards }) => {
          const name = t(`project.board.columns.${column}`);
          return (
            <section
              key={column}
              className={`project-column is-${column}`}
              aria-label={name}
              tabIndex={-1}
            >
              <header>
                <h3>
                  {name} <span className="project-muted">({cards.length})</span>
                </h3>
              </header>
              {cards.length === 0 && (
                <p className="project-muted">{t("project.boardEmpty")}</p>
              )}
              <ul>
                {cards.map(({ task, turn, waits_for, entry }, at) => (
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
                      {(column === "you" || column === "stuck") && (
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
                      {(column === "you" || column === "stuck") && (
                        <button
                          type="button"
                          className="project-turn-action"
                          aria-label={`${t(`project.board.actions.${turn}`)}: ${task.ref}`}
                          onClick={(e) =>
                            turn === "look"
                              ? close(task, (cards[at + 1] ?? cards[at - 1])?.task, e)
                              : turn === "click" && !entry
                                ? onWaiting()
                                : onOpen(entry ?? task.id)
                          }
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
