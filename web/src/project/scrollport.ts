/** The nearest ancestor of `el` that scrolls vertically (the window's view in the desktop, the
 *  page in the nav shell); null when only the document scrolls. */
export function scrollParent(el: HTMLElement | null): HTMLElement | null {
  let at = el?.parentElement ?? null;
  while (at) {
    const { overflowY } = getComputedStyle(at);
    if (overflowY === "auto" || overflowY === "scroll") return at;
    at = at.parentElement;
  }
  return null;
}
