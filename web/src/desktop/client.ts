/** The desktop client, seen from its overlay's page (desktop/src-tauri/src/overlay.rs). The client
 *  puts its settings into `window.topcoatClient.config` before the page starts; the page asks it
 *  for something by going to `?client=<verb>&...`, an address the client stops and reads (a fixed
 *  list, nav.rs); the client answers through `window.topcoatClient.onResult`. In a browser there
 *  is no `topcoatClient` and nothing here does anything. */

export interface ClientConfig {
  version: string;
  /** The key that shows the overlay, as the client registers it (`ctrl+alt+Space`). */
  key: string;
  effect: "blur" | "none" | string;
  /** The key that shows the overlay on every screen (client 0.2 on; AltGr+F). */
  allKey?: string;
  /** The key that attaches Clipper to the window in front. */
  clipperKey?: string;
  /** How many screens there are (client 0.2 on): a program can go to another one. */
  screens?: number;
  /** Whether this build can update itself (it carries an update key; client 0.3 on). */
  updates?: boolean;
}

export interface ClientResult {
  what: "key" | "look" | "send" | string;
  ok: boolean;
  error: string | null;
}

interface ClientGlobal {
  config?: ClientConfig;
  onResult?: (r: ClientResult) => void;
  escape?: () => void;
  /** The Clipper key (pressed while the overlay was hidden too). */
  attachClipper?: () => void;
  wantClipper?: boolean;
  /** The herald's message was clicked: open this view. */
  onOpen?: (o: { module: string; props: Record<string, string> }) => void;
  wantOpen?: { module: string; props: Record<string, string> };
  /** The client has just shown the overlay (a client from 0.1.1 on): the theme's arrival plays. */
  onShow?: () => void;
  /** The key asks the overlay to go (a client from 0.1.1 on): the page plays the theme's leaving
   *  and then asks to hide; a page without it is hidden at once. */
  leave?: () => void;
  /** The client is about to hide the overlay without a leaving (a client after 0.2.2): the page
   *  paints nothing, so the next arrival does not start with this frame. */
  conceal?: () => void;
}

function global(): ClientGlobal | null {
  const c = (window as unknown as { topcoatClient?: ClientGlobal }).topcoatClient;
  return c && typeof c === "object" ? c : null;
}

/** The client's settings, or null in a browser (or a client too old to tell). */
export function clientConfig(): ClientConfig | null {
  return global()?.config ?? null;
}

/** Ask the client for something (only inside the client). */
export function clientCommand(
  verb: "hide" | "set-key" | "set-look" | "herald-show" | "herald-hide" | "open-task" | "send" | "update",
  params: Record<string, string> = {},
): void {
  if (!global()) return;
  const q = new URLSearchParams({ client: verb, ...params });
  window.location.assign(`?${q.toString()}`);
}

/** Hear the client's answers; returns the way to stop. */
export function onClientResult(fn: (r: ClientResult) => void): () => void {
  const c = global();
  if (!c) return () => undefined;
  c.onResult = fn;
  return () => {
    if (c.onResult === fn) delete c.onResult;
  };
}

/** What stands open on the page and closes with Esc before the overlay does. */
const CLOSES_FIRST = "[aria-modal='true'], .dt-palette-backdrop, .dt-me-menu, details[open][data-esc-open]";

/** A `<details data-esc-open>` menu counts only while open; Esc with the focus outside it closes it
 *  here, since the page's own Esc handling on the menu would not get the key. */
const OPEN_DETAILS_MENU = "details[open][data-esc-open]";

/** Whether a `[data-esc-first]` element is in use now (#815). Being on the page is not enough: the
 *  figure dock's input sits there all the time, and a page kept in a window behind another one does
 *  not take the key either. It counts only while it is shown, its window (if any) is the one in
 *  front, and, for `data-esc-first="focus"`, while the focus is inside it. */
function escFirstInUse(el: Element): boolean {
  if (el.getAttribute("data-esc-first") === "focus" && !el.contains(document.activeElement)) return false;
  if (el.closest("[hidden], [inert], [aria-hidden='true']")) return false;
  if (typeof (el as HTMLElement).checkVisibility === "function" && !(el as HTMLElement).checkVisibility()) return false;
  const win = el.closest(".dt-program");
  return !win || win.classList.contains("dt-focused");
}

