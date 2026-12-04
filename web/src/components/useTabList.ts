import {
  useCallback,
  useLayoutEffect,
  useRef,
  type KeyboardEvent,
  type RefObject,
} from "react";

/** The tabs of one tab list: its own `role="tab"` buttons, not those of a tab list nested in a panel. */
function tabsOf(list: HTMLElement): HTMLElement[] {
  return [...list.querySelectorAll<HTMLElement>('[role="tab"]')].filter(
    (tab) =>
      tab.closest('[role="tablist"]') === list && !tab.hasAttribute("disabled"),
  );
}

/** Where a key moves in a list of `count` tabs from `at`, or null for a key that is not ours. */
export function tabStep(
  key: string,
  at: number,
  count: number,
  vertical: boolean,
): number | null {
  if (count === 0) return null;
  const back = vertical ? "ArrowUp" : "ArrowLeft";
  const forward = vertical ? "ArrowDown" : "ArrowRight";
  if (key === forward) return (at + 1) % count;
  if (key === back) return (at - 1 + count) % count;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
}

/** The WAI-ARIA tabs pattern for a `role="tablist"` row: one Tab stop (the selected tab, or the
 *  first when none is), the arrow keys of the row's direction move to the next tab and open it
 *  (wrapping at the ends), Home and End go to the first and last. A key held with Ctrl, Alt, Meta
 *  or Shift is left alone: those belong to the desktop's own shortcuts (Ctrl+arrows between
 *  windows, Alt+arrows for the zoom). Spread the result onto the tab list element. */
export function useTabList<T extends HTMLElement = HTMLDivElement>(): {
  ref: RefObject<T | null>;
  onKeyDown: (e: KeyboardEvent<T>) => void;
} {
  const ref = useRef<T | null>(null);

  // the roving Tab stop, set again after every render of the owner (that is where the selection
  // changes); React does not set tabIndex on these buttons, so it does not undo this
  useLayoutEffect(() => {
    const list = ref.current;
    if (!list) return;
    const tabs = tabsOf(list);
    const chosen =
      tabs.find((tab) => tab.getAttribute("aria-selected") === "true") ??
      tabs[0];
    for (const tab of tabs) tab.tabIndex = tab === chosen ? 0 : -1;
  });

  const onKeyDown = useCallback((e: KeyboardEvent<T>) => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey || e.defaultPrevented)
      return;
    const list = e.currentTarget;
    const tabs = tabsOf(list);
    const at = tabs.indexOf(e.target as HTMLElement);
    if (at < 0) return;
    const vertical = list.getAttribute("aria-orientation") === "vertical";
    const next = tabStep(e.key, at, tabs.length, vertical);
    if (next === null) return;
    e.preventDefault();
    const tab = tabs[next]!;
    tab.focus();
    if (tab.getAttribute("aria-selected") !== "true") tab.click();
  }, []);

  return { ref, onKeyDown };
}
