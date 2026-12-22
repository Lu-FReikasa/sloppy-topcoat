import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { hubEvents, type HubEvents } from "../data/hubEvents";
import { ProposalCard } from "../shell/ProposalCard";
import type { AgentProposal } from "../types";

function taskOf(data: string): unknown {
  try {
    return (JSON.parse(data) as { task_id?: unknown } | null)?.task_id;
  } catch {
    return undefined;
  }
}

/** What a check of this chat proposed (file changes of the workshop, D99): one card per change
 *  with the diff and the one click. Nothing is written before it, and each change is decided on
 *  its own. The state is read from the hub, so a reload shows what was decided. */
export function TaskProposals({
  api,
  taskId,
  kinds,
  events = hubEvents,
}: {
  api: ApiClient;
  taskId: string;
  /** Only proposals of these kinds (a work card leaves out actions on machines). */
  kinds?: readonly string[];
  events?: HubEvents;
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
      () => setList((cur) => cur ?? []), // a card that stands there stays
    );
  }, [api, taskId, only]);

  useEffect(() => {
    load();
  }, [load]);

  // a card stays open for days: a newer one for the same sheet may replace it, or it is decided in
  // another window, while it stands here
  useEffect(
    () =>
      events.subscribe((ev) => {
        if (ev.event === "agent_proposal" && taskOf(ev.data) === taskId) load();
      }),
    [events, taskId, load],
  );

  if (!list || list.length === 0) return null;
  // a folder release reads, it writes nothing: its own heading and the button it really has (D137)
  const releases = list.every((p) => p.kind === "folder_release");
  // a place to open changes nothing: its lines are a suggestion, there is no "Run" (D139 item 4)
  const places = list.every((p) => p.kind === "open_place");
  return (
    <section className="report-proposals" data-testid="task-proposals">
      <h4>
        {t(
          places
            ? "report.placeHeading"
            : releases
              ? "report.releaseHeading"
              : "report.proposalsHeading",
        )}
      </h4>
      <p className="muted small">
        {t(
          places
            ? "report.placeIntro"
            : releases
              ? "report.releaseIntro"
              : "report.proposalsIntro",
        )}
      </p>
      {list.map((p) => (
        <ProposalCard key={p.id} api={api} proposal={p} onChanged={load} />
      ))}
    </section>
  );
}