/** The element that takes this Esc before the overlay does, or null. */
function closesFirst(): Element | null {
  return (
    // not in a window kept hidden behind the one shown (one at a time, D152): nobody sees it close
    Array.from(document.querySelectorAll(CLOSES_FIRST)).find(
      (el) => el.closest<HTMLElement>(".dt-program")?.style.display !== "none",
    ) ??
    Array.from(document.querySelectorAll("[data-esc-first]")).find(escFirstInUse) ??
    null
  );
}

/** Esc while the overlay is up is the client's key; it gives it to the page here: something open
 *  closes (the page's own Esc handling gets the key), else the overlay goes. */
export function installEscape(): () => void {
  const c = global();
  if (!c) return () => undefined;
  const escape = () => {
    const open = closesFirst();
    if (open) {
      const target = document.activeElement instanceof HTMLElement ? document.activeElement : document.body;
      if (open.matches(OPEN_DETAILS_MENU) && !open.contains(target)) {
        (open as HTMLDetailsElement).open = false;
        return;
      }
      target.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
      return;
    }
    if (c.leave) c.leave();
    else clientCommand("hide");
  };
  c.escape = escape;
  return () => {
    if (c.escape === escape) delete c.escape;
  };
}

const MODS = ["ctrl", "alt", "shift", "super"] as const;

/** The key code a global key may end in (what the client's parser takes). */
function plainKey(code: string): boolean {
  return (
    /^Key[A-Z]$/.test(code) ||
    /^Digit[0-9]$/.test(code) ||
    /^F([1-9]|1[0-9]|2[0-4])$/.test(code) ||
    ["Space", "Backquote", "Insert", "Home", "End", "PageUp", "PageDown", "Pause"].includes(code)
  );
}

/** A key press as the client's global key (`ctrl+alt+KeyC`), or null when it is not one: a lone
 *  modifier, or no ctrl, alt or super (a plain letter would be taken from every program). AltGr
 *  arrives on Windows as ctrl+alt. */
export function accelerator(e: Pick<KeyboardEvent, "code" | "ctrlKey" | "altKey" | "shiftKey" | "metaKey">): string | null {
  if (!plainKey(e.code)) return null;
  if (!e.ctrlKey && !e.altKey && !e.metaKey) return null;
  const mods = [e.ctrlKey && "ctrl", e.altKey && "alt", e.shiftKey && "shift", e.metaKey && "super"].filter(Boolean);
  return [...mods, e.code].join("+");
}

type T = (key: string) => string;

/** A key as people read it: `Strg+Alt+Leertaste`, `Ctrl+Alt+C`. */
export function keyLabel(acc: string, t: T): string {
  return acc
    .split("+")
    .map((part) => {
      const lower = part.toLowerCase();
      if ((MODS as readonly string[]).includes(lower)) return t(`client.mod.${lower}`);
      if (lower === "space") return t("client.key.space");
      return part.replace(/^Key/, "").replace(/^Digit/, "");
    })
    .join("+");
}

/** What the root shows of the overlay's coming and going: `gone` paints nothing. */
export type OverlayMark = "arriving" | "leaving" | "gone" | null;

/** On `<html>` while the overlay paints nothing (desktop.css). The page puts it there itself, and
 *  tells the desktop only once that frame is drawn: drawing the whole desktop anew for a class takes
 *  about as long as the client waits before it hides the window. */
const EMPTY = "tc-gone";
/** The overlay is gone again: an arrival that is drawn only now does not bring it back. */
let gone = false;

/** The desktop with the arrival's first step is drawn: the page may paint again. Any earlier, and
 *  the whole desktop would show for a moment before it arrives. */
export function overlayArrives(): void {
  if (!gone) document.documentElement.classList.remove(EMPTY);
}

/** Two frames: the empty page is painted before the client hides the window. */
const PAINTED_MS = 40;
/** A shown window whose client does not call `onShow` (before 0.1.1) appears after this long. */
const NO_ARRIVAL_MS = 300;

