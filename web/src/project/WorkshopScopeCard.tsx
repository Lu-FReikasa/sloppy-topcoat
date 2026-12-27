import { useTranslation } from "react-i18next";
import { TrustedSurface } from "../shell/TrustedSurface";
import type { LargeTaskView } from "./types";

/** How long the hub gives the workshop scope (hub vorhaben.DAYS, D110). */
const SCOPE_DAYS = 14;

/** The card of the workshop scope (D110): the whole scope is shown before the click, in the hub's own
 *  words (#190; the catalogue text only for an older hub), and only the signed-in admin's click gives
 *  it; the hub sets branch, actions and duration. Drawn in the trusted shell's surface (D113). */
export function WorkshopScopeCard({
  large,
  busy,
  onGive,
  onRevoke,
}: {
  large: LargeTaskView["large_task"];
  busy: boolean;
  /** `language`: the one the card was read in */
  onGive: (language: "en" | "de") => void;
  onRevoke: (mandateId: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const scopeActive = large.scope?.state === "active";
  const scopeLines = {
    active: () => t("largeTask.scopeActive", { until: new Date(large.scope?.expires_at ?? "").toLocaleString(i18n.language) }),
    ended: () => t("largeTask.scopeEnded"),
    none: () => t("largeTask.scopeMissing"),
  };
  const scopeLine = scopeLines[large.scope?.state ?? "none"]();
  // the card in the GUI's language; the click names it, so the hub stores the text that was read
  const language = i18n.resolvedLanguage === "de" ? "de" : "en";

  return (
    <TrustedSurface>
      <div data-testid="workshop-scope">
        <p>
          <strong>{t("largeTask.scopeTitle")}</strong>{" "}
          {scopeLine}
        </p>
        {!scopeActive && (
          <p className="small">
            {large.scope_text?.[language] ||
              t("largeTask.scopeText", { number: large.number, title: large.title, branch: large.branch, days: SCOPE_DAYS })}
          </p>
        )}
        <div className="dialog-actions">
          {scopeActive && large.scope ? (
            <button type="button" disabled={busy} onClick={() => onRevoke(large.scope!.id)}>
              {t("largeTask.scopeRevoke")}
            </button>
          ) : (
            <button type="button" disabled={busy} onClick={() => onGive(language)}>
              {t("largeTask.scopeGive")}
            </button>
          )}
        </div>
      </div>
    </TrustedSurface>
  );
}
