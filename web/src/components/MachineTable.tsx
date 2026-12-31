import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { formatDateTime, formatDecimal, mbToGb, percent } from "../format";
import { nodeHref } from "../route";
import type {
  ActivityView,
  Machine,
  MachinesView,
  NodeMetricPoint,
  NodeState,
  NodeOwnWork,
  NodeSummary,
  NodeToolCall,
  NodeWork,
} from "../types";
import { duration } from "./ActivityPanel";
import { CancelBenchmark } from "./CancelBenchmark";
import { metersOf, type Meters } from "./MachineMeters";
import { isComputeNode } from "./ModelCatalogue";
import { Sparkline } from "./Sparkline";
import { StateBadge } from "./StateBadge";

export type NodeFilter = "all" | "compute" | "tools";

/** One line of the table: a machine with the nodes that run on it. */
interface MachineRow {
  key: string;
  name: string;
  /** A virtual machine is indented below its host. */
  vmOf: string | null;
  nodes: NodeSummary[];
}

function passes(n: NodeSummary, filter: NodeFilter): boolean {
  return filter === "all" ? true : filter === "compute" ? isComputeNode(n) : !isComputeNode(n);
}

/**
 * The rows of the table, hosts first with their virtual machines right below. Without a machine
 * view (or for a node it does not know) every node is a machine of its own, so nothing is lost.
 * A machine without a node that passes the filter is left out, unless a VM below it stays.
 */
export function rowsOf(
  view: MachinesView | null,
  nodes: NodeSummary[],
  filter: NodeFilter,
): MachineRow[] {
  const byName = new Map(nodes.map((n) => [n.name, n]));
  const placed = new Set<string>();
  const nodesOf = (m: Machine) =>
    m.nodes
      .map((name) => byName.get(name))
      .filter((n): n is NodeSummary => n !== undefined)
      .filter((n) => {
        placed.add(n.name);
        return passes(n, filter);
      });
  const rows: MachineRow[] = [];
  for (const m of view?.machines.filter((x) => x.kind === "physical") ?? []) {
    const guests = (view?.machines ?? [])
      .filter((g) => g.kind === "vm" && g.host === m.key)
      .map((g) => ({ g, nodes: nodesOf(g) }))
      .filter((x) => x.nodes.length > 0);
    const own = nodesOf(m);
    if (own.length === 0 && guests.length === 0) continue;
    rows.push({ key: m.key, name: m.name, vmOf: null, nodes: own });
    for (const { g, nodes: gn } of guests) {
      rows.push({ key: g.key, name: g.name, vmOf: m.name, nodes: gn });
    }
  }
  for (const n of nodes) {
    if (placed.has(n.name) || !passes(n, filter)) continue;
    rows.push({ key: `node:${n.id}`, name: n.name, vmOf: null, nodes: [n] });
  }
  return rows;
}

/**
 * The machines split into the two tables: a machine that computes is one row in the first, with
 * every node on it; only machines without a compute node are in the tools table. A host without
 * such a node stays above its computing VMs.
 */
export function groupRows(
  view: MachinesView | null,
  nodes: NodeSummary[],
): { compute: MachineRow[]; tools: MachineRow[] } {
  const rows = rowsOf(view, nodes, "all").map((r) => ({
    ...r,
    nodes: [...r.nodes].sort((a, b) => Number(isComputeNode(b)) - Number(isComputeNode(a))),
  }));
  const computes = (r: MachineRow) => r.nodes.some(isComputeNode);
  const compute = rows.filter(
    (r) =>
      computes(r) ||
      (r.nodes.length === 0 && rows.some((g) => g.vmOf === r.name && computes(g))),
  );
  return { compute, tools: rows.filter((r) => !compute.includes(r) && r.nodes.length > 0) };
}

function machineState(nodes: NodeSummary[]): NodeState | null {
  if (nodes.length === 0) return null;
  return nodes.find((n) => n.state !== "offline")?.state ?? "offline";
}

