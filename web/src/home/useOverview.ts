import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { hubEvents } from "../data/hubEvents";
import { usePoll } from "../data/usePoll";
import type { OverviewCount, OverviewData, RunningData } from "./types";

const POLL_MS = 30_000;
const RUNNING_MS = 5_000;

/** Something was decided or looked at: every list and the number in the navigation look again. */
const OVERVIEW_CHANGED = "topcoat:overview-changed";

export function announceOverviewChange(): void {
  window.dispatchEvent(new Event(OVERVIEW_CHANGED));
}

/** Calls `load` at once, when the hub says something changed (`tick`), after a decision anywhere in
 *  this tab, and every `ms` for what the stream does not tell or lost in a reconnect. */
function useLook(load: () => void, tick: number, ms: number): void {
  useEffect(() => {
    load();
  }, [load, tick]);
  useEffect(() => {
    window.addEventListener(OVERVIEW_CHANGED, load);
    return () => window.removeEventListener(OVERVIEW_CHANGED, load);
  }, [load]);
  usePoll(load, ms);
}

interface Look<T> {
  data: T | null;
  failed: boolean;
  load: () => void;
  /** Like `load`, but waits for an answer that is on its way and asks once more after it. */
  follow: () => void;
}

/** Reads one answer of the hub again and again. The newest look wins: an answer that arrives late
 *  does not bring a decided thing back. What changes all the time uses `follow`: with `load` a hub
 *  slower than the changes would never have an answer that counts. */
function useAnswer<T>(ask: () => Promise<T>, tick: number, ms: number): Look<T> {
  const [data, setData] = useState<T | null>(null);
  const [failed, setFailed] = useState(false);
  const newest = useRef(0);
  const asking = useRef(false);
  const again = useRef(false);
  const load = useCallback(() => {
    const look = () => {
      const mine = ++newest.current;
      asking.current = true;
      again.current = false;
      const settle = (done: () => void) => {
        if (mine !== newest.current) return;
        asking.current = false;
        done();
        if (again.current) look();
      };
      ask().then(
        (d) =>
          settle(() => {
            setData(d);
            setFailed(false);
          }),
        () => settle(() => setFailed(true)),
      );
    };
    look();
  }, [ask]);
  const follow = useCallback(() => {
    if (asking.current) again.current = true;
    else load();
  }, [load]);
  useEffect(
    () => () => {
      again.current = false; // the page is gone: nothing more is asked
    },
    [],
  );
  useLook(load, tick, ms);
  return { data, failed, load, follow };
}

/** What waits, what is done and what the machines reported. */
export function useOverview(api: ApiClient, tick: number): Look<OverviewData> {
  const { language } = useTranslation().i18n;
  const ask = useCallback(() => api.overview(language), [api, language]);
  return useAnswer(ask, tick, POLL_MS);
}

/** What runs now. The hub says when a machine takes up or ends work (`work`, at most twice a second);
 *  it is asked for again every `ms` for what no event tells: a wait, a download, a step of a tool. */
export function useRunning(api: ApiClient, tick: number, ms = RUNNING_MS): Look<RunningData> {
  const { language } = useTranslation().i18n;
  const ask = useCallback(() => api.overviewRunning(language), [api, language]);
  const look = useAnswer(ask, tick, ms);
  const { follow } = look;
  useEffect(
    () =>
      hubEvents.subscribe((ev) => {
        // a hidden page looks when it shows again (usePoll)
        if (ev.event === "work" && document.visibilityState !== "hidden") follow();
      }),
    [follow],
  );
  return look;
}

const NOTHING: OverviewCount = { waiting: 0, notices: 0 };

/** The marks beside "Overview": the length of the block "Waiting for you", and whether something
 *  stands under "Failures and reminders" (the hub counts both). */
export function useWaitingCount(api: ApiClient, tick: number): OverviewCount {
  const ask = useCallback(() => api.overviewCount(), [api]);
  return useAnswer(ask, tick, POLL_MS).data ?? NOTHING;
}
