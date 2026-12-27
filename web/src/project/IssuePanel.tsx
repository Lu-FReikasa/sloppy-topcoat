// An issue's way from the cause to the hub that runs the fix (hub project_issues.py, issue_fixes.py):
// "Fix entwerfen" investigates in rounds with Dev and Verwaltung up to a report and a plan
// (issue_investigation.py); "Plan umsetzen" carries the settled plan out in steps (fix_steps.py);
// apply and test the draft in the workshop (one click on the whole set, D103), roll it out to the
// hub (a second click, D104), and say whether it works. The page follows a
// fix while the workshop or the host is busy with it.
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { formatInt } from "../format";
import { showDirections } from "../shell/directionMarks";
import { TrustedSurface } from "../shell/TrustedSurface";
import { summarizeTestOutput } from "../summaries";
import { BriefPanel } from "./BriefPanel";
import { fixHistory, fixReason, shortPrint, type FixRow } from "./fixHistory";
import type { IssueFix, IssuePlan, ProjectMandate, ProjectNode } from "./types";
import { usePoll } from "../data/usePoll";

const BUSY = new Set(["applying", "testing", "queued"]);
// the shape a plan has (hub fix_steps.parse_plan): what the person fills in when no plan exists yet
const PLAN_TEMPLATE: IssuePlan = {
  summary: "",
  steps: [{ path: "web/src/…", symbol: "…", where: "in", do: "…" }],
  test: { path: "web/src/…/name.test.tsx", do: "…" },
};
/** The parts of a plan the person writes: the hub's own marks on a filed plan (`given`) are not in
 *  the form, and it refuses a plan that brings one back. */
const planForm = ({ summary, steps, test }: IssuePlan): IssuePlan => ({ summary, steps, test });
const POLL_MS = 5000;

