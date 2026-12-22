import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { usePoll } from "../data/usePoll";
import type { OverviewData } from "./types";

const POLL_MS = 30_000;

/** Something was decided or looked at: every list and the number in the navigation look again. */
const OVERVIEW_CHANGED = "topcoat:overview-changed";

export function announceOverviewChange(): void {
  window.dispatchEvent(new Event(OVERVIEW_CHANGED));
}

/** Calls `load` at once, when the hub says something changed (`tick`), after a decision anywhere in
 *  this tab, and every half minute for what a reconnect of the stream lost. */
function useLook(load: () => void, tick: number): void {
  useEffect(() => {
    load();
  }, [load, tick]);
  useEffect(() => {
    window.addEventListener(OVERVIEW_CHANGED, load);
    return () => window.removeEventListener(OVERVIEW_CHANGED, load);
  }, [load]);
  usePoll(load, POLL_MS);
}

interface Overview {
  data: OverviewData | null;
  failed: boolean;
  load: () => void;
}

/** What waits, what is done and what the machines reported. The newest look wins: an answer that
 *  arrives late does not bring a decided thing back. */
export function useOverview(api: ApiClient, tick: number): Overview {
  const { i18n } = useTranslation();
  const language = i18n.language;
  const [data, setData] = useState<OverviewData | null>(null);
  const [failed, setFailed] = useState(false);
  const newest = useRef(0);
  const load = useCallback(() => {
    const mine = ++newest.current;
    api.overview(language).then(
      (d) => {
        if (mine !== newest.current) return;
        setData(d);
        setFailed(false);
      },
      () => {
        if (mine === newest.current) setFailed(true);
      },
    );
  }, [api, language]);
  useLook(load, tick);
  return { data, failed, load };
}

/** The number beside "Overview": the length of the list the page shows (the hub counts it). */
export function useWaitingCount(api: ApiClient, tick: number): number {
  const [count, setCount] = useState(0);
  const newest = useRef(0);
  const load = useCallback(() => {
    const mine = ++newest.current;
    api.overviewCount().then(
      (c) => {
        if (mine === newest.current) setCount(c.waiting ?? 0);
      },
      () => undefined,
    );
  }, [api]);
  useLook(load, tick);
  return count;
}
