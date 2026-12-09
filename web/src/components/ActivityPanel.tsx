import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { schedulingHref } from "../route";
import type { ActivityView } from "../types";
import { usePoll } from "../data/usePoll";
import { hubEvents, type HubEvents } from "../data/hubEvents";

const POLL_MS = 4000;
/** A node event (a benchmark run starts, a download moves) reloads the view, at most this often. */
const LIVE_MIN_MS = 1000;
const LIVE_EVENTS = ["node_event", "node_updated"];

/** Standing tasks in the order the page shows them. */
const ROLE_KEYS = ["chat", "digest", "checker", "care"] as const;

export function duration(seconds: number): string {
  return seconds < 90 ? `${seconds} s` : `${Math.round(seconds / 60)} min`;
}

/** Reads GET /api/activity every few seconds and on the node events of the hub's stream: what
 *  every node does right now. The Machines page shows it inside its rows; `failed` is set while the
 *  last read failed. `reload` reads it at once (after a click that changes it). */
export function useActivity(
  api: ApiClient | undefined,
  events: HubEvents = hubEvents,
): {
  view: ActivityView | null;
  failed: boolean;
  reload: () => void;
} {
  const [view, setView] = useState<ActivityView | null>(null);
  const [failed, setFailed] = useState(false);

  const alive = useRef(true);
  const load = useCallback(() => {
    if (!api) return;
    api.getActivity().then(
      (v) => {
        if (!alive.current) return;
        setView(v);
        setFailed(false);
      },
      () => {
        if (alive.current) setFailed(true);
      },
    );
  }, [api]);
  useEffect(() => {
    alive.current = true;
    load();
    return () => {
      alive.current = false;
    };
  }, [load]);
  usePoll(load, POLL_MS, !!api);

  // live (#831): a node event reloads, throttled (a download reports every 2 s, a busy hub more)
  useEffect(() => {
    if (!api) return;
    let last = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const unsubscribe = events.subscribe((ev) => {
      if (!LIVE_EVENTS.includes(ev.event) || timer !== null) return;
      const wait = Math.max(0, last + LIVE_MIN_MS - Date.now());
      timer = setTimeout(() => {
        timer = null;
        last = Date.now();
        load();
      }, wait);
    });
    return () => {
      unsubscribe();
      if (timer !== null) clearTimeout(timer);
    };
  }, [api, events, load]);

  return { view, failed, reload: load };
}

/** The standing tasks (default model and node per task) and the background note.
 *  These move to the Models page with UI-02; until then they stay here as a collapsed section
 *  and a one-line link. */
export function ActivityPanel({ view }: { view: ActivityView }) {
  const { t } = useTranslation();
  const background =
    view.background_nodes.length > 0 ? view.background_nodes.join(", ") : t("activity.backgroundAny");
  return (
    <>
      <details className="card activity-standing" data-testid="activity-panel">
      <summary>{t("activity.roles")}</summary>
      <table className="activity-table">
        <tbody>
          {ROLE_KEYS.map((key) => {
            const role = view.roles.find((r) => r.key === key);
            return (
              <tr key={key} data-testid={`activity-role-${key}`}>
                <td>{t(`activity.role.${key}`)}</td>
                <td>
                  {role?.model ? (
                    <>
                      {role.model}
                      {role.node ? ` @ ${role.node}` : ""}
                    </>
                  ) : (
                    <span className="muted">{t("activity.automatic")}</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="muted">{t("activity.backgroundNodes", { nodes: background })}</p>
      </details>
      <p className="link-row">
        <a href={schedulingHref}>{t("activity.changeLink")}</a>
      </p>
    </>
  );
}
