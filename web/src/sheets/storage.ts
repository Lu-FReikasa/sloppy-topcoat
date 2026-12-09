

export const SORT_KEY = "topcoat.sheets.sort";
export const COLLAPSE_KEY = "topcoat.sheets.stageCollapse";
export const STAGE_KEY = "topcoat.sheets.stage";
export const SIDE_KEY = "topcoat.sheets.side";

/** A remembered choice of this browser; storage may be missing or blocked. */
export function remembered(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function remember(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* not remembered; the choice still holds for this page */
  }
}

/** A choice of this tab that outlives a new address (both shells mount the page afresh). */
export function session(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function keepForSession(key: string, on: boolean) {
  try {
    if (on) window.sessionStorage.setItem(key, "1");
    else window.sessionStorage.removeItem(key);
  } catch {
    /* the choice then ends with this page */
  }
}
