import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { SheetDetail } from "./types";

// The saves of remembered transpositions still on their way, per sheet. They run one after the
// other, so the last click is the one kept, and a read of the remembered key waits for them: leaving
// the stage (or paging back to a song) right after a click must not open the song in the old key.
const pendingTranspose = new Map<string, Promise<void>>();

/** Resolves once the sheet's remembered transposition has been saved (at once if none is pending). */
export function transposeSaved(id: string): Promise<void> {
  return pendingTranspose.get(id) ?? Promise.resolve();
}

/** Saves a sheet's remembered transposition (`view_transpose`). The view changes at once; the save
 *  runs behind it. */
export function useRememberedTranspose(api: ApiClient, onError: (e: unknown) => void) {
  return useCallback(
    (id: string, n: number) => {
      const next = transposeSaved(id)
        .then(() => api.sheetUpdate(id, { view_transpose: n }))
        .then(() => undefined, onError);
      pendingTranspose.set(id, next);
      void next.then(() => {
        if (pendingTranspose.get(id) === next) pendingTranspose.delete(id);
      });
    },
    [api, onError],
  );
}

function signed(n: number): string {
  return n > 0 ? `+${n}` : String(n);
}

/** "+2 from G" after the key, while the sheet is shown transposed. */
export function TransposedFrom({ view }: { view: SheetDetail["view"] }) {
  const { t } = useTranslation();
  if (!view.transpose || !view.original_key) return null;
  return (
    <span className="sheet-transposed" data-testid="sheet-transposed">
      {" "}
      ({t("sheets.transposedFrom", { n: signed(view.transpose), key: view.original_key })})
    </span>
  );
}

/** − / the semitones / + and the way back to the original key. Each change is remembered for the
 *  sheet (per person) and opens it so next time, in the editor, the stage, setlists and print. */
export function TransposeControl({
  value,
  original,
  onChange,
  className = "",
  disabled = false,
}: {
  value: number;
  original: string | null;
  onChange: (n: number) => void;
  className?: string;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className={`sheet-switch sheet-transpose-group ${className}`.trim()} role="group" aria-label={t("sheets.transpose")}>
      <button type="button" onClick={() => onChange(Math.max(-11, value - 1))} disabled={disabled || value <= -11} aria-label={t("sheets.down")} title={t("sheets.down")}>
        −
      </button>
      <span className="sheet-transpose" data-testid="sheet-transpose">
        {signed(value)}
      </span>
      <button type="button" onClick={() => onChange(Math.min(11, value + 1))} disabled={disabled || value >= 11} aria-label={t("sheets.up")} title={t("sheets.up")}>
        +
      </button>
      <button
        type="button"
        className="sheet-transpose-reset"
        onClick={() => onChange(0)}
        disabled={disabled || value === 0}
        title={original ? t("sheets.resetKeyTitle", { key: original }) : undefined}
        data-testid="sheet-transpose-reset"
      >
        {t("sheets.resetKey")}
      </button>
    </div>
  );
}
