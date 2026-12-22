import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { requestOpen } from "../layout/intent";
import { Block } from "./Block";
import { RunningList, useStop } from "./RunningList";
import type { RunningItem } from "./types";
import { useRunning, useWaitingCount } from "./useOverview";

const GROUPS = ["working", "queued", "background", "ended"] as const;
type Group = (typeof GROUPS)[number];

function groupOf({ ended, origin, reason }: RunningItem): Group {
  if (ended) return "ended";
  if (origin === "hub") return "background";
  return reason ? "queued" : "working";
}

/** Start › Running now (D153): every piece of work of the machines, in words. Without work it says
 *  so and shows nothing else. */
export function RunningPage({ api, tick }: { api: ApiClient; tick: number }) {
  const { t } = useTranslation();
  const { data, failed, load } = useRunning(api, tick);
  const { waiting } = useWaitingCount(api, tick);
  const { stopping, stop, problem } = useStop(api, load);
  const items = data?.running ?? [];
  return (
    <section className="home" aria-label={t("running.title")}>
      {failed && (
        <p className="bad" role="alert">
          {t("running.failed")}{" "}
          <button type="button" onClick={load}>
            {t("home.retry")}
          </button>
        </p>
      )}
      {problem}
      {!data && !failed && <p className="muted">{t("running.loading")}</p>}
      {data && items.length === 0 && <p className="muted">{t("running.nothing")}</p>}
      {GROUPS.map((group) => {
        const some = items.filter((item) => groupOf(item) === group);
        return some.length === 0 ? null : (
          <Block key={group} title={t(`running.${group}`)} count={some.length}>
            <RunningList items={some} stopping={stopping} onStop={stop} />
          </Block>
        );
      })}
      {waiting > 0 && (
        <p>
          <button type="button" className="linklike" onClick={() => requestOpen({ module: "page.home", props: {} })}>
            {t("running.waits", { count: waiting })}
          </button>
        </p>
      )}
    </section>
  );
}
