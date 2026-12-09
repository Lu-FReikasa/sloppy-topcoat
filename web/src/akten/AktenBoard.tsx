// D138 step 5: the person's Akten beside the conversation with Clipper (below it in a narrow
// window): new (a create card waits), in progress, waiting for the person, done. Reads again when
// something here changed a filing or an Akte, and once a minute for work that moved elsewhere.
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { AKTEN_CHANGED, type AktenBoard as Board } from "./types";

const COLUMNS = ["new", "working", "waiting", "done"] as const;
const EVERY_MS = 60_000;

export function AktenBoard({ api }: { api: ApiClient }) {
  const { t } = useTranslation();
  const [board, setBoard] = useState<Board | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = async (): Promise<void> => {
      try {
        const b = await api.aktenBoard();
        if (!alive) return;
        setBoard(b);
        setFailed(false);
      } catch {
        if (alive) setFailed(true);
      }
    };
    const reload = (): void => void load();
    void load();
    window.addEventListener(AKTEN_CHANGED, reload);
    const timer = window.setInterval(reload, EVERY_MS);
    return () => {
      alive = false;
      window.removeEventListener(AKTEN_CHANGED, reload);
      window.clearInterval(timer);
    };
  }, [api]);
  return (
    <section
      className="akten-board"
      aria-label={t("akten.board")}
      data-testid="akten-board"
    >
      {failed && !board && (
        <p className="akten-failed">{t("akten.boardFailed")}</p>
      )}
      {board &&
        COLUMNS.map((col) => (
          <div key={col} className={`akten-col akten-col-${col}`}>
            <h3>
              {t(`akten.col.${col}`)}{" "}
              <span className="akten-count">{board[col].length}</span>
            </h3>
            {board[col].length === 0 ? (
              <p className="akten-none">{t("akten.empty")}</p>
            ) : (
              <ul>
                {board[col].map((card) => (
                  <li
                    key={card.id ?? card.change_set_id ?? card.title}
                    className="akten-akte"
                  >
                    <strong>{card.title}</strong>
                    {card.ablage && (
                      <span className="akten-ablage">{card.ablage}</span>
                    )}
                    {col === "new" && (
                      <span className="akten-line">{t("akten.pending")}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
    </section>
  );
}
