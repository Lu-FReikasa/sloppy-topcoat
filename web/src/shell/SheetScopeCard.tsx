import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import type { SheetScopeState } from "../sheets/types";
import { TrustedSurface } from "./TrustedSurface";

/** What counts as asking for a change; the hub's sheet_scope.py decides. */
const CASES = ["named", "goOn", "handed", "spoken"] as const;

/** The scope for sheet changes (D150) in Settings, Approvals: the whole of it before the click that
 *  gives it, and the button that takes it back. An approval card, so part of the trusted shell. */
export function SheetScopeCard({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const [state, setState] = useState<SheetScopeState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api.sheetScope().then(
      (s) => {
        if (current) setState(s);
      },
      (e: unknown) => {
        if (current && !(e instanceof UnauthorizedError))
          setError(describeError(toActionError(e), t, i18n));
      },
    );
    return () => {
      current = false;
    };
  }, [api, t, i18n]);

  async function act(call: () => Promise<SheetScopeState>) {
    setBusy(true);
    setError(null);
    try {
      setState(await call());
    } catch (e) {
      if (!(e instanceof UnauthorizedError))
        setError(describeError(toActionError(e), t, i18n));
    } finally {
      setBusy(false);
    }
  }

  const scope = state?.scope;
  // given before the later cases existed: it does not grow, the person clicks again
  const older = scope != null && scope.covers < (state?.covers ?? 0);
  return (
    <div data-setting="approvals-sheets">
      <TrustedSurface>
        <article className="proposal" data-testid="sheet-scope">
          <h3>{t("sheetScope.title")}</h3>
          <p>{t("sheetScope.covers")}</p>
          <ul>
            {CASES.map((c) => (
              <li key={c}>{t(`sheetScope.cases.${c}`)}</li>
            ))}
          </ul>
          <p>{t("sheetScope.checks")}</p>
          <p>{t("sheetScope.notCovered")}</p>
          {state && !scope && (
            <>
              <p className="muted small">
                {t("sheetScope.days", { count: state.days })}
              </p>
              <div className="dialog-actions">
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() => void act(() => api.giveSheetScope())}
                >
                  {t("sheetScope.give", { count: state.days })}
                </button>
              </div>
            </>
          )}
          {scope && (
            <>
              <p className="notice" role="status">
                {t("sheetScope.active", {
                  date: formatDateTime(scope.expires_at, i18n.language),
                })}{" "}
                {t("sheetScope.uses", { count: scope.uses })}
              </p>
              {older && <p className="notice">{t("sheetScope.older")}</p>}
              <div className="dialog-actions">
                {older && (
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={() => void act(() => api.giveSheetScope())}
                  >
                    {t("sheetScope.widen", { count: state?.days ?? 0 })}
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void act(() => api.revokeSheetScope())}
                >
                  {t("sheetScope.revoke")}
                </button>
              </div>
            </>
          )}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </article>
      </TrustedSurface>
    </div>
  );
}