export function kindOf(n: NodeSummary, t: (k: string) => string): string {
  return isComputeNode(n)
    ? t("overview.kindCompute")
    : n.roles?.includes("dev")
      ? t("overview.kindDev")
      : t("overview.kindTools");
}

function lastKnown(values: (number | null)[]): number | null {
  return [...values].reverse().find((v) => v !== null && v !== undefined) ?? null;
}

/** CPU or GPU: a sparkline with its value written out. */
function LoadCell({ label, values }: { label: string; values: (number | null)[] }) {
  const { t } = useTranslation();
  if (!values.some((v) => v !== null)) return <span className="muted">–</span>;
  const now = lastKnown(values);
  const text = now === null ? "?" : String(Math.round(now));
  return (
    <span className="mt-load">
      <Sparkline
        values={values}
        max={100}
        width={64}
        height={22}
        label={t("overview.loadNow", { what: label, value: text })}
      />
      <span className="mt-pct">{now === null ? "–" : `${text} %`}</span>
    </span>
  );
}

/** RAM or VRAM: a small bar and a percentage; the exact figures are the tooltip, in GB. */
function MemCell({
  label,
  usedMb,
  totalMb,
  detail,
}: {
  label: string;
  usedMb: number | null;
  totalMb: number;
  /** Several GPUs: one line each in the tooltip. */
  detail?: string;
}) {
  const { t, i18n } = useTranslation();
  const gb = (mb: number) => formatDecimal(mbToGb(mb), i18n.language);
  const pct = percent(usedMb, totalMb);
  const exact =
    detail ??
    (usedMb === null
      ? t("machineTable.memUnknown", { total: gb(totalMb) })
      : t("machineTable.mem", { used: gb(usedMb), total: gb(totalMb) }));
  const level = pct === null ? "unknown" : pct >= 90 ? "high" : pct >= 70 ? "mid" : "low";
  return (
    <span className="mt-mem" title={`${label}: ${exact}`}>
      <span
        className={`usage-track usage-${level} mt-track`}
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct ?? undefined}
        aria-valuetext={pct === null ? exact : `${pct} % (${exact})`}
      >
        <span className="usage-fill" style={{ width: `${Math.min(100, pct ?? 0)}%` }} />
      </span>
      <span className="mt-pct">{pct === null ? "–" : `${pct} %`}</span>
    </span>
  );
}

function VramCell({ meters }: { meters: Meters }) {
  const { t, i18n } = useTranslation();
  if (meters.vram.length === 0) return <span className="muted">–</span>;
  const gb = (mb: number) => formatDecimal(mbToGb(mb), i18n.language);
  const total = meters.vram.reduce((s, g) => s + g.totalMb, 0);
  const known = meters.vram.every((g) => g.usedMb !== null);
  const used = known ? meters.vram.reduce((s, g) => s + (g.usedMb as number), 0) : null;
  const detail = meters.vram
    .map((g) =>
      g.usedMb === null
        ? `${g.name}: ${t("machineTable.memUnknown", { total: gb(g.totalMb) })}`
        : `${g.name}: ${t("machineTable.mem", { used: gb(g.usedMb), total: gb(g.totalMb) })}`,
    )
    .join("; ");
  return <MemCell label={t("node.vram")} usedMb={used} totalMb={total} detail={detail} />;
}

type ActivityNode = ActivityView["nodes"][number];

/** The title of an application as the menus name it (ApplicationsPage); others as they are. */
const APP_TITLES: Record<string, string> = {
  chat: "header.chat",
  research: "workspace.research",
  dev: "workspace.dev",
  admin: "workspace.admin",
  project: "workspace.project",
};

function forWhat(w: NodeWork, t: TFunction): string {
  if (!w.application) return "";
  const key = APP_TITLES[w.application];
  return ` · ${key ? t(key) : w.application}`;
}

