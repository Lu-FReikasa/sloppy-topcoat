// The interface data in the browser (docs/DESKTOP.md): load what the person is offered and their
// choices, and change a choice (the hue, the desktop). The page shows a change at once; the hub's
// answer is the clamped version and replaces it.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import { hubUnreachable } from "../errors";
import { setAssistantName } from "../i18n/assistantName";
import type { UiBootstrap, UiPrefs, Workspace } from "./types";

type UiStatus = "loading" | "ready" | "error";

/** How long a lazy change waits for the next one before it goes to the hub. */
export const LAZY_MS = 800;

interface UiHandle {
  status: UiStatus;
  error: string | null;
  /** The last load failed because the hub did not answer (errors.ts, hubUnreachable). */
  unreachable: boolean;
  boot: UiBootstrap | null;
  /** The areas of the navigation the person is offered, in order. A program without views (Research,
   *  an employee) is none; `boot.workspaces` has it. */
  workspaces: Workspace[];
  prefs: UiPrefs | null;
  /** `lazy`: shown at once, sent to the hub a moment later together with the next change (the
   *  focus, a slider: many small changes, one write). */
  setPrefs: (patch: Partial<UiPrefs>, opts?: { lazy?: boolean }) => Promise<void>;
  /** The preferences as they are now, the changes of this very moment included (for a handler
   *  that runs after the last render, before the next one). */
  latestPrefs: () => UiPrefs | null;
  reload: () => Promise<void>;
}

