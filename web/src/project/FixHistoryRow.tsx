// One row of an issue's fix history (#180, IssuePanel): state, fingerprint and reason in view, the
// output folded; a row that stands for several equal attempts says how many and keeps the older ones
// folded. Its clicks apply a draft in the workshop (D103), roll a passed fix out with the print of the
// diff that was shown (D104) and discard an attempt. Drawn in the trusted shell's surface (D113).
import { useTranslation } from "react-i18next";
import { formatInt } from "../format";
import { TrustedSurface } from "../shell/TrustedSurface";
import { summarizeTestOutput } from "../summaries";
import { FixFilm } from "./FixFilm";
import { fixReason, shortPrint, type FixRow } from "./fixHistory";
import type { FixFilmData } from "./types";

const DISCARDABLE = new Set(["draft", "failed", "passed", "refused", "rolled_back"]);

export function FixHistoryRow({
  row,
  isAdmin,
  busy,
  onApply,
  onRollout,
  onDiscard,
  onWithdraw,
  loadFilm,
}: {
  row: FixRow;
  isAdmin: boolean;
  busy: boolean;
  onApply: (id: string) => void;
  onRollout: (id: string, diffSha256: string) => void;
  onDiscard: (id: string) => void;
  onWithdraw: (id: string) => void;
  loadFilm: (id: string) => Promise<FixFilmData>;
}) {
  const { t } = useTranslation();
  const f = row.fix;
  const print = shortPrint(f.failure_print);
  const reason = fixReason(f);
  // the whole error goes into the fold only when the one sentence above leaves something out
  const fullError = f.error && f.error.trim() !== reason ? f.error : "";
  // likewise the whole fingerprint when the row shows it shortened (the title alone needs a hover)
  const fullPrint = !!f.failure_print && f.failure_print.trim() !== print;
  // a diff into the hub's security core goes through the maintainer's checkout, not this button
  const core = f.core_paths ?? [];
  // what the hub films (fix_film.py): a draft that was applied and changes the scenes
  const filmed = f.state !== "draft" && [...f.edits, ...f.files].some((e) => e.path === "web/src/talk/idleScenes.ts");
  return (
    <li className="project-fix" data-testid={`fix-${f.state}`}>
      <TrustedSurface>
        <p>
          <span className={`badge fix-${f.state}`}>{t(`issues.state.${f.state}`)}</span>
          {row.times > 1 && (
            <>
              {" "}
              <span className="badge fix-failed" title={f.failure_print ?? ""}>
                {t("issues.sameFailure", { count: row.times })}
              </span>
            </>
          )}{" "}
          {f.summary}
        </p>
        {f.state === "waiting" && f.place ? (
          <p className="small" data-testid="fix-place">
            {t("issues.place", { place: f.place })}
          </p>
        ) : null}
        {(print || reason) && (
          <p className="small" data-testid="fix-why">
            {print && (
              <code className="muted" title={f.failure_print ?? ""}>
                {print}
              </code>
            )}
            {print && reason && " "}
            {reason && <span className={f.error ? "error" : undefined}>{reason}</span>}
          </p>
        )}
        {core.length > 0 && (
          <p className="small" data-testid="fix-core">
            {t(f.pr_only ? "issues.nodeCore" : "issues.securityCore", {
              paths: core.join(", "),
            })}
          </p>
        )}
        {f.pr_only && core.length === 0 && (
          <p className="small" data-testid="fix-pr-only">
            {t("issues.prOnly")}
          </p>
        )}
        {filmed && <FixFilm id={f.id} running={f.state === "testing" || f.state === "applying"} load={loadFilm} />}
        <div className="fix-foot">
          <details className="project-fix-output">
            <summary>{t("issues.output")}</summary>
            {fullPrint && (
              <p className="small" data-testid="fix-print">
                <code>{f.failure_print}</code>
              </p>
            )}
            {fullError && <pre className="diff">{fullError}</pre>}
            <p className="small">
              <strong>{t("issues.changes", { count: f.edits.length + f.files.length })}</strong>
            </p>
            {f.diff ? (
              <pre className="diff">{f.diff}</pre>
            ) : (
              <ul className="small">
                {f.edits.map((e, i) => (
                  <li key={i}>
                    <code>{e.path}</code>
                  </li>
                ))}
                {f.files.map((e) => (
                  <li key={e.path}>
                    <code>{e.path}</code> ({t("issues.newFile")})
                  </li>
                ))}
              </ul>
            )}
            {f.tests?.output && (
              <TestRun
                state={f.tests.state}
                output={f.tests.output}
                knownRed={f.tests.known_red ?? []}
              />
            )}
            {f.rollout?.message && (
              <p className="small">
                {t("issues.rollout")}: {f.rollout.message}
                {f.rollout.build ? ` (${f.rollout.build})` : ""}
              </p>
            )}
            {row.earlier.length > 0 && (
              <div data-testid="fix-earlier">
                <p className="small">
                  <strong>{t("issues.earlier", { count: row.earlier.length })}</strong>
                </p>
                <ul className="small">
                  {row.earlier.map((e) => (
                    <li key={e.id}>
                      {e.summary}{" "}
                      {DISCARDABLE.has(e.state) && (
                        <button type="button" className="link" disabled={busy} onClick={() => onDiscard(e.id)}>
                          {t("issues.discard")}
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </details>
          <div className="dialog-actions">
            {isAdmin && f.state === "waiting" && (
              <button type="button" disabled={busy} onClick={() => onWithdraw(f.id)}>
                {t("issues.withdraw")}
              </button>
            )}
            {isAdmin && f.state === "draft" && (
              <button type="button" disabled={busy} onClick={() => onApply(f.id)}>
                {t("issues.apply")}
              </button>
            )}
            {isAdmin && f.state === "passed" && core.length === 0 && !f.pr_only && f.diff_sha256 && (
              <button type="button" disabled={busy} onClick={() => onRollout(f.id, f.diff_sha256 ?? "")}>
                {t("issues.rolloutButton")}
              </button>
            )}
            {DISCARDABLE.has(f.state) && (
              <button type="button" disabled={busy} onClick={() => onDiscard(f.id)}>
                {t("issues.discard")}
              </button>
            )}
          </div>
        </div>
      </TrustedSurface>
    </li>
  );
}

/** A fix's test run: the counts and the first failing test first, the whole log one click away. */
function TestRun({
  state,
  output,
  knownRed,
}: {
  state: string | undefined;
  output: string;
  knownRed: string[];
}) {
  const { t, i18n } = useTranslation();
  const { counts, firstFailure } = summarizeTestOutput(output);
  const n = (count: number) => formatInt(count, i18n.language);
  const parts = counts
    ? [
        t("issues.testsPassed", { n: n(counts.passed) }),
        t("issues.testsFailed", { n: n(counts.failed) }),
        ...(counts.errors > 0 ? [t("issues.testsErrored", { n: n(counts.errors) })] : []),
        ...(counts.skipped > 0 ? [t("issues.testsSkipped", { n: n(counts.skipped) })] : []),
      ]
    : [];
  // a red run whose log names no failing test (lint, type check, a crash, or the hub's summary
  // cut off): "0 failed" alone would read as a contradiction
  const unexplained =
    state === "failed" && !firstFailure && (!counts || counts.failed + counts.errors === 0);
  return (
    <div data-testid="test-run">
      <p className="small">
        <strong>
          {t("issues.tests", {
            state: state ? t(`issues.testState.${state}`, { defaultValue: state }) : "?",
          })}
        </strong>
        {parts.length > 0 && ` · ${parts.join(", ")}`}
      </p>
      {firstFailure && (
        <p className="small">
          {t("issues.firstFailure")} <code>{firstFailure.test}</code>
          {firstFailure.error && (
            <>
              {" – "}
              <span className="error">{firstFailure.error}</span>
            </>
          )}
        </p>
      )}
      {knownRed.length > 0 && (
        <p className="small" data-testid="known-red">
          {t("issues.knownRed", { count: knownRed.length })} <code>{knownRed.join(", ")}</code>
        </p>
      )}
      {unexplained && <p className="small">{t("issues.testsNoFailure")}</p>}
      <details>
        <summary>{t("issues.testOutput")}</summary>
        <pre className="diff">{output}</pre>
      </details>
    </div>
  );
}
