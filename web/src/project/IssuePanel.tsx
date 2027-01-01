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
import { showDirections } from "../shell/directionMarks";
import { BriefPanel } from "./BriefPanel";
import { fixHistory } from "./fixHistory";
import { FixHistoryRow } from "./FixHistoryRow";
import { ProbeScopeCard, SelfTestScopeCard } from "./IssueScopeCards";
import type { IssueFix, IssuePlan, ProjectMandate, ProjectNode } from "./types";
import { usePoll } from "../data/usePoll";

const BUSY = new Set(["applying", "testing", "queued", "waiting"]);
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
  const loadFilm = useCallback((id: string) => api.fixFilm(id), [api]);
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
  const history = fixHistory(shown);

  const fixRow = (row: (typeof history)[number]) => (
    <FixHistoryRow
    key={row.fix.id}
    row={row}
    isAdmin={isAdmin}
    busy={busy}
    onApply={(id) => void act(() => api.applyFix(id))}
    onRollout={(id, digest) => void act(() => api.rolloutFix(id, digest))}
    onDiscard={(id) => void act(() => api.discardFix(id))}
    onWithdraw={(id) => void act(() => api.withdrawFix(id))}
    loadFilm={loadFilm}
  />
  );

  return (
    <section className="project-issue" aria-label={t("issues.panel")}>
      <h4>{t("issues.panel")}</h4>
      {isAdmin ? (
        <div className="project-actions">
          <button
            type="button"
            className="primary"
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
        </div>
      ) : (
        <p className="project-muted small">{t("issues.adminOnly")}</p>
      )}
      {running && <p className="project-muted small">{t("issues.running")}</p>}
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
              <code>{plan.test.path}</code> ({t(plan.test.covered ? "issues.coveredTest" : "issues.newFile")}): {plan.test.do}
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

      {history.length > 1 && (
        <details className="project-fold">
          <summary>{t("issues.earlierAttempts", { count: history.length - 1 })}</summary>
          <ol className="project-fixes">{history.slice(0, -1).map(fixRow)}</ol>
        </details>
      )}
      {history.length > 0 && <ol className="project-fixes">{history.slice(-1).map(fixRow)}</ol>}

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

      {isAdmin && (
        <details className="project-fold" open={!!probes || !!selfTest?.mandate || ownPlan !== null || undefined}>
          <summary>{t("issues.moreTools")}</summary>
          <div className="project-form">
          <label>
            {t("issues.hint")}
            <textarea rows={2} value={hint} maxLength={4000} onChange={(e) => setHint(e.target.value)} />
          </label>
          <div className="project-actions">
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
      {isAdmin && <BriefPanel api={api} task={task} busy={busy} act={act} onError={onError} />}

      {isAdmin && (
        <ProbeScopeCard api={api} issueId={task.id} mandate={probes} scopes={probeScopes} busy={busy} act={act} />
      )}
      {isAdmin && selfTest && (
        <SelfTestScopeCard api={api} issueId={task.id} selfTest={selfTest} busy={busy} act={act} />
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

        </details>
      )}
    </section>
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
