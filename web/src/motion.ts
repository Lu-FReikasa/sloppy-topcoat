/** Does the person ask their system for less motion? Without a way to ask, things move. The
 *  desktop's stylesheet stops every CSS animation then; this is for the motion made by script
 *  (the idle art of an empty chat, the burning of an incognito tab). */
export function reducedMotion(): boolean {
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

/** Scrolls an element into view, gliding only when the person has not asked for less motion: a
 *  script's scroll does not follow the stylesheet's reduced motion on its own. */
export function glideTo(el: Element | null | undefined, block: ScrollLogicalPosition = "start"): void {
  // jsdom has no scrollIntoView
  el?.scrollIntoView?.({ block, behavior: reducedMotion() ? "auto" : "smooth" });
}
