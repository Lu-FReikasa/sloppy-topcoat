import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ChangeSetCard } from "./ChangeSets";
import { diffFiles, testSummary } from "./approvals";
import type { Approvals, WaitingFix } from "./types";

interface Props {
  api: ApiClient;
  tick: number;
  onError: (err: unknown) => void;
  /** a click on a decision: the page says what happened */
  onDone: (message: string) => void;
  /** open the issue a fix belongs to, in its project */
  onOpen: (projectId: string, nodeId: string) => void;
  /** the number of things waiting, for the entry in the tree */
  onCount?: (n: number) => void;
}

/** Akten, "Waiting for you": everything that needs the person's click, in one place. A fix that
 *  passed the workshop (what it does, the files it touches, the test run, the diff on demand, and
 *  the roll-out click when it was made on the code that runs) and the change sets of the agents
 *  (their own card, with apply and refuse). Nothing else: what is only "done by an agent" stays on
 *  the board. */
export function ApprovalsPage({
  api,
  tick,
  onError,
  onDone,
  onOpen,
  onCount,
}: Props) {
  const { t } = useTranslation();
  const [data, setData] = useState<Approvals | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const got = await api.projectApprovals();
      setData(got);
      onCount?.(
        got.fixes.filter((f) => f.current).length + got.change_sets.length,
      );
    } catch (err) {
      onError(err);
    }
  }, [api, onError, onCount]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load, tick]);

  const rollout = async (f: WaitingFix) => {
    if (!f.diff_sha256) return;
    setBusy(f.id);
    try {
      await api.rolloutFix(f.id, f.diff_sha256);
      onDone(t("project.approvals.queued", { number: f.issue?.number ?? "" }));
      await load();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(null);
    }
  };

  if (!data)
    return <p className="project-muted">{t("project.approvals.loading")}</p>;
  const empty = !data.fixes.length && !data.change_sets.length;

  return (
    <section className="approvals" aria-labelledby="approvals-title">
      <h2 id="approvals-title">{t("project.approvals.title")}</h2>
      <p className="project-muted">{t("project.approvals.intro")}</p>
      {empty && (
        <p className="approvals-empty">{t("project.approvals.empty")}</p>
      )}

      {data.fixes.length > 0 && (
        <>
          <h3>{t("project.approvals.fixes")}</h3>
          <ul className="approvals-list">
            {data.fixes.map((f) => {
              const files = diffFiles(f.diff);
              const tests = testSummary(f.tests?.output);
              return (
                <li
                  key={f.id}
                  className={`approval-card${f.current ? "" : " is-stale"}`}
                >
                  <div className="approval-head">
                    <button
                      type="button"
                      className="approval-title"
                      onClick={() =>
                        f.issue?.project_id &&
                        f.issue.id &&
                        onOpen(f.issue.project_id, f.issue.id)
                      }
                    >
                      {f.issue
                        ? `${f.issue.number} ${f.issue.title}`
                        : f.summary}
                    </button>
                  </div>
                  <p className="approval-summary">{f.summary}</p>
                  <ul
                    className="approval-files"
                    aria-label={t("project.approvals.files")}
                  >
                    {files.map((x) => (
                      <li key={x.path}>
                        <code>{x.path}</code>{" "}
                        <span className="approval-plus">+{x.added}</span>{" "}
                        <span className="approval-minus">−{x.removed}</span>
                      </li>
                    ))}
                  </ul>
                  <p className="approval-tests">
                    {t("project.approvals.tests")}:{" "}
                    {tests ?? t("project.approvals.testsPassed")}
                  </p>
                  <details>
                    <summary>{t("project.approvals.diff")}</summary>
                    <pre className="approval-diff">{f.diff}</pre>
                  </details>
                  {f.current ? (
                    <div className="approval-actions">
                      <button
                        type="button"
                        className="approval-go"
                        disabled={busy === f.id || !f.diff_sha256}
                        onClick={() => void rollout(f)}
                      >
                        {t("project.approvals.rollout")}
                      </button>
                    </div>
                  ) : (
                    <p className="approval-why">
                      {t(`project.approvals.why.${f.why ?? "other"}`, {
                        defaultValue: t("project.approvals.why.other"),
                      })}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}

      {data.change_sets.length > 0 && (
        <>
          <h3>{t("project.approvals.changeSets")}</h3>
          {data.change_sets.map((s) => (
            <ChangeSetCard
              key={s.id}
              api={api}
              set={s}
              onError={onError}
              onDecided={(_set, message) => {
                onDone(message);
                void load();
              }}
            />
          ))}
        </>
      )}
      {data.stale_change_sets > 0 && (
        <p className="project-muted">
          {t("project.approvals.stale", { count: data.stale_change_sets })}
        </p>
      )}
    </section>
  );
}
