// The scope cards of an issue (IssuePanel): the tries of its investigation and the self-tests of its
// drafts. Each shows its whole scope before the click, and the click is the only way the mandate comes
// to be. Drawn in the trusted shell's surface (D113).
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { TrustedSurface } from "../shell/TrustedSurface";
import type { ProjectMandate } from "./types";

interface CardProps {
  api: ApiClient;
  issueId: string;
  busy: boolean;
  /** runs a click's call, then reads the issue again */
  act: (run: () => Promise<unknown>) => Promise<void>;
}

/** The tries of the investigation (hub issue_probes.py, D83). */
export function ProbeScopeCard({
  api,
  issueId,
  mandate,
  scopes,
  busy,
  act,
}: CardProps & {
  mandate: ProjectMandate | null;
  /** what it covers, in the hub's words, per GUI language; without the text there is no card */
  scopes: Partial<Record<"en" | "de", string>>;
}) {
  const { t, i18n } = useTranslation();
  // the card in the GUI's language; the click names it, so the hub stores the text that was read
  const language = i18n.resolvedLanguage === "de" ? "de" : "en";
  const scope = scopes[language];
  if (!scope) return null;
  return (
    <TrustedSurface>
      <div data-testid="issue-probes">
        <p>
          <strong>{t("issues.probes")}</strong>{" "}
          {mandate ? t("issues.probesActive", { until: new Date(mandate.expires_at).toLocaleString(), uses: mandate.uses }) : ""}
        </p>
        <p className="small">{scope}</p>
        <div className="dialog-actions">
          {mandate ? (
            <button type="button" disabled={busy} onClick={() => void act(() => api.revokeProjectMandate(mandate.id))}>
              {t("issues.probesRevoke")}
            </button>
          ) : (
            <button type="button" disabled={busy} onClick={() => void act(() => api.allowProbes(issueId, language))}>
              {t("issues.probesAllow")}
            </button>
          )}
        </div>
      </div>
    </TrustedSurface>
  );
}

/** The self-tests of this issue (hub fix_selftest.py, D144): what they cover and what they never
 *  cover. */
export function SelfTestScopeCard({
  api,
  issueId,
  selfTest,
  busy,
  act,
}: CardProps & {
  selfTest: NonNullable<Awaited<ReturnType<ApiClient["issueFixes"]>>["selftest"]>;
}) {
  const { t } = useTranslation();
  return (
    <TrustedSurface>
      <div data-testid="issue-selftest">
        <p>
          <strong>{t("issues.selfTest")}</strong>{" "}
          {selfTest.mandate
            ? t("issues.selfTestActive", {
                until: new Date(selfTest.mandate.expires_at).toLocaleString(),
                uses: selfTest.mandate.uses,
              })
            : ""}
        </p>
        <p className="small">
          {t("issues.selfTestScope", { repo: selfTest.repo, branch: selfTest.branch, days: selfTest.days })}
        </p>
        <div className="dialog-actions">
          {selfTest.mandate ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void act(() => api.revokeProjectMandate(selfTest.mandate!.id))}
            >
              {t("issues.selfTestRevoke")}
            </button>
          ) : (
            <button type="button" disabled={busy} onClick={() => void act(() => api.allowSelfTests(issueId))}>
              {t("issues.selfTestAllow")}
            </button>
          )}
        </div>
      </div>
    </TrustedSurface>
  );
}
