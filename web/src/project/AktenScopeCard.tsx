import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { TrustedSurface } from "../shell/TrustedSurface";
import type { ProjectMandate } from "./types";

/** The Akten scope of an Ablage (hub D146): with one click the person lets agents edit the entries
 *  of the Ablage's open Akten and add reports without a card, each change with a reason in the
 *  Akte's Verlauf. The card shows the whole scope before the click; the active one can be revoked.
 *  An approval card, so drawn in the trusted shell's surface (D113). */
export function AktenScopeCard({
  api,
  ablageId,
  ablageTitle,
  onError,
}: {
  api: ApiClient;
  ablageId: string;
  ablageTitle: string;
  onError: (message: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const [scopes, setScopes] = useState<ProjectMandate[] | null>(null);
  const [days, setDays] = useState(30);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  const fetchScopes = useCallback(
    async () =>
      (await api.projectMandates(ablageId)).mandates.filter(
        (m) => m.target === "akten",
      ),
    [api, ablageId],
  );

  const load = useCallback(async () => {
    try {
      setScopes(await fetchScopes());
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }, [fetchScopes, onError]);

  // the first load sets state only in the promise's callback, never in the effect's body
  // (react-hooks/set-state-in-effect failed the workshop's web gate)
  useEffect(() => {
    let live = true;
    fetchScopes().then(
      (found) => {
        if (live) setScopes(found);
      },
      (e: unknown) => onError(e instanceof Error ? e.message : String(e)),
    );
    return () => {
      live = false;
    };
  }, [fetchScopes, onError]);

  const act = async (run: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await run();
      await load();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (scopes === null) return null;
  const current = scopes.find((m) => m.state === "active");
  const date = (iso: string) =>
    new Date(iso).toLocaleDateString(i18n.language, {
      day: "numeric",
      month: "long",
      year: "numeric",
    });

  return (
    <TrustedSurface>
      <section aria-label={t("project.aktenScope.title")}>
        <h3>{t("project.aktenScope.title")}</h3>
        <p>{t("project.aktenScope.covers", { ablage: ablageTitle })}</p>
        <p className="muted small">{t("project.aktenScope.notCovered")}</p>
        {current ? (
          <>
            <p className="notice" role="status">
              {t("project.aktenScope.active", {
                date: date(current.expires_at),
                count: current.uses,
              })}{" "}
              {current.text && <q>{current.text}</q>}
            </p>
            <div className="dialog-actions">
              <button
                type="button"
                disabled={busy}
                onClick={() => act(() => api.revokeProjectMandate(current.id))}
              >
                {t("project.mandateRevoke")}
              </button>
            </div>
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act(() => api.giveAktenScope(ablageId, { days, text }));
            }}
          >
            <label>
              {t("project.aktenScope.purpose")}
              <input
                value={text}
                maxLength={2000}
                onChange={(e) => setText(e.target.value)}
              />
            </label>
            <label>
              {t("project.mandateDays")}
              <input
                type="number"
                min={1}
                max={90}
                value={days}
                onChange={(e) => setDays(Number(e.target.value) || 30)}
              />
            </label>
            <div className="dialog-actions">
              <button type="submit" disabled={busy}>
                {t("project.aktenScope.give")}
              </button>
            </div>
          </form>
        )}
      </section>
    </TrustedSurface>
  );
}
