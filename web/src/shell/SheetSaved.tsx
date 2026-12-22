import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { sheetHistoryHref } from "../route";
import type { AgentProposal } from "../types";

/** What a saved sheet change wrote: the version it made and the one before it. */
interface SheetWrite {
  sheet: string;
  title: string;
  version: number;
  before: number;
  /** what was heard, when the request was spoken: the person did not write it */
  heard?: string;
}

/** The write of a saved sheet change; null for one that is not saved or was saved before the hub
 *  named the versions. */
export function sheetWrite(p: AgentProposal): SheetWrite | null {
  const out = p.result?.output as Partial<SheetWrite> | null | undefined;
  return out &&
    typeof out.sheet === "string" &&
    typeof out.version === "number" &&
    typeof out.before === "number"
    ? {
        sheet: out.sheet,
        title: String(out.title ?? ""),
        version: out.version,
        before: out.before,
        heard: p.result?.scope?.heard,
      }
    : null;
}

/** A saved sheet change on its card: where it stands in the sheet's history, and the undo, which
 *  brings back the version before. It is offered only while the sheet is still at this version. */
export function SheetSaved({
  api,
  saved,
  underScope,
}: {
  api: ApiClient;
  saved: SheetWrite;
  underScope: boolean;
}) {
  const { t, i18n } = useTranslation();
  const [now, setNow] = useState<"here" | "undone" | "moved" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { sheet, version, before } = saved;

  useEffect(() => {
    let current = true;
    api.sheetHistory(sheet).then(
      ({ versions }) => {
        if (!current) return;
        const newest = versions[0];
        setNow(
          newest?.number === version
            ? "here"
            : newest?.number === version + 1 && newest.restored_from === before
              ? "undone"
              : "moved",
        );
      },
      () => {
        if (current) setNow("moved"); // the sheet is in the trash or cannot be read now
      },
    );
    return () => {
      current = false;
    };
  }, [api, sheet, version, before]);

  async function undo() {
    setBusy(true);
    setError(null);
    try {
      await api.sheetRestore(sheet, before, version);
      setNow("undone");
    } catch (e) {
      const err = toActionError(e);
      if (err.code === "sheet_changed") setNow("moved");
      else if (!(e instanceof UnauthorizedError))
        setError(describeError(err, t, i18n));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="notice">
        {t("sheetScope.saved", { n: version, title: saved.title })}
        {underScope && ` ${t("sheetScope.underScope")}`}{" "}
        <a href={sheetHistoryHref(sheet)}>{t("sheetChange.openHistory")}</a>
      </p>
      {saved.heard && <p>{t("sheetScope.heard", { text: saved.heard })}</p>}
      {now === "here" && (
        <div className="dialog-actions">
          <button type="button" disabled={busy} onClick={() => void undo()}>
            {t("sheetScope.undo")}
          </button>
        </div>
      )}
      {(now === "undone" || now === "moved") && (
        <p className="muted small" role="status">
          {t(`sheetScope.${now}`)}
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}
