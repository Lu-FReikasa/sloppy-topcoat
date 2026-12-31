import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { nodeHref } from "../route";
import type { MachinesView, NodeSummary } from "../types";
import { kindOf } from "./MachineTable";

/**
 * One machine, several nodes: the node page names the machine and switches between what runs on it
 * (compute, dev, tools). Nothing is shown for a machine with one node, or if either list fails.
 */
export function MachineSwitch({ api, nodeId }: { api: ApiClient; nodeId: string }) {
  const { t } = useTranslation();
  const [data, setData] = useState<[MachinesView, NodeSummary[]] | null>(null);

  useEffect(() => {
    let alive = true;
    Promise.all([api.machines(), api.listNodes()]).then(
      (d) => alive && setData(d),
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, [api, nodeId]);

  if (!data) return null;
  const [view, nodes] = data;
  const current = nodes.find((n) => n.id === nodeId);
  const machine = view?.machines?.find((m) => current && m.nodes.includes(current.name));
  if (!machine) return null;
  const siblings = nodes.filter((n) => machine.nodes.includes(n.name));
  if (siblings.length < 2) return null;
  const labels = siblings.map((n) => kindOf(n, t));

  return (
    <nav className="machine-switch" aria-label={t("machineSwitch.label", { machine: machine.name })}>
      <strong>{machine.name}</strong>
      {siblings.map((n, i) => (
        <a key={n.id} href={nodeHref(n.id)} aria-current={n.id === nodeId ? "page" : undefined}>
          {labels.indexOf(labels[i]!) === labels.lastIndexOf(labels[i]!)
            ? labels[i]
            : `${labels[i]} (${n.name})`}
        </a>
      ))}
    </nav>
  );
}
