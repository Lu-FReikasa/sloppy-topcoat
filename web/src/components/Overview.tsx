import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ActivityPanel, useActivity } from "./ActivityPanel";
import { AddNodeDialog } from "./AddNodeDialog";
import { MachineTable, WaitingWork, rowsOf } from "./MachineTable";
import { MachinesEditor } from "./MachinesEditor";
import { isComputeNode } from "./ModelCatalogue";
import type { MachinesView, NodeMetricPoint, NodeSummary } from "../types";
import { usePoll } from "../data/usePoll";

const InfraMap = lazy(() => import("../infra/InfraMap").then((m) => ({ default: m.InfraMap })));

interface Props {
  nodes: NodeSummary[];
  loaded: boolean;
  error: string | null;
  /** With an API client the page also shows what the nodes do now (the activity panel) and the load graphs. */
  api?: ApiClient;
  /** The person may add a node (an admin): the button that opens the pairing dialog. */
  canAdd?: boolean;
}

const METRICS_POLL_MS = 10_000;

export function Overview({ nodes, loaded, error, api, canAdd = false }: Props) {
  const { t } = useTranslation();
  const [metrics, setMetrics] = useState<Record<string, NodeMetricPoint[]>>({});
  const [adding, setAdding] = useState(false);
  const [machines, setMachines] = useState<MachinesView | null>(null);
  const [arranging, setArranging] = useState(false);
  const [onMap, setOnMap] = useState(false);
  const { view: activity, failed, reload } = useActivity(api);

  useEffect(() => {
    if (!api) return;
    let alive = true;
    api.machines().then(
      (m) => alive && setMachines(m),
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, [api, nodes.length]);

  const alive = useRef(true);
  const pull = useCallback(() => {
    if (!api) return;
    api
      .nodeMetrics()
      .then((m) => alive.current && setMetrics(m.nodes))
      .catch(() => undefined);
  }, [api]);
  useEffect(() => {
    alive.current = true;
    pull();
    return () => {
      alive.current = false;
    };
  }, [pull]);
  usePoll(pull, METRICS_POLL_MS, !!api);

  // #831: compute nodes (they serve models) first, the tools and monitoring nodes apart and compact;
  // a host row stays in the tools table only for the tools nodes on it, its VMs name their host
  const compute = nodes.filter(isComputeNode);
  const tools = nodes.filter((n) => !isComputeNode(n));
  const computeRows = rowsOf(machines, compute, "compute");
  const toolsRows = rowsOf(machines, tools, "tools").filter((r) => r.nodes.length > 0);

  return (
    <section>
      <div className="overview-head">
        <h1>{t("overview.heading")}</h1>
        {canAdd && api && (
          <div className="overview-actions">
            <button type="button" onClick={() => setOnMap((v) => !v)}>
              {t(onMap ? "infra.backToList" : "infra.title")}
            </button>
            {machines && (
              <button type="button" onClick={() => setArranging(true)}>
                {t("machines.arrange")}
              </button>
            )}
            <button
              type="button"
              className="primary"
              onClick={() => setAdding(true)}
            >
              {t("header.addNode")}
            </button>
          </div>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {t("overview.loadError", { message: error })}
        </p>
      )}
      {api && failed && !activity && (
        <p className="error" role="alert">
          {t("activity.loadError")}
        </p>
      )}
      {adding && api && (
        <AddNodeDialog api={api} onClose={() => setAdding(false)} />
      )}
      {arranging && api && machines && (
        <MachinesEditor
          api={api}
          view={machines}
          onClose={() => setArranging(false)}
          onSaved={setMachines}
        />
      )}
      {onMap && api ? (
        <Suspense fallback={<p className="muted">{t("app.loading")}</p>}>
          <InfraMap api={api} machines={machines} />
        </Suspense>
      ) : (
        <>
          {!loaded && !error && <p className="muted">{t("app.loading")}</p>}
          {loaded && nodes.length === 0 && (
            <p className="empty">{t("overview.empty")}</p>
          )}
          {computeRows.length > 0 && (
            <section className="node-group" aria-labelledby="node-group-compute">
              <h2 id="node-group-compute">
                {t("overview.groupCompute")} <span className="muted">({compute.length})</span>
              </h2>
              <MachineTable
                rows={computeRows}
                metrics={metrics}
                activity={activity}
                api={canAdd ? api : undefined}
                onChanged={reload}
                caption={t("overview.groupCompute")}
              />
            </section>
          )}
          {toolsRows.length > 0 && (
            <section className="node-group node-group-tools" aria-labelledby="node-group-tools">
              <h2 id="node-group-tools">
                {t("overview.groupTools")} <span className="muted">({tools.length})</span>
              </h2>
              <MachineTable
                kind="tools"
                rows={toolsRows}
                metrics={metrics}
                activity={activity}
                caption={t("overview.groupTools")}
              />
            </section>
          )}
          <WaitingWork activity={activity} />
          {activity && <ActivityPanel view={activity} />}
        </>
      )}
    </section>
  );
}