export function IssuePanel({
  api,
  task,
  isAdmin,
  onChanged,
  onError,
}: {
  api: ApiClient;
  task: ProjectNode;
  /** The issue programs, their scopes and the clicks on a fix are an administrator's: what starts
   *  or gives one shows only then. */
  isAdmin: boolean;
  onChanged: () => void;
  onError: (err: unknown) => void;
}) {
  const { t, i18n } = useTranslation();
  const [fixes, setFixes] = useState<IssueFix[]>([]);
  const [plan, setPlan] = useState<IssuePlan | null>(null);
  const [probes, setProbes] = useState<ProjectMandate | null>(null);
  const [probeScopes, setProbeScopes] = useState<Partial<Record<"en" | "de", string>>>({});
  const [selfTest, setSelfTest] = useState<Awaited<ReturnType<ApiClient["issueFixes"]>>["selftest"]>();
  const [hint, setHint] = useState("");
  const [busy, setBusy] = useState(false);
  const [notWorking, setNotWorking] = useState("");
  // "Plan vorgeben" (hub RunService.given_plan): the person writes the plan, the planner is left out
  const [ownPlan, setOwnPlan] = useState<string | null>(null);
  const [offeredPlan, setOfferedPlan] = useState("");
  // why it was refused, said beside its button: in a narrow window the panel covers the page's line
  const [planError, setPlanError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const out = await api.issueFixes(task.id);
      setFixes(out.fixes);
      setPlan(out.plan ?? null);
      setProbes(out.probe_mandate ?? null);
      setProbeScopes(out.probe_scope ?? {});
      setSelfTest(out.selftest);
    } catch (err) {
      onError(err);
    }
  }, [api, task.id, onError]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load() sets the state after an await, not synchronously
    void load();
  }, [load, task.revision]);

  // with the self-test scope a run's draft is applied by the hub: follow it from "draft" on
  const following =
    fixes.some((f) => BUSY.has(f.state)) || (!!selfTest?.mandate && fixes.some((f) => f.state === "draft"));
  usePoll(load, POLL_MS, following);

  const act = async (run: () => Promise<unknown>, failed: (err: unknown) => void = onError) => {
    setBusy(true);
    try {
      await run();
      await load();
      onChanged();
    } catch (err) {
      failed(err);
    } finally {
      setBusy(false);
    }
  };

  // the open form follows a newer plan until the person types in it: an older one must not replace it
  const planText = JSON.stringify(plan ? planForm(plan) : PLAN_TEMPLATE, null, 2);
  if (offeredPlan !== planText) {
    setOfferedPlan(planText);
    if (ownPlan === offeredPlan) setOwnPlan(planText);
  }

  const running = task.status === "in_progress";
  const shown = fixes.filter((f) => f.state !== "discarded");
  // asked once per roll-out, also on the issue the roll-out closed: that says the fix runs, not that
  // it works (hub FixService.answered)
  const live = shown.filter((f) => f.state === "live").at(-1);
  const asks = !!live && !live.rollout?.answer && task.status !== "dropped";
  // the card in the GUI's language; the click names it, so the hub stores the text that was read
  const language = i18n.resolvedLanguage === "de" ? "de" : "en";
  const probeScope = probeScopes[language];
  const history = fixHistory(shown);

  return (
    <section className="project-issue" aria-label={t("issues.panel")}>
      <h4>{t("issues.panel")}</h4>
      {isAdmin ? (
        <div className="project-form">
          <label>
            {t("issues.hint")}
            <textarea rows={2} value={hint} maxLength={4000} onChange={(e) => setHint(e.target.value)} />
          </label>
          <div className="project-actions">
            <button
              type="button"
              disabled={busy || running}
              onClick={() =>
                void act(async () => {
                  await api.iterateProjectNode(task.id, { feedback: hint.trim(), keep: false, program: "issue_investigate" });
                  setHint("");
                })
              }
            >
              {t("issues.draftFix")}
            </button>
            <button
              type="button"
              disabled={busy || running}
              onClick={() => {
                setPlanError(null);
                setOwnPlan(ownPlan === null ? planText : null);
              }}
            >
              {t("issues.ownPlan")}
            </button>
          </div>
        </div>
      ) : (
        <p className="project-muted small">{t("issues.adminOnly")}</p>
      )}
      {isAdmin && ownPlan !== null && (
        <div className="project-form" data-testid="issue-own-plan">
          <label>
            {t("issues.ownPlanHelp")}
            <textarea
              rows={12}
              value={ownPlan}
              maxLength={20000}
              spellCheck={false}
              onChange={(e) => setOwnPlan(e.target.value)}
            />
          </label>
          <div className="project-actions">
            <button
              type="button"
              disabled={busy || running}
              onClick={() => {
                setPlanError(null);
                let given: IssuePlan;
                try {
                  given = JSON.parse(ownPlan) as IssuePlan;
                } catch {
                  setPlanError(t("issues.ownPlanInvalid"));
                  return;
                }
                void act(
                  async () => {
                    await api.giveIssuePlan(task.id, given);
                    setOwnPlan(null);
                  },
                  (err) => setPlanError(describeError(toActionError(err), t, i18n)),
                );
              }}
            >
              {t("issues.ownPlanSave")}
            </button>
          </div>
          {planError && (
            <p role="alert" className="project-error">
              {planError}
            </p>
          )}
        </div>
      )}
      {running && <p className="project-muted small">{t("issues.running")}</p>}
      {isAdmin && <BriefPanel api={api} task={task} busy={busy} act={act} onError={onError} />}

      {isAdmin && probeScope && (
        // the scope card of the investigation's tries (hub issue_probes.py, D83): the whole scope
        // is shown before the click, and the click is the only way a probe mandate comes to be
        <TrustedSurface>
          <div data-testid="issue-probes">
            <p>
              <strong>{t("issues.probes")}</strong>{" "}
              {probes ? t("issues.probesActive", { until: new Date(probes.expires_at).toLocaleString(), uses: probes.uses }) : ""}
            </p>
            <p className="small">{probeScope}</p>
            <div className="dialog-actions">
              {probes ? (
                <button type="button" disabled={busy} onClick={() => void act(() => api.revokeProjectMandate(probes.id))}>
                  {t("issues.probesRevoke")}
                </button>
              ) : (
                <button type="button" disabled={busy} onClick={() => void act(() => api.allowProbes(task.id, language))}>
                  {t("issues.probesAllow")}
                </button>
              )}
            </div>
          </div>
        </TrustedSurface>
      )}

      {isAdmin && selfTest && (
        // the self-test scope of this issue (hub fix_selftest.py, D144): what it covers and what
        // it never covers stands before the click, and the click is the only way it comes to be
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
                <button type="button" disabled={busy} onClick={() => void act(() => api.allowSelfTests(task.id))}>
                  {t("issues.selfTestAllow")}
                </button>
              )}
            </div>
          </div>
        </TrustedSurface>
      )}

      {plan && !running && (
        <div ref={showDirections} className="project-form" data-testid="issue-plan">
          <p>
            <strong>{t("issues.plan")}</strong> {plan.summary}
          </p>
          <ol className="small">
            {plan.steps.map((s, i) => (
              <li key={i}>
                <code>{s.path}</code>
                {s.symbol ? (
                  <>
                    {" "}
                    <code>{s.symbol}</code>
                  </>
                ) : null}
                : {s.do}
              </li>
            ))}
            <li>
              <code>{plan.test.path}</code> ({t("issues.newFile")}): {plan.test.do}
            </li>
          </ol>
          {isAdmin && (
            <div className="project-actions">
              <button
                type="button"
                disabled={busy}
                onClick={() => void act(() => api.iterateProjectNode(task.id, { feedback: "", keep: false, program: "issue_plan" }))}
              >
                {t("issues.runPlan")}
              </button>
            </div>
          )}
        </div>
      )}

      {isAdmin && shown.some((f) => f.diff) && (
        // the local review (hub local_review.py, B3): read-only, its findings land as an iteration
        <div className="project-form" data-testid="issue-review">
          <p className="small">{t("issues.reviewLocalHelp")}</p>
          <div className="project-actions">
            <button
              type="button"
              disabled={busy || running}
              onClick={() => void act(() => api.iterateProjectNode(task.id, { feedback: "", keep: false, program: "issue_review" }))}
            >
              {t("issues.reviewLocal")}
            </button>
          </div>
        </div>
      )}

      {shown.length > 0 && (
        <ol className="project-fixes">
          {history.map((row) => (
            <FixHistoryRow
              key={row.fix.id}
              row={row}
              isAdmin={isAdmin}
              busy={busy}
              onApply={(id) => void act(() => api.applyFix(id))}
              onRollout={(id, digest) => void act(() => api.rolloutFix(id, digest))}
              onDiscard={(id) => void act(() => api.discardFix(id))}
            />
          ))}
        </ol>
      )}

      {asks && (
        <div className="project-form">
          <p>{t("issues.confirmQuestion")}</p>
          <div className="project-actions">
            <button type="button" disabled={busy} onClick={() => void act(() => api.confirmIssue(task.id, { works: true }))}>
              {t("issues.works")}
            </button>
          </div>
          {isAdmin && (
            <>
              <label>
                {t("issues.stillFails")}
                <textarea rows={2} value={notWorking} maxLength={4000} onChange={(e) => setNotWorking(e.target.value)} />
              </label>
              <button
                type="button"
                disabled={busy || running}
                onClick={() =>
                  void act(async () => {
                    await api.confirmIssue(task.id, { works: false, feedback: notWorking.trim() });
                    setNotWorking(""); // the next roll-out asks anew
                  })
                }
              >
                {t("issues.notWorks")}
              </button>
            </>
          )}
        </div>
      )}
    </section>
  );
}

