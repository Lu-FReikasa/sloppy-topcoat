

/** Whether the keys belong to this page: in the desktop shell only the window in front takes
 *  them, and never while a dialog is open. */
export function inFront(el: HTMLElement | null): boolean {
  if (!el || document.querySelector('[aria-modal="true"]')) return false;
  const win = el.closest(".dt-program");
  return !win || win.classList.contains("dt-focused");
}

/** Whether the shell around the page has a menu or drawer open (the web shell's drawer or user
 *  menu, the taskbar menu): Esc then closes that, it does not leave the sheet. Only popups count:
 *  other expanded controls (the unfolded Clipper dock beside the window) stay open for as long as
 *  the person likes and must not take the page's Esc. Popups inside this page or in other windows
 *  do not count either. */
export function shellPopupOpen(el: HTMLElement | null): boolean {
  const open = document.querySelectorAll('[aria-haspopup][aria-expanded="true"], .ws-burger[aria-expanded="true"]');
  return [...open].some((x) => !el?.contains(x) && !x.closest(".dt-program"));
}

export function typing(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}
