import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ProposalCard } from "../shell/ProposalCard";
import type { AgentProposal } from "../types";

/** What a check of this chat proposed (file changes of the workshop, D99): one card per change
 *  with the diff and the one click. Nothing is written before it, and each change is decided on
 *  its own. The state is read from the hub, so a reload shows what was decided. */
export function TaskProposals({
  api,
  taskId,
  kinds,
}: {
  api: ApiClient;
  taskId: string;
  /** Only proposals of these kinds (a work card shows only a task's folder release, D137). */
  kinds?: readonly string[];
}) {
  const { t } = useTranslation();
  const [list, setList] = useState<AgentProposal[] | null>(null);
  const only = kinds?.join(",");

  const load = useCallback(() => {
    const wanted = only === undefined ? null : new Set(only.split(","));
    api.taskProposals(taskId).then(
      (all) =>
        setList(
          wanted
            ? all.filter((p) => p.kind !== undefined && wanted.has(p.kind))
            : all,
        ),
      () => setList([]),
    );
  }, [api, taskId, only]);

  useEffect(() => {
    load();
  }, [load]);

  if (!list || list.length === 0) return null;
  // a folder release reads, it writes nothing: its own heading and the button it really has (D137)
  const releases = list.every((p) => p.kind === "folder_release");
  return (
    <section className="report-proposals" data-testid="task-proposals">
      <h4>
        {t(releases ? "report.releaseHeading" : "report.proposalsHeading")}
      </h4>
      <p className="muted small">
        {t(releases ? "report.releaseIntro" : "report.proposalsIntro")}
      </p>
      {list.map((p) => (
        <ProposalCard key={p.id} api={api} proposal={p} onChanged={load} />
      ))}
    </section>
  );
}
