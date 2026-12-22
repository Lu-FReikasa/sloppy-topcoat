import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { askConfirm } from "../components/askConfirm";
import { Dialog } from "../components/Dialog";
import { describeError, toActionError } from "../errors";
import type { TrashedSheet } from "./types";

/** The sheet deleted last on this page: the library offers its undo. Kept outside the page, which
 *  both shells mount afresh for a new address. */
export interface Deleted {
  id: string;
  title: string;
}
let last: Deleted | null = null;
export const lastDeleted = (): Deleted | null => last;
export const setLastDeleted = (d: Deleted | null): void => {
  last = d;
};

/** The deleted sheets: take one back with its history, or delete it for good. */
export function TrashDialog({
  api,
  sheets,
  onChanged,
  onClose,
}: {
  api: ApiClient;
  sheets: TrashedSheet[];
  onChanged: () => void;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = (call: Promise<unknown>) => {
    setBusy(true);
    setError("");
    call
      .catch((e: unknown) => setError(describeError(toActionError(e), t, i18n)))
      .finally(() => {
        setBusy(false);
        onChanged();
      });
  };
  const purge = async (s: TrashedSheet) => {
    if (await askConfirm(t("sheets.trash.purgeConfirm", { title: s.title }))) run(api.sheetPurge(s.id));
  };
  return (
    <Dialog title={t("sheets.trash.title")} onClose={onClose}>
      <p className="muted small">{t("sheets.trash.hint")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {sheets.length === 0 && <p>{t("sheets.trash.empty")}</p>}
      <ul className="sheets-trash" data-testid="sheets-trash">
        {sheets.map((s) => (
          <li key={s.id}>
            <div>
              <strong>{s.title}</strong>
              <div className="muted small">
                {[s.artist, s.version_note].filter(Boolean).map((x) => `${x} · `)}
                <span className="sheet-version-when">
                  {t("sheets.trash.deleted", { when: new Date(s.deleted_at).toLocaleString(i18n.language, { dateStyle: "medium", timeStyle: "short" }) })}
                </span>
              </div>
            </div>
            <div className="sheet-history-actions">
              <button type="button" disabled={busy} onClick={() => run(api.sheetUndelete(s.id))}>
                {t("sheets.trash.restore")}
              </button>
              <button type="button" className="link-button small" disabled={busy} onClick={() => void purge(s)}>
                {t("sheets.trash.purge")}
              </button>
            </div>
          </li>
        ))}
      </ul>
      <div className="dialog-actions">
        <button type="button" className="link-button" onClick={onClose}>
          {t("sheets.close")}
        </button>
      </div>
    </Dialog>
  );
}