/** One line of a node's own work (#831): benchmark, download, transfer, a load of its own. */
function OwnWorkLine({
  w,
  node,
  api,
  onChanged,
}: {
  w: NodeOwnWork;
  node: NodeSummary | undefined;
  api?: ApiClient;
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const since = typeof w.seconds === "number" ? ` · ${duration(w.seconds)}` : "";
  const share = typeof w.percent === "number" ? ` · ${w.percent} %` : "";
  if (w.kind === "benchmark") {
    const pass =
      w.backend !== undefined
        ? w.threads
          ? t("nodeWork.passThreads", { backend: w.backend, threads: w.threads })
          : w.backend
        : null;
    const parts = [
      w.model ?? (w.models ?? []).join(", "),
      pass,
      w.run && w.runs ? t("nodeWork.runOf", { run: w.run, runs: w.runs }) : null,
    ].filter(Boolean);
    const canCancel =
      api !== undefined && node !== undefined && (node.allowed_actions ?? []).includes("node.benchmark_cancel");
    return (
      <li data-testid="node-own-work">
        <strong>{t("nodeWork.benchmark")}</strong>{" "}
        <span className="muted">
          {parts.join(" · ")}
          {since}
        </span>
        {canCancel && (
          <>
            {" "}
            <CancelBenchmark
              api={api}
              nodeId={node.id}
              benchmarkId={w.benchmark_id ?? null}
              onDone={onChanged}
            />
          </>
        )}
      </li>
    );
  }
  if (w.kind === "download" || w.kind === "transfer") {
    const label =
      w.kind === "download"
        ? t("nodeWork.download")
        : w.role === "send"
          ? t("nodeWork.transferSend")
          : t("nodeWork.transferReceive");
    return (
      <li data-testid="node-own-work">
        <strong>{label}</strong>{" "}
        <span className="muted">
          {w.model ?? "?"}
          {share}
          {since}
        </span>
      </li>
    );
  }
  if (w.kind === "load") {
    return (
      <li data-testid="node-own-work">
        <strong>{t("nodeWork.load")}</strong> <span className="muted">{w.model ?? "?"}</span>
      </li>
    );
  }
  return null;
}

/** What runs now: the hub's requests, the nodes' own work, the loaded models (or free). */
function Doing({
  nodes,
  activity: nodeActivity,
  hasActivity,
  api,
  onChanged,
}: {
  nodes: NodeSummary[];
  activity: ActivityNode[];
  hasActivity: boolean;
  api?: ApiClient;
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const live = nodes.filter((n) => n.state !== "offline");
  const asleep = nodes.length > 0 && live.length === 0;
  const allWork = nodeActivity.flatMap((a) => a.work);
  // an asleep machine shows nothing stale, only that the hub is waking it for a request (#102)
  const work = asleep ? allWork.filter((w) => w.kind === "waking") : allWork;
  const own = asleep
    ? []
    : nodeActivity.flatMap((a) =>
        (a.node_work ?? []).map((w) => ({ w, node: nodes.find((n) => n.name === a.name) })),
      );
  if (asleep && work.length === 0) {
    return <span className="muted">{t("overview.offlineNoData")}</span>;
  }
  const models = Array.from(new Set(live.flatMap((n) => n.loaded.map((m) => m.name))));
  // a dev or tools node on the same machine has no row of its own: its running calls show here
  const calls = asleep ? [] : nodeActivity.flatMap((a) => a.tool_calls_running ?? []);
  const busy = work.length > 0 || own.length > 0 || calls.length > 0;
  return (
    <ul className="mt-doing">
      {work.map((w, i) => (
        <li key={`${w.kind}-${w.model}-${i}`} data-testid="machine-work">
          <strong>{t(`activity.kind.${w.kind}`, { defaultValue: w.kind })}</strong>{" "}
          <span className="muted">
            {w.model}
            {forWhat(w, t)} · {duration(w.seconds)}
          </span>
        </li>
      ))}
      {own.map(({ w, node }, i) => (
        <OwnWorkLine
          key={`own-${w.kind}-${w.model ?? ""}-${i}`}
          w={w}
          node={node}
          api={api}
          onChanged={onChanged}
        />
      ))}
      {calls.map((c, i) => (
        <li key={`call-${i}`} data-testid="machine-tool-call">
          <strong>{c.capability}</strong> <span className="muted">{duration(c.seconds ?? 0)}</span>
        </li>
      ))}
      {!busy && hasActivity && live.length > 0 && <li className="muted">{t("machineTable.free")}</li>}
      {models.length > 0 && (
        <li className={busy ? "muted" : undefined} data-testid="machine-loaded">
          {busy ? t("machineTable.loaded", { models: models.join(", ") }) : models.join(", ")}
        </li>
      )}
      {!busy && models.length === 0 && !hasActivity && <li className="muted">–</li>}
    </ul>
  );
}

/** A tools node's calls (#831): the ones running now, then the last few with their outcome. */
function ToolCalls({ nodes, activity: nodeActivity }: { nodes: NodeSummary[]; activity: ActivityNode[] }) {
  const { t, i18n } = useTranslation();
  const live = nodes.filter((n) => n.state !== "offline");
  const groups = Array.from(
    new Set(live.flatMap((n) => (n.capabilities ?? []).map((c) => c.split(".")[0] as string))),
  ).sort();
  const running = nodeActivity.flatMap((a) => a.tool_calls_running ?? []);
  // newest first over all tools nodes of the machine (each node's list is newest first)
  const last = nodeActivity
    .flatMap((a) => a.tool_calls ?? [])
    .sort((a, b) => (b.at ?? "").localeCompare(a.at ?? ""))
    .slice(0, 3);
  const via = (c: NodeToolCall) =>
    c.task_id ? t("nodeWork.viaTask") : t(`nodeWork.via.${c.via}`, { defaultValue: c.via });
  return (
    <ul className="mt-doing">
      {running.map((c, i) => (
        <li key={`run-${i}`} data-testid="tool-call-running">
          <strong>{c.capability}</strong>{" "}
          <span className="muted">
            {via(c)} · {duration(c.seconds ?? 0)}
          </span>
        </li>
      ))}
      {running.length === 0 && last.length === 0 && groups.length > 0 && (
        <li>{t("machineTable.tools", { groups: groups.join(", ") })}</li>
      )}
      {last.map((c, i) => (
        <li key={`last-${i}`} className="muted small" data-testid="tool-call-last">
          {c.capability} · {via(c)} · {formatDateTime(c.at ?? null, i18n.language) ?? "?"} ·{" "}
          <span className={c.ok ? undefined : "error"}>
            {c.ok ? t("nodeWork.ok") : t("nodeWork.failed", { code: c.code ?? "?" })}
          </span>
        </li>
      ))}
      {running.length === 0 && last.length === 0 && groups.length === 0 && (
        <li className="muted">–</li>
      )}
    </ul>
  );
}

/** The compute table shows GPU and VRAM; the tools table (#831) the node's version instead. */
export type TableKind = "compute" | "tools";

function MachineRowView({
  row,
  metrics,
  activity,
  kind,
  api,
  onChanged,
}: {
  row: MachineRow;
  metrics: Record<string, NodeMetricPoint[]>;
  activity: ActivityView | null;
  kind: TableKind;
  api?: ApiClient;
  onChanged?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { nodes } = row;
  const meters = metersOf(nodes, metrics);
  const state = machineState(nodes);
  const names = new Set(nodes.map((n) => n.name));
  const nodeActivity = (activity?.nodes ?? []).filter((a) => names.has(a.name));
  const queued = nodeActivity.reduce(
    (s, a) => s + (a.queued ? a.queued.chat + a.queued.answer + a.queued.idle : 0),
    0,
  );
  const versions = Array.from(new Set(nodes.map((n) => n.agent_version).filter(Boolean))).join(", ");
  const first = nodes[0];
  const single = nodes.length === 1 ? first : undefined;
  const ramText =
    meters.ram === null
      ? null
      : meters.ram.usedMb === null
        ? t("machineTable.memUnknown", {
            total: formatDecimal(mbToGb(meters.ram.totalMb), i18n.language),
          })
        : t("machineTable.mem", {
            used: formatDecimal(mbToGb(meters.ram.usedMb), i18n.language),
            total: formatDecimal(mbToGb(meters.ram.totalMb), i18n.language),
          });
  // the node's name is shown only where it adds something: as a tooltip on a single node that is
  // named differently from its machine, and as a chip per node where there are several
  const nodeTitle = single && single.name !== row.name ? single.name : undefined;
  const open = () => {
    if (first) window.location.hash = nodeHref(first.id);
  };
  return (
    <tr
      className={`mt-row${row.vmOf ? " mt-vm" : ""}${state === "offline" ? " state-offline" : ""}`}
      data-testid={`${kind === "tools" ? "tools" : "machine"}-${row.key}`}
      onClick={(e) => {
        if (!(e.target as HTMLElement).closest("a, button")) open();
      }}
    >
      <th scope="row" className="mt-name">
        <span className="mt-title">
          {first ? (
            <a
              href={nodeHref(first.id)}
              title={nodeTitle}
              // the short name stays on screen; the full node name is the tooltip and what a screen
              // reader says (#77)
              aria-label={t("overview.openDetail", { name: nodeTitle ?? row.name })}
            >
              {row.name}
            </a>
          ) : (
            row.name
          )}
          {single && <span className="kind-badge">{kindOf(single, t)}</span>}
          {row.vmOf && <span className="kind-badge">{t("machines.vmOn", { host: row.vmOf })}</span>}
        </span>
        {nodes.length > 1 && (
          <ul className="mt-chips" aria-label={t("machineTable.nodesOf", { name: row.name })}>
            {nodes.map((n) => (
              <li key={n.id} data-testid={`node-chip-${n.id}`}>
                <a
                  href={nodeHref(n.id)}
                  aria-label={t("overview.openDetail", { name: n.name })}
                >
                  {n.name}
                </a>{" "}
                <span className="kind-badge">{kindOf(n, t)}</span> <StateBadge state={n.state} />
              </li>
            ))}
          </ul>
        )}
      </th>
      <td data-label={t("machineTable.state")}>{state && <StateBadge state={state} />}</td>
      <td data-label={t("overview.cpuLoad")}>
        <LoadCell label={t("overview.cpuLoad")} values={meters.cpu} />
      </td>
      {kind === "compute" && (
        <td data-label={t("overview.gpuLoad")}>
          <LoadCell label={t("overview.gpuLoad")} values={meters.gpu} />
        </td>
      )}
      <td data-label={t("node.ram")}>
        {meters.ram ? (
          <MemCell
            label={t("node.ram")}
            usedMb={meters.ram.usedMb}
            totalMb={meters.ram.totalMb}
            detail={ramText ?? undefined}
          />
        ) : (
          <span className="muted">–</span>
        )}
      </td>
      {kind === "compute" ? (
        <td data-label={t("node.vram")}>
          <VramCell meters={meters} />
        </td>
      ) : (
        <td data-label={t("machineTable.version")}>
          {versions || <span className="muted">–</span>}
        </td>
      )}
      <td data-label={t(kind === "compute" ? "machineTable.doing" : "machineTable.calls")}>
        {kind === "compute" ? (
          <Doing
            nodes={nodes}
            activity={nodeActivity}
            hasActivity={activity !== null}
            api={api}
            onChanged={onChanged}
          />
        ) : (
          <ToolCalls nodes={nodes} activity={nodeActivity} />
        )}
        {queued > 0 && <span className="muted small"> {t("machineTable.queuedCount", { count: queued })}</span>}
      </td>
    </tr>
  );
}

/** One row per machine, virtual machines indented below their host; each reading appears once.
 *  `kind` tools is the compact table of the tools and monitoring nodes (#831). */
export function MachineTable({
  rows,
  metrics,
  activity,
  kind = "compute",
  api,
  onChanged,
  caption,
}: {
  rows: MachineRow[];
  metrics: Record<string, NodeMetricPoint[]>;
  activity: ActivityView | null;
  kind?: TableKind;
  /** with a client, a running benchmark gets its cancel button (admins, node.benchmark_cancel) */
  api?: ApiClient;
  onChanged?: () => void;
  caption?: string;
}) {
  const { t } = useTranslation();
  if (rows.length === 0) return null;
  return (
    <table
      className={`machine-table${kind === "tools" ? " machine-table-tools" : ""}`}
      data-testid={kind === "tools" ? "tools-table" : "machine-table"}
    >
      <caption className="sr-only">{caption ?? t("machineTable.caption")}</caption>
      <thead>
        <tr>
          <th scope="col">{t("machineTable.machine")}</th>
          <th scope="col">{t("machineTable.state")}</th>
          <th scope="col">{t("node.cpu")}</th>
          {kind === "compute" && <th scope="col">{t("machineTable.gpu")}</th>}
          <th scope="col">{t("node.ram")}</th>
          <th scope="col">{kind === "compute" ? t("node.vram") : t("machineTable.version")}</th>
          <th scope="col">
            {kind === "compute" ? t("machineTable.doing") : t("machineTable.calls")}
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <MachineRowView
            key={row.key}
            row={row}
            metrics={metrics}
            activity={activity}
            kind={kind}
            api={api}
            onChanged={onChanged}
          />
        ))}
      </tbody>
    </table>
  );
}