/** The overlay comes and goes with the theme's motion. `ms()` is the length of the leaving as it
 *  is now (0: it goes at once); `mark` puts the root's class. A hidden window keeps the last frame
 *  it painted and shows it again before any script runs, so the page leaves an empty one behind
 *  (`gone`) and stays so until the arrival starts. Returns the way to stop. */
export function installOverlayMotion(ms: () => number, mark: (state: OverlayMark) => void): () => void {
  const c = global();
  if (!c) return () => undefined;
  // one step waits at a time: a new one takes the place of what the last one still had to do, or the
  // end of an arrival or of a hide would reach into the next coming or going
  let step = 0;
  const later = (fn: () => void, wait: number) => {
    window.clearTimeout(step);
    step = window.setTimeout(fn, wait);
  };
  let now: OverlayMark = null;
  // the wait of `back` (below) belongs to one empty frame: any new state ends it, or a focus from
  // the start of one showing would paint the desktop into the empty frame of the next hide
  let returning = 0;
  let telling = 0;
  const set = (state: OverlayMark) => {
    window.clearTimeout(returning);
    window.clearTimeout(telling);
    now = state;
    gone = state === "gone";
    if (gone) {
      document.documentElement.classList.add(EMPTY);
      telling = window.setTimeout(() => mark(state), PAINTED_MS);
      return;
    }
    if (!state) document.documentElement.classList.remove(EMPTY);
    mark(state);
  };
  let going = false;
  const onShow = () => {
    going = false;
    window.clearTimeout(step);
    const wait = ms();
    if (!wait) return set(null);
    set("arriving");
    later(() => set(null), wait);
  };
  const hide = () => {
    clientCommand("hide");
    later(() => {
      going = false;
    }, 150);
  };
  const leave = () => {
    if (going) return;
    going = true;
    const wait = ms();
    if (now === "gone") return hide(); // nothing is painted: a leaving would bring it all back
    if (!wait) {
      set(null);
      return hide();
    }
    set("leaving");
    later(() => {
      set("gone");
      later(hide, PAINTED_MS);
    }, wait);
  };
  // the client hides the window itself (another program took the focus, a link opened in the
  // browser, the overlay went on the other screen): no leaving to play, and none to finish
  const conceal = () => {
    if (!ms()) return;
    window.clearTimeout(step);
    going = false;
    set("gone");
  };
  // the page of a client that never calls `onShow`: with a time of its own, so that it cannot take
  // the place of a hide. A window that loses the focus again was not shown: with an overlay on two
  // screens, hiding the first one can hand the focus to the second for a moment.
  const back = () => {
    if (now !== "gone") return;
    window.clearTimeout(returning);
    returning = window.setTimeout(() => {
      if (now === "gone" && !going) set(null);
    }, NO_ARRIVAL_MS);
  };
  const away = () => window.clearTimeout(returning);
  window.addEventListener("focus", back);
  window.addEventListener("pointerdown", back);
  window.addEventListener("blur", away);
  c.onShow = onShow;
  c.leave = leave;
  c.conceal = conceal;
  return () => {
    window.clearTimeout(step);
    window.clearTimeout(returning);
    window.clearTimeout(telling);
    gone = false;
    document.documentElement.classList.remove(EMPTY);
    window.removeEventListener("focus", back);
    window.removeEventListener("pointerdown", back);
    window.removeEventListener("blur", away);
    if (c.onShow === onShow) delete c.onShow;
    if (c.leave === leave) delete c.leave;
    if (c.conceal === conceal) delete c.conceal;
  };
}

/** The client's Clipper key and the herald's "open this task": the overlay's page answers both.
 *  A wish that came while the page was loading is taken now. */
export function installClientHandlers(attach: () => void, open: (o: { module: string; props: Record<string, string> }) => void): () => void {
  const c = global();
  if (!c) return () => undefined;
  c.attachClipper = attach;
  c.onOpen = open;
  if (c.wantClipper) {
    delete c.wantClipper;
    attach();
  }
  if (c.wantOpen) {
    const o = c.wantOpen;
    delete c.wantOpen;
    open(o);
  }
  return () => {
    if (c.attachClipper === attach) delete c.attachClipper;
    if (c.onOpen === open) delete c.onOpen;
  };
}
