// The card of a fix that passed the workshop, on Home (WaitingCard): what it does, the files it
// touches, the test run, the diff on demand, and the roll-out (D104), whose click sends the print of
// the diff that was shown. Drawn in the trusted shell's surface (D113).
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { TrustedSurface } from "../shell/TrustedSurface";
import { diffFiles, testSummary } from "./fixDiff";
import type { WaitingFix } from "./types";

export function FixCard({
  api,
  fix,
  onDecided,
  onError,
}: {
  api: ApiClient;
  fix: WaitingFix;
  /** the roll-out is asked for; `message` says so */
  onDecided: (message: string) => void;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const roll = async (print: string) => {
    setBusy(true);
    try {
      await api.rolloutFix(fix.id, print);
      onDecided(t("home.fix.queued", { number: fix.issue?.number ?? "" }));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  };
  const print = fix.diff_sha256;
  // the click has to know: the run was red, and why that did not fail the fix
  const knownRed = fix.tests?.known_red ?? [];
  return (
    <TrustedSurface>
      <p>{fix.summary}</p>
      <ul className="fix-files" aria-label={t("home.fix.files")}>
        {diffFiles(fix.diff).map((x) => (
          <li key={x.path}>
            <code>{x.path}</code> <span className="ok-text">+{x.added}</span>{" "}
            <span className="warn-text">−{x.removed}</span>
          </li>
        ))}
      </ul>
      <p className="muted">
        {t("home.fix.tests")}: {testSummary(fix.tests?.output) ?? t("home.fix.testsPassed")}
      </p>
      {knownRed.length > 0 && (
        <p className="small" data-testid="known-red">
          {t("issues.knownRed", { count: knownRed.length })} <code>{knownRed.join(", ")}</code>
        </p>
      )}
      <details>
        <summary>{t("home.fix.diff")}</summary>
        <pre className="diff">{fix.diff}</pre>
      </details>
      <div className="dialog-actions">
        <button type="button" className="primary" disabled={busy || !print} onClick={() => print && void roll(print)}>
          {t("home.fix.rollout")}
        </button>
      </div>
    </TrustedSurface>
  );
}