/** Work that waits, below the table. The hub tells only how many requests wait on each node
 *  today; the single jobs come from GET /api/activity (SCH-03 step 3).
 *  The counts, and since SCH-03 step 3 the single waiting requests. */
export function WaitingWork({ activity }: { activity: ActivityView | null }) {
  const { t } = useTranslation();
  const waiting = (activity?.nodes ?? []).filter(
    (n) => n.queued && n.queued.chat + n.queued.answer + n.queued.idle > 0,
  );
  const pool = activity?.pool_waiting ?? [];
  if (waiting.length === 0 && pool.length === 0 && !(activity && activity.digest.waiting > 0))
    return null;
  return (
    <section className="mt-waiting" data-testid="waiting-work">
      <h2>{t("machineTable.waiting")}</h2>
      {activity && activity.digest.waiting > 0 && (
        <p role="status" data-testid="activity-digest">
          {t("activity.digest", { running: activity.digest.running, waiting: activity.digest.waiting })}
        </p>
      )}
      {pool.length > 0 && (
        <div data-testid="activity-pool-waiting">
          <p>
            <strong>{t("activity.poolWaiting", { count: pool.length })}</strong>
          </p>
          <ul>
            {pool.map((w, i) => (
              <li key={`${w.kind}-${i}`}>
                {t(`activity.kind.${w.kind}`, { defaultValue: w.kind })}{" "}
                <span className="muted">
                  {w.model ? `${w.model} · ` : ""}
                  {t("activity.poolAhead", { count: w.ahead })} · {duration(w.seconds)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <ul>
        {waiting.map((n) => (
          <li key={n.name} data-testid={`activity-queued-${n.name}`}>
            <strong>{n.name}</strong> <span className="muted">{t("activity.queued", { ...n.queued })}</span>
            {n.waiting && n.waiting.length > 0 && (
              <ul data-testid={`activity-waiting-${n.name}`}>
                {n.waiting.map((w, i) => (
                  <li key={`${w.kind}-${i}`}>
                    {t(`activity.kind.${w.kind}`, { defaultValue: w.kind })}{" "}
                    <span className="muted">
                      {w.model ? `${w.model} · ` : ""}
                      {duration(w.seconds)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