const DISCARDABLE = new Set(["draft", "failed", "passed", "refused", "rolled_back"]);

/** One row of the fix history (#180): state, fingerprint and reason in view, the output folded;
 *  a row that stands for several equal attempts says how many and keeps the older ones folded. */
function FixHistoryRow({
  row,
  isAdmin,
  busy,
  onApply,
  onRollout,
  onDiscard,
}: {
  row: FixRow;
  isAdmin: boolean;
  busy: boolean;
  onApply: (id: string) => void;
  onRollout: (id: string, diffSha256: string) => void;
  onDiscard: (id: string) => void;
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
  return (
    <li ref={showDirections} className="project-fix" data-testid={`fix-${f.state}`}>
      <p className="project-fix-head">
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
      {(print || reason) && (
        <p className="project-fix-why small" data-testid="fix-why">
          {print && (
            <code className="project-fix-print" title={f.failure_print ?? ""}>
              {print}
            </code>
          )}
          {print && reason && " "}
          {reason && <span className={f.error ? "error" : undefined}>{reason}</span>}
        </p>
      )}
      {core.length > 0 && (
        <p className="project-fix-why small" data-testid="fix-core">
          {t(f.pr_only ? "issues.nodeCore" : "issues.securityCore", {
            paths: core.join(", "),
          })}
        </p>
      )}
      {f.pr_only && core.length === 0 && (
        <p className="project-fix-why small" data-testid="fix-pr-only">
          {t("issues.prOnly")}
        </p>
      )}
      <details className="project-fix-output">
        <summary>{t("issues.output")}</summary>
        {fullPrint && (
          <p className="project-fix-why small" data-testid="fix-print">
            <code>{f.failure_print}</code>
          </p>
        )}
        {fullError && <pre className="project-diff">{fullError}</pre>}
        <p className="small">
          <strong>{t("issues.changes", { count: f.edits.length + f.files.length })}</strong>
        </p>
        {f.diff ? (
          <pre className="project-diff">{f.diff}</pre>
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
      <div className="project-actions">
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
    </li>
  );
}

/** On the topic "Issues": every open issue without a result, checked as one batch. */
export function CheckOpenIssues({
  api,
  projectId,
  onChanged,
  onError,
}: {
  api: ApiClient;
  projectId: string;
  onChanged: () => void;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div className="project-actions">
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          api
            .checkOpenIssues(projectId)
            .then((out) => {
              setNote(t("issues.checkOpenStarted", { count: out.count }));
              onChanged();
            })
            .catch(onError)
            .finally(() => setBusy(false));
        }}
      >
        {t("issues.checkOpen")}
      </button>
      {note && <span role="status">{note}</span>}
    </div>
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
    <div className="test-run" data-testid="test-run">
      <p className="small">
        <strong>
          {t("issues.tests", {
            state: state ? t(`issues.testState.${state}`, { defaultValue: state }) : "?",
          })}
        </strong>
        {parts.length > 0 && ` · ${parts.join(", ")}`}
      </p>
      {firstFailure && (
        <p className="small test-first-failure">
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
        <p className="small test-first-failure" data-testid="known-red">
          {t("issues.knownRed", { count: knownRed.length })} <code>{knownRed.join(", ")}</code>
        </p>
      )}
      {unexplained && <p className="small">{t("issues.testsNoFailure")}</p>}
      <details>
        <summary>{t("issues.testOutput")}</summary>
        <pre className="project-diff">{output}</pre>
      </details>
    </div>
  );
}
