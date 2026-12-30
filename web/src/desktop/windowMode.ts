/** How the desktop arranges windows (D152): the person's choice, kept per device in this browser.
 *  A theme decides the look only; it no longer says how windows stand.
 *
 *  `free`: windows lie where the person put them (overlay of the desktop client only; a browser
 *  shows tiles instead). `tiles`: they share the screen. `nest`: tiles with levels to zoom into.
 *  `single`: one program at a time with a navigation. */
import { useSyncExternalStore } from "react";
import type { ThemeManifest } from "./theme";

export type WindowMode = "free" | "tiles" | "nest" | "single";
export const WINDOW_MODES: readonly WindowMode[] = ["free", "tiles", "nest", "single"];

const KEY = "topcoat.windows.mode";
const EVENT = "topcoat:window-mode";
/** The overlay's former tile switch, read once to take the person's setting over. */
const OLD_TILE_KEY = "topcoat.overlay.tileNew";

/** The person's choice, or null while they have none. */
export function storedWindowMode(): WindowMode | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    return WINDOW_MODES.find((m) => m === raw) ?? null;
  } catch {
    return null;
  }
}

export function setWindowMode(mode: WindowMode): void {
  try {
    window.localStorage.setItem(KEY, mode);
  } catch {
    /* no storage: the choice is not kept */
  }
  window.dispatchEvent(new CustomEvent<WindowMode>(EVENT, { detail: mode }));
}

/** Calls `fn` when the choice changes: in this page (before it draws again) or in another one. */
export function onWindowMode(fn: (mode: WindowMode) => void): () => void {
  const here = (e: Event) => fn((e as CustomEvent<WindowMode>).detail);
  const there = (e: StorageEvent) => {
    if (e.key !== KEY) return;
    const mode = storedWindowMode();
    if (mode) fn(mode);
  };
  window.addEventListener(EVENT, here);
  window.addEventListener("storage", there);
  return () => {
    window.removeEventListener(EVENT, here);
    window.removeEventListener("storage", there);
  };
}

/** What the person had before the choice existed: the theme they use decided it, and in the
 *  overlay the tile switch. The keys of the two former built-in themes count by themselves. */
export function formerWindowMode(
  look: string | null | undefined,
  theme: Pick<ThemeManifest, "layout" | "engine">,
): WindowMode {
  if (look === "terminal-single" || theme.engine === "single") return "single";
  if (look === "terminal-nest" || theme.layout.kind === "nest") return "nest";
  try {
    return window.localStorage.getItem(OLD_TILE_KEY) === "1" ? "tiles" : "free";
  } catch {
    return "free";
  }
}

/** What is drawn: only the overlay has places for free windows. */
export function drawnWindowMode(mode: WindowMode, overlay: boolean): WindowMode {
  return mode === "free" && !overlay ? "tiles" : mode;
}

function subscribe(cb: () => void): () => void {
  return onWindowMode(cb);
}

/** The person's choice, drawn again when it changes. */
export function useStoredWindowMode(): WindowMode | null {
  return useSyncExternalStore(subscribe, storedWindowMode);
}
