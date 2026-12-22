import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { Translate } from "../i18n/translate";
import { AppTag } from "../inbox/AppTag";
import { requestOpen } from "../layout/intent";
import { age } from "./age";
import { Entry } from "./Entry";
import type { RunningItem, RunningReason } from "./types";

type Stop = NonNullable<RunningItem["stop"]>;

/** For what a piece of work waits, in words. */
function whyOf(reason: RunningReason, t: Translate): string {
  if (reason.code === "node" && reason.before)
    return t("home.why.nodeAfter", { node: reason.node, before: reason.before });
  if (reason.code === "node") return t("home.why.node", { node: reason.node, count: reason.ahead ?? 0 });
  if (reason.code === "pool") return t("home.why.pool", { count: reason.ahead ?? 0 });
  return t("home.why.machine");
}

const END_MARK = { done: "✓", failed: "✕", stopped: "■" } as const;

function markOf({ ended, reason, origin }: RunningItem): ReactNode {
  if (ended) return <span className={ended === "done" ? "home-ok" : "home-why"}>{END_MARK[ended]}</span>;
  if (reason) return "◌";
  return <span className="home-live">{origin === "hub" ? "·" : "●"}</span>;
}

/** Ends a piece of work, whatever it is; what could not be stopped is said. */
export function useStop(api: ApiClient, onChanged: () => void) {
  const { t } = useTranslation();
  const [stopping, setStopping] = useState<readonly string[]>([]);
  const [failed, setFailed] = useState(false);
  const stop = async ({ kind, id }: Stop) => {
    setStopping((s) => [...s, id]);
    setFailed(false);
    try {
      if (kind === "task") await api.cancelAgentTask(id);
      else if (kind === "answer") await api.stopAnswer(Number(id));
      else await api.stopResearch(id);
    } catch {
      setFailed(true);
    } finally {
      setStopping((s) => s.filter((x) => x !== id));
      onChanged();
    }
  };
  return {
    stopping,
    stop: (what: Stop) => void stop(what),
    problem: failed ? (
      <p className="bad" role="alert">
        {t("home.stopFailed")}
      </p>
    ) : null,
  };
}

/** The lines of what runs: one per piece of work. A line opens the place where the work is seen. */
export function RunningList({
  items,
  stopping,
  onStop,
}: {
  items: readonly RunningItem[];
  stopping: readonly string[];
  onStop: (what: Stop) => void;
}) {
  return (
    <ul className="home-list">
      {items.map((item) => (
        <RunningEntry
          key={`${item.kind}:${item.ref_id}`}
          item={item}
          stopping={!!item.stop && stopping.includes(item.stop.id)}
          onStop={onStop}
        />
      ))}
    </ul>
  );
}

function RunningEntry({ item, stopping, onStop }: { item: RunningItem; stopping: boolean; onStop: (what: Stop) => void }) {
  const { t, i18n } = useTranslation();
  const { module, props = {} } = item.open;
  const { stop, reason, akte, step, ended } = item;
  return (
    <Entry
      title={item.title}
      kind={item.kind}
      mark={markOf(item)}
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
          {ended && <span className={ended === "done" ? "" : "home-why"}>{t(`running.end.${ended}`)}</span>}
          {reason && <span className="home-why">{whyOf(reason, t)}</span>}
          {(step?.code === "loading" || step?.code === "waking") && <span>{t(`home.step.${step.code}`)}</span>}
          {item.percent !== null && <span className="home-age">{t("running.percent", { count: item.percent })}</span>}
          {item.nodes.length > 0 && <span className="home-akte home-node">{item.nodes.join(", ")}</span>}
          {item.detail && <span className="home-akte">{item.detail}</span>}
          {akte && !item.title.includes(akte.title) && <span className="home-akte">{akte.title}</span>}
          {item.application && <AppTag application={item.application} />}
          <span className="home-age">{age(item.since, t, i18n.language)}</span>
        </>
      }
    />
  );
}
