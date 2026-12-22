import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { chatHref } from "../route";
import { lineClass } from "../scheduling/PolicyHistoryPanel";
import { ChangeView } from "./ChangeView";
import type { SheetVersion, SheetVersionDetail } from "./types";

/** What one entry shows: what it changed, or what restoring it would change now. */
type Against = "before" | "now";

/** The history of the open sheet, newest first: who changed it, when and why, each change as a
 *  diff, and a button that brings that text back (as a new entry). Not the "Versions" tab: those
 *  are other arrangements of the song, sheets of their own. */
export function History({
  api,
  id,
  version,
  onRestored,
}: {
  api: ApiClient;
  id: string;
  /** The version the open sheet has: the list is read again when it changes. */
  version: number;
  onRestored: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [entries, setEntries] = useState<SheetVersion[] | null>(null);
  const [loads, setLoads] = useState(0);
  const [open, setOpen] = useState<{ number: number; against: Against } | null>(null);
  // the diff with the choice it belongs to: a slow answer for another one is not shown
  const [shown, setShown] = useState<{ for: object; data: SheetVersionDetail } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const now = entries?.[0]?.number;

  useEffect(() => {
    let current = true;
    api.sheetHistory(id).then(
      (r) => current && setEntries(r.versions),
      (e) => current && setError(describeError(toActionError(e), t, i18n)),
    );
    return () => {
      current = false;
    };
  }, [api, id, version, loads, t, i18n]);

  useEffect(() => {
    if (!open || now === undefined) return;
    let current = true;
    // "now": from the sheet as it is to that text, which is what a restore does
    api.sheetVersion(id, open.number, open.against === "now" ? now : undefined).then(
      (data) => current && setShown({ for: open, data }),
      (e) => current && setError(describeError(toActionError(e), t, i18n)),
    );
    return () => {
      current = false;
    };
  }, [api, id, open, now, t, i18n]);

  const choose = (next: { number: number; against: Against } | null) => {
    setError("");
    setOpen(next);
  };
  const restore = (number: number) => {
    if (now === undefined) return;
    setBusy(true);
    setError("");
    api
      .sheetRestore(id, number, now)
      .then(
        () => {
          setOpen(null);
          onRestored();
        },
        (e) => {
          const err = toActionError(e);
          const moved = err.code === "sheet_changed";
          setError(moved ? t("sheets.history.changed") : describeError(err, t, i18n));
          if (moved) onRestored();
        },
      )
      .finally(() => {
        setBusy(false);
        setLoads((n) => n + 1);
      });
  };

  const who = (e: SheetVersion) =>
    e.author === "restore"
      ? t("sheets.history.restored", { n: e.restored_from })
      : e.author === "hub" && !e.reason
        ? t("sheets.history.start")
        : t(`sheets.history.author.${e.author}`);
  const when = (e: SheetVersion) => new Date(e.at).toLocaleString(i18n.language, { dateStyle: "medium", timeStyle: "short" });

  return (
    <div className="sheet-history" data-testid="sheet-history">
      <p className="muted small">{t("sheets.history.hint")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!entries && !error && <p className="muted">{t("sheets.loading")}</p>}
      <ol>
        {entries?.map((e) => {
          const isOpen = open?.number === e.number;
          return (
            <li key={e.number}>
              <div className="sheet-history-head">
                <strong>{t("sheets.history.entry", { n: e.number })}</strong>
                {e.number === now && <span className="sheets-badge">{t("sheets.history.now")}</span>}
                <span className="sheet-version-when">{when(e)}</span>
                <span>{who(e)}</span>
                {e.conversation_id && <a href={chatHref(e.conversation_id)}>{t("sheets.history.chat")}</a>}
              </div>
              {e.reason && <p className="sheet-history-reason">{e.reason}</p>}
              <p className="muted small sheet-history-facts">
                {[e.title, e.artist, e.key, e.capo ? t("sheets.capoN", { n: e.capo }) : "", e.version_note].filter(Boolean).join(" · ")}
              </p>
              <div className="sheet-history-actions">
                <button type="button" aria-expanded={isOpen} onClick={() => choose(isOpen ? null : { number: e.number, against: "before" })}>
                  {t(e.number === 1 ? "sheets.history.showText" : "sheets.history.show")}
                </button>
                {e.number !== now && (
                  <button type="button" disabled={busy} onClick={() => restore(e.number)}>
                    {t("sheets.history.restore")}
                  </button>
                )}
              </div>
              {isOpen && open && (
                <div className="sheet-history-change">
                  {e.number !== now && (
                    <div className="sheet-switch" role="group" aria-label={t("sheets.history.compareLabel")}>
                      {(["before", "now"] as const).map((a) => (
                        <button key={a} type="button" aria-pressed={open.against === a} onClick={() => choose({ number: e.number, against: a })}>
                          {t(a === "now" ? "sheets.history.againstNow" : e.number === 1 ? "sheets.history.text" : "sheets.history.againstBefore")}
                        </button>
                      ))}
                    </div>
                  )}
                  {shown?.for === open && <Change data={shown.data} />}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function Change({ data }: { data: SheetVersionDetail }) {
  const { t } = useTranslation();
  if (data.against === null) return <pre className="sheet-chordpro">{data.chordpro}</pre>;
  if (data.diff.length === 0) return <p className="muted">{t("sheets.history.sameText")}</p>;
  if (!data.change) return <TextDiff diff={data.diff} />;
  return (
    <>
      <ChangeView change={data.change} />
      <details>
        <summary className="small">{t("sheetChange.view.diff")}</summary>
        <TextDiff diff={data.diff} />
      </details>
    </>
  );
}

function TextDiff({ diff }: { diff: readonly string[] }) {
  return (
    <pre className="report-diff" data-testid="sheet-history-diff">
      {diff.map((line, i) =>
        // a hunk's line numbers say nothing here: a gap between two places does
        line.startsWith("@@") ? (
          i > 0 && <div key={i}>…</div>
        ) : (
          <div key={i} className={lineClass(line)}>
            {line}
          </div>
        ),
      )}
    </pre>
  );
}
