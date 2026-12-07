import { useEffect, useRef } from "react";

/** Whether the document is hidden (a minimised overlay window, a background tab). */
function hidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

/**
 * Call `poll` every `ms` while `active` and the document is visible (#624). The overlay keeps
 * windows open all day: a hidden view asks the hub nothing. When the document shows again the
 * view looks once at once (it may have missed changes) and then keeps its rhythm.
 *
 * The first look is the caller's own (most views load once on mount anyway); this hook only
 * repeats. `poll` may change on every render: the newest one is called.
 */
export function usePoll(poll: () => unknown, ms: number, active = true): void {
  const latest = useRef(poll);
  useEffect(() => {
    latest.current = poll;
  }, [poll]);

  useEffect(() => {
    if (!active) return undefined;
    let timer: ReturnType<typeof setInterval> | undefined;
    const run = () => void latest.current();
    const start = () => {
      if (timer === undefined) timer = setInterval(run, ms);
    };
    const stop = () => {
      if (timer !== undefined) clearInterval(timer);
      timer = undefined;
    };
    const onVisibility = () => {
      if (hidden()) return stop();
      if (timer !== undefined) return undefined;
      run();
      start();
      return undefined;
    };
    if (!hidden()) start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      stop();
    };
  }, [active, ms]);
}
