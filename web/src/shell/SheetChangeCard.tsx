import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { sheetHistoryHref, sheetProposalHref } from "../route";
import type { ChangeNote, ProposedSheet, SheetChange } from "../sheets/types";
import type { AgentProposal } from "../types";
import { changeWords, partLine, sameWords } from "./changeWords";
import { SheetSaved, sheetWrite } from "./SheetSaved";

/** More changes than this are folded behind a line that says how many there are. */
const SHOWN = 8;
const SIGN = { removed: "−", changed: "~", added: "+" } as const;

/** What stands on the approval card of a sheet's change: what it does in words, the way back and
 *  the buttons. The words come from the hub's comparison of the two texts, the reason is the
 *  assistant's and is called that. The input and the text diff are under "technical details". */
export function SheetChangeCard({
  api,
  proposal: p,
  busy,
  inSheet = false,
  onDecide,
}: {
  api: ApiClient;
  proposal: AgentProposal;
  busy: boolean;
  /** The card stands beside the change in the sheet itself: no way there. */
  inSheet?: boolean;
  onDecide: (kind: "execute" | "refuse") => void;
}) {
  const { t, i18n } = useTranslation();
  const [seen, setSeen] = useState<ProposedSheet | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api.proposedSheet(p.id).then(
      (s) => {
        if (!current) return;
        setSeen(s);
        setFailed(null);
      },
      (err) => {
        if (current && !(err instanceof UnauthorizedError)) setFailed(describeError(toActionError(err), t, i18n));
      },
    );
    return () => {
      current = false;
    };
  }, [api, p.id, p.status, t, i18n]);

  const title = seen?.title ?? "";
  const pending = p.status === "pending";
  const change = seen?.change ?? null;
  // nothing is applied that the card does not show: in words, or as the open text diff
  const readable = seen ? change !== null : failed !== null;
  const written = p.status === "executed" ? sheetWrite(p) : null;
  const moot = seen?.state === "changed" || seen?.state === "gone";
  return (
    <>
      <div className="detail-head">
        <h3>{title ? t("sheetChange.title", { title }) : t("sheetChange.titleUnknown")}</h3>
        <span className={`badge badge-proposal-${p.status}`}>
          {t(p.status === "executed" && p.result?.scope ? "sheetScope.savedBadge" : `proposal.status.${p.status}`)}
        </span>
      </div>
      {!seen && !failed && (
        <p className="muted" role="status">
          {t("sheetChange.loading")}
        </p>
      )}
      {failed && (
        <p className="warn-text" role="alert">
          {t("sheetChange.loadFailed", { message: failed })}
        </p>
      )}
      {change && <Said change={change} done={p.status === "executed"} />}
      <p className="change-reason">{t("sheetChange.reason", { reason: p.reason })}</p>
      {pending && moot && (
        <p className="warn-text" role="status">
          {t(seen.state === "gone" ? "sheetChange.gone" : "sheetChange.moved")}
        </p>
      )}
      {pending && seen && !moot && <p className="muted small">{t("sheetChange.wayBack", { title })}</p>}
      {(pending || (p.status !== "executed" && !inSheet)) && (
        <div className="dialog-actions">
          {!inSheet && seen && change && (
            <a className="button" href={sheetProposalHref(seen.sheet_id, p.id)}>
              {t("sheetChange.look")}
            </a>
          )}
          {pending && !moot && (
            <button type="button" className="primary" disabled={busy || !readable} onClick={() => onDecide("execute")}>
              {busy ? t("sheetChange.applying") : t("sheetChange.apply")}
            </button>
          )}
          {pending && (
            <button type="button" disabled={busy} onClick={() => onDecide("refuse")}>
              {t("proposal.refuse")}
            </button>
          )}
        </div>
      )}
      {p.status === "running" && (
        <p className="notice" role="status">
          {t("sheetChange.applying")}
        </p>
      )}
      {written && <SheetSaved api={api} saved={written} underScope={Boolean(p.result?.scope)} />}
      {p.status === "executed" && !written && (
        <p className="notice" role="status">
          {seen?.version ? t("sheetChange.saved", { n: seen.version }) : t("sheetChange.savedPlain")}{" "}
          {seen && seen.version !== null && <a href={sheetHistoryHref(seen.sheet_id)}>{t("sheetChange.openHistory")}</a>}
        </p>
      )}
      {p.status === "failed" && (
        <p className="error" role="alert">
          {p.result?.error?.code === "stale" ? t("sheetChange.moved") : t("proposal.failed", { message: p.result?.error?.message ?? "" })}
        </p>
      )}
      {/* open by itself when there are no words: then it is all the card has to show */}
      <details key={String(!!change)} open={(seen !== null || failed !== null) && !change} className="proposal-preview">
        <summary>{t("sheetChange.details")}</summary>
        <p className="muted small">
          <code>{p.capability}</code>
        </p>
        <code className="event-data">{JSON.stringify(p.input)}</code>
        {p.preview && <pre className="diff">{p.preview}</pre>}
      </details>
    </>
  );
}

function Said({ change, done }: { change: SheetChange; done: boolean }) {
  const { t, i18n } = useTranslation();
  const n = change.notes.length;
  const same = sameWords(change, t, i18n.language);
  // the move of the whole song comes first, the rest is read against it
  const besides = change.shift !== 0 && n > 1;
  return (
    <section className="change-words" data-testid="sheet-change-words">
      <h4>{t(done ? "sheetChange.changed" : "sheetChange.changes", { count: n })}</h4>
      {besides && <p className="muted small">{t("sheetChange.besides")}</p>}
      {change.sounding && <p className="muted small">{t("sheetChange.sounding")}</p>}
      <Notes notes={change.notes.slice(0, SHOWN)} />
      {n > SHOWN && (
        <details>
          <summary>{t("sheetChange.more", { n })}</summary>
          <Notes notes={change.notes.slice(SHOWN)} />
        </details>
      )}
      {!change.complete && <p className="warn-text">{t("sheetChange.incomplete")}</p>}
      {same.length > 0 && (
        <>
          <h4>{t("sheetChange.same")}</h4>
          <p>{same.join(" ")}</p>
        </>
      )}
    </section>
  );
}

function Notes({ notes }: { notes: readonly ChangeNote[] }) {
  const { t } = useTranslation();
  return (
    <ul className="change-notes">
      {notes.map((n, i) => (
        <li key={i}>
          <span className={`change-op change-op-${n.op}`}>
            {SIGN[n.op]} {t(`sheetChange.op.${n.op}`)}
          </span>
          <div className="change-text">
            {changeWords(n, t)}
            {n.lines && (
              <details>
                <summary>{t("sheetChange.partLines")}</summary>
                <ul className="change-lines">
                  {n.lines.map((ln, k) => (
                    <li key={k}>{partLine(ln, t)}</li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}
