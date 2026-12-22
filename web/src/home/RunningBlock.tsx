import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { Translate } from "../i18n/translate";
import { AppTag } from "../inbox/AppTag";
import { requestOpen } from "../layout/intent";
import { age } from "./age";
import { Block } from "./Block";
import { Entry } from "./Entry";
import type { MachineLine, RunningItem, RunningReason } from "./types";

/** For what a piece of work waits, in words. */
function whyOf(reason: RunningReason, t: Translate): string {
  if (reason.code === "node") return t("home.why.node", { node: reason.node, count: reason.ahead ?? 0 });
  if (reason.code === "pool") return t("home.why.pool", { count: reason.ahead ?? 0 });
  return t("home.why.machine");
}

/** What runs now: the work itself, never a status somebody set. A line opens the place where the
 *  work is seen; what waits says for what. */
export function RunningBlock({
  api,
  items,
  onChanged,
}: {
  api: ApiClient;
  items: readonly RunningItem[];
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [stopping, setStopping] = useState<readonly string[]>([]);
  const [failed, setFailed] = useState(false);
  const stop = async ({ kind, id }: NonNullable<RunningItem["stop"]>) => {
    setStopping((s) => [...s, id]);
    setFailed(false);
    try {
      await (kind === "task" ? api.cancelAgentTask(id) : api.stopResearch(id));
    } catch {
      setFailed(true);
    } finally {
      setStopping((s) => s.filter((x) => x !== id));
      onChanged();
    }
  };
  return (
    <Block title={t("home.running")} count={items.length}>
      {failed && (
        <p className="bad" role="alert">
          {t("home.stopFailed")}
        </p>
      )}
      <ul className="home-list">
        {items.map((item) => (
          <RunningEntry
            key={`${item.kind}:${item.ref_id}`}
            item={item}
            stopping={!!item.stop && stopping.includes(item.stop.id)}
            onStop={(what) => void stop(what)}
          />
        ))}
      </ul>
    </Block>
  );
}

function RunningEntry({
  item,
  stopping,
  onStop,
}: {
  item: RunningItem;
  stopping: boolean;
  onStop: (what: NonNullable<RunningItem["stop"]>) => void;
}) {
  const { t, i18n } = useTranslation();
  const { module, props = {} } = item.open;
  const { stop, reason, akte } = item;
  return (
    <Entry
      title={item.title}
      kind={item.kind}
      mark={reason ? "◌" : <span className="home-live">●</span>}
      onClick={module ? () => requestOpen({ module, props }) : undefined}
      action={
        stop && (
          <button
            type="button"
            className="home-stop"
            disabled={stopping}
            aria-label={t("home.stopNamed", { title: item.title })}
            onClick={() => onStop(stop)}
          >
            {t("home.stop")}
          </button>
        )
      }
      meta={
        <>
          {reason && <span className="home-why">{whyOf(reason, t)}</span>}
          {item.nodes.length > 0 && <span className="home-akte">{item.nodes.join(", ")}</span>}
          {akte && !item.title.includes(akte.title) && <span className="home-akte">{akte.title}</span>}
          <AppTag application={item.application} />
          <span className="home-age">{age(item.since, t, i18n.language)}</span>
        </>
      }
    />
  );
}

/** One slim line per compute node: its state, the models it holds, whether it works now. */
export function MachineLines({ machines }: { machines: readonly MachineLine[] }) {
  const { t } = useTranslation();
  if (machines.length === 0) return null;
  return (
    <ul className="home-machines" aria-label={t("home.machines")}>
      {machines.map((m) => (
        <li key={m.name}>
          <strong>{m.name}</strong> {m.busy ? t("home.machineBusy") : t(`state.${m.state}`)}
          {m.state !== "offline" && ` · ${m.models.join(", ") || t("home.noModel")}`}
        </li>
      ))}
    </ul>
  );
}