function describe(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** The same value, whatever the order of its fields (the hub's database sorts them its own way). */
function same(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  const x = a as Record<string, unknown>;
  const y = b as Record<string, unknown>;
  const keys = Object.keys(x);
  return keys.length === Object.keys(y).length && keys.every((k) => k in y && same(x[k], y[k]));
}

/** The fields of `prefs` that `patch` changes. */
function fieldsOf(prefs: Partial<UiPrefs> | null, patch: Partial<UiPrefs>): Partial<UiPrefs> {
  return Object.fromEntries(Object.keys(patch).map((k) => [k, prefs?.[k as keyof UiPrefs]]));
}

/** `tick` is bumped when the stream says something changed (`ui_access`, `ui_prefs`). */
export function useUi(api: ApiClient, tick = 0): UiHandle {
  const [boot, setBoot] = useState<UiBootstrap | null>(null);
  const [status, setStatus] = useState<UiStatus>("loading");
  const [error, setError] = useState<string | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  // changes of the preferences on their way to the hub: while one is, the hub's echo on the stream
  // must not bring an older state back; of several answers only the last one sent counts
  const writing = useRef(0);
  const sent = useRef(0);
  // every local change counts up: a load that started before the last change is older than what
  // the page shows and is dropped (it put a view back that a click had just opened)
  const changed = useRef(0);
  // a lazy change (the focus, a slider) waits a moment and goes with the next one
  const pending = useRef<Partial<UiPrefs> | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // the preferences as the hub last told them
  const told = useRef<UiPrefs | null>(null);
  // changes the hub was not there to take (a restart while the page loads), and what it had in those
  // fields before: the hub's next answer does not know them, so they are laid over it and sent again.
  // A field that is different by then was changed elsewhere (another window, another device while
  // this one was offline) and wins. A change the hub refused is given up.
  const unsent = useRef<{ patch: Partial<UiPrefs>; before: Partial<UiPrefs> } | null>(null);
  const latest = useRef<UiPrefs | null>(null);
  useLayoutEffect(() => {
    latest.current = boot?.prefs ?? null;
  }, [boot]);
  const latestPrefs = useCallback(() => latest.current, []);

  const accept = useCallback((b: UiBootstrap) => {
    setBoot(b);
    setStatus("ready");
    setError(null);
    setUnreachable(false);
  }, []);

  const fail = useCallback((err: unknown) => {
    setError(describe(err));
    setUnreachable(hubUnreachable(err));
    setStatus((s) => (s === "ready" ? "ready" : "error"));
  }, []);

  // the texts name the assistant as the person does (before the first paint of the shell)
  const assistantName = boot?.prefs.assistant_name;
  useLayoutEffect(() => setAssistantName(assistantName), [assistantName]);

  /** The hub's answer; returns the unsent changes that still hold, to lay over it and send again. */
  const hear = useCallback((prefs: UiPrefs): Partial<UiPrefs> | null => {
    told.current = prefs;
    const kept = unsent.current;
    unsent.current = null;
    if (!kept) return null;
    const now = fieldsOf(prefs, kept.patch);
    const still = Object.entries(kept.patch).filter(([k]) =>
      same(now[k as keyof UiPrefs], kept.before[k as keyof UiPrefs]),
    );
    return still.length > 0 ? Object.fromEntries(still) : null;
  }, []);

  const send = useCallback(
    async function put(patch: Partial<UiPrefs>): Promise<void> {
      sent.current += 1;
      const mine = sent.current;
      writing.current += 1;
      try {
        const prefs = await api.putUiPrefs(patch);
        told.current = prefs;
        if (mine !== sent.current || pending.current) return;
        const again = hear(prefs);
        setBoot((b) => (b ? { ...b, prefs: { ...prefs, ...again } } : b));
        if (again) void put(again);
      } catch (err) {
        setError(describe(err));
        // only the last one sent: a later change may have replaced an older one
        if (mine === sent.current && hubUnreachable(err))
          unsent.current = {
            patch: { ...unsent.current?.patch, ...patch },
            before: { ...fieldsOf(told.current, patch), ...unsent.current?.before },
          };
      } finally {
        writing.current -= 1;
      }
    },
    [api, hear],
  );

  /** A whole load, the unsent changes laid over it. */
  const take = useCallback(
    (b: UiBootstrap) => {
      const again = hear(b.prefs);
      accept(again ? { ...b, prefs: { ...b.prefs, ...again } } : b);
      if (again) void send(again);
    },
    [accept, hear, send],
  );

  const load = useCallback(() => api.uiBootstrap().then(take, fail), [api, take, fail]);

  useEffect(() => {
    if (writing.current > 0 || pending.current) return; // our own change: its answer is newer
    let alive = true;
    const startedAt = changed.current;
    api.uiBootstrap().then(
      (b) => {
        if (!alive) return;
        if (changed.current !== startedAt) {
          // a change was made while this load was on its way: keep the page's choices, take the rest
          told.current = b.prefs;
          setBoot((cur) => (cur ? { ...b, prefs: cur.prefs } : b));
          setStatus("ready");
          return;
        }
        take(b);
      },
      (err: unknown) => alive && fail(err),
    );
    return () => {
      alive = false;
    };
  }, [api, tick, take, fail]);

  const setPrefs = useCallback<UiHandle["setPrefs"]>(
    async (patch, opts) => {
      changed.current += 1;
      if (latest.current) latest.current = { ...latest.current, ...patch };
      setBoot((b) => (b ? { ...b, prefs: { ...b.prefs, ...patch } } : b));
      clearTimeout(timer.current);
      // a newer choice in the same field replaces the unsent one
      if (unsent.current)
        for (const k of Object.keys(patch)) delete unsent.current.patch[k as keyof UiPrefs];
      const all = { ...pending.current, ...patch };
      if (opts?.lazy) {
        pending.current = all;
        timer.current = setTimeout(() => {
          const due = pending.current;
          pending.current = null;
          if (due) void send(due);
        }, LAZY_MS);
        return;
      }
      pending.current = null;
      await send(all);
    },
    [send],
  );

  // a lazy change still waiting when the page goes is sent at once
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      const due = pending.current;
      pending.current = null;
      if (due) void api.putUiPrefs(due).catch(() => undefined);
    },
    [api],
  );

  const all = boot?.workspaces;
  const workspaces = useMemo(() => (all ?? []).filter((w) => w.modules.length > 0), [all]);

  return {
    status,
    error,
    unreachable,
    boot,
    workspaces,
    prefs: boot?.prefs ?? null,
    setPrefs,
    latestPrefs,
    reload: load,
  };
}
