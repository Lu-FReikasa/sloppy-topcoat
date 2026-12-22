import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { requestOpen } from "../layout/intent";
import { useRunning } from "./useOverview";

const COUNTER_MS = 15_000;

/** "● 2 · ◌ 1": what works and what waits, in the taskbar; it opens "Running now" and is gone without
 *  work. A component of its own, so a change draws these few letters and not the desktop. */
export function WorkCounter({ api, tick }: { api: ApiClient; tick: number }) {
  const { t } = useTranslation();
  const items = (useRunning(api, tick, COUNTER_MS).data?.running ?? []).filter((r) => !r.ended);
  if (items.length === 0) return null;
  const waiting = items.filter((r) => r.reason).length;
  const running = items.length - waiting;
  const said = t("running.counter", { running, waiting });
  return (
    <button
      type="button"
      className="work-counter"
      aria-label={said}
      title={said}
      onClick={() => requestOpen({ module: "page.running", props: {} })}
    >
      {running > 0 && (
        <span>
          <span className="home-live">●</span> {running}
        </span>
      )}
      {waiting > 0 && <span>◌ {waiting}</span>}
    </button>
  );
}
