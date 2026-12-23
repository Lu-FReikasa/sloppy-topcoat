import { afterEach, describe, expect, it, vi } from "vitest";
import { accelerator, clientConfig, installEscape, installOverlayMotion, keyLabel } from "./client";

const key = (code: string, mods: Partial<Record<"ctrlKey" | "altKey" | "shiftKey" | "metaKey", boolean>> = {}) => ({
  code,
  ctrlKey: false,
  altKey: false,
  shiftKey: false,
  metaKey: false,
  ...mods,
});

afterEach(() => {
  delete (window as unknown as { topcoatClient?: unknown }).topcoatClient;
  document.body.innerHTML = "";
});

describe("accelerator", () => {
  it("writes a key press as the client registers it", () => {
    expect(accelerator(key("Space", { ctrlKey: true, altKey: true }))).toBe("ctrl+alt+Space");
    // AltGr+C on Windows
    expect(accelerator(key("KeyC", { ctrlKey: true, altKey: true }))).toBe("ctrl+alt+KeyC");
    expect(accelerator(key("F5", { metaKey: true, shiftKey: true }))).toBe("shift+super+F5");
  });

  it("is no key without ctrl, alt or super, or with only a modifier", () => {
    expect(accelerator(key("KeyC"))).toBeNull();
    expect(accelerator(key("KeyC", { shiftKey: true }))).toBeNull();
    expect(accelerator(key("ControlLeft", { ctrlKey: true }))).toBeNull();
    expect(accelerator(key("Minus", { ctrlKey: true }))).toBeNull();
  });
});

describe("keyLabel", () => {
  it("reads the key in the person's words", () => {
    const t = (k: string) => ({ "client.mod.ctrl": "Strg", "client.mod.alt": "Alt", "client.key.space": "Leertaste" })[k] ?? k;
    expect(keyLabel("ctrl+alt+Space", t)).toBe("Strg+Alt+Leertaste");
    expect(keyLabel("ctrl+alt+KeyC", t)).toBe("Strg+Alt+C");
  });
});

describe("the client's Esc", () => {
  it("is nothing in a browser", () => {
    expect(clientConfig()).toBeNull();
    installEscape()();
  });

  it("closes what is open first, else asks the client to hide", () => {
    (window as unknown as { topcoatClient: object }).topcoatClient = { config: { key: "ctrl+alt+Space" } };
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const stop = installEscape();
    const escape = (window as unknown as { topcoatClient: { escape: () => void } }).topcoatClient.escape;

    const dialog = document.createElement("div");
    dialog.setAttribute("aria-modal", "true");
    document.body.append(dialog);
    const pressed = vi.fn();
    document.addEventListener("keydown", pressed);
    escape();
    expect(pressed).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();

    dialog.remove();
    escape();
    expect(assign).toHaveBeenCalledWith("?client=hide");
    document.removeEventListener("keydown", pressed);
    stop();
  });

  it("closes an open row menu before the overlay, and a closed one does not count (#211)", () => {
    (window as unknown as { topcoatClient: object }).topcoatClient = { config: { key: "ctrl+alt+Space" } };
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const stop = installEscape();
    const escape = (window as unknown as { topcoatClient: { escape: () => void } }).topcoatClient.escape;

    const menu = document.createElement("details");
    menu.setAttribute("data-esc-open", "");
    menu.innerHTML = "<summary>⋯</summary><button>Load</button>";
    menu.open = true;
    document.body.append(menu);
    // the focus is elsewhere: the menu closes, the overlay stays
    escape();
    expect(menu.open).toBe(false);
    expect(assign).not.toHaveBeenCalled();
    // closed, it no longer holds the key back
    escape();
    expect(assign).toHaveBeenCalledWith("?client=hide");
    menu.remove();
    stop();
  });
});

describe("the client's Esc and esc-first elements (#815)", () => {
  const setup = () => {
    (window as unknown as { topcoatClient: object }).topcoatClient = { config: { key: "ctrl+alt+Space" } };
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const stop = installEscape();
    const escape = (window as unknown as { topcoatClient: { escape: () => void } }).topcoatClient.escape;
    return { assign, stop, escape };
  };
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("a mounted but idle esc-first input does not block hiding; while typing in it, it takes Esc", () => {
    const { assign, stop, escape } = setup();
    document.body.innerHTML = '<button id="elsewhere">x</button><textarea data-esc-first="focus"></textarea>';
    const dock = document.querySelector("textarea")!;
    const pressed = vi.fn();
    dock.addEventListener("keydown", pressed);
    (document.getElementById("elsewhere") as HTMLButtonElement).focus();
    escape();
    expect(assign).toHaveBeenCalledWith("?client=hide");
    expect(pressed).not.toHaveBeenCalled();

    assign.mockClear();
    dock.focus();
    escape();
    expect(pressed).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
    stop();
  });

  it("an esc-first page in a window behind another, or a hidden one, does not block hiding", () => {
    const { assign, stop, escape } = setup();
    document.body.innerHTML =
      '<div class="dt-program"><div class="sheet-stage" data-esc-first=""></div></div>' +
      '<div class="dt-program dt-focused"><p>front</p></div>' +
      '<div hidden><input data-esc-first=""></div>';
    escape();
    expect(assign).toHaveBeenCalledWith("?client=hide");

    // the stage's window in front: the stage takes Esc first
    assign.mockClear();
    const wins = document.querySelectorAll(".dt-program");
    wins[1]!.classList.remove("dt-focused");
    wins[0]!.classList.add("dt-focused");
    const pressed = vi.fn();
    document.addEventListener("keydown", pressed);
    escape();
    expect(pressed).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
    document.removeEventListener("keydown", pressed);
    stop();
  });
});

describe("installOverlayMotion", () => {
  it("plays the arrival when shown and the leaving before it asks to hide", () => {
    vi.useFakeTimers();
    const c: { onShow?: () => void; leave?: () => void; escape?: () => void } = {};
    (window as unknown as { topcoatClient: object }).topcoatClient = c;
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const marks: (string | null)[] = [];
    const stop = installOverlayMotion(() => 200, (m) => marks.push(m));
    c.onShow!();
    expect(marks).toEqual(["arriving"]);
    vi.advanceTimersByTime(200);
    expect(marks.at(-1)).toBeNull();
    // Esc with nothing open goes through the leaving
    const noEsc = installEscape();
    c.escape!();
    c.leave!(); // a second press while it goes changes nothing
    expect(marks.at(-1)).toBe("leaving");
    expect(assign).not.toHaveBeenCalled();
    vi.advanceTimersByTime(200);
    expect(assign).toHaveBeenCalledTimes(1);
    expect(String(assign.mock.calls[0]![0])).toContain("client=hide");
    // a moment after the hide the class is gone: an older client that never calls onShow
    // cannot show an overlay that stayed faded out
    vi.advanceTimersByTime(200);
    expect(marks.at(-1)).toBeNull();
    noEsc();
    stop();
    expect(c.leave).toBeUndefined();
    vi.useRealTimers();
  });

  it("stays faded out when it is hidden while it still arrives, and arrives whole when shown right after", () => {
    vi.useFakeTimers();
    const c: { onShow?: () => void; leave?: () => void } = {};
    (window as unknown as { topcoatClient: object }).topcoatClient = c;
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const marks: (string | null)[] = [];
    const stop = installOverlayMotion(() => 200, (m) => marks.push(m));
    c.onShow!();
    vi.advanceTimersByTime(100);
    c.leave!();
    // the end of the arrival (at 200 ms) must not take the leaving mark off
    vi.advanceTimersByTime(199);
    expect(marks).toEqual(["arriving", "leaving"]);
    vi.advanceTimersByTime(1);
    expect(assign).toHaveBeenCalledTimes(1);
    // shown again before the clean-up after the hide: that must not cut the arrival short
    c.onShow!();
    vi.advanceTimersByTime(199);
    expect(marks).toEqual(["arriving", "leaving", "arriving"]);
    vi.advanceTimersByTime(1);
    expect(marks.at(-1)).toBeNull();
    stop();
    vi.useRealTimers();
  });

  it("goes at once when the theme does not animate it", () => {
    const c: { leave?: () => void } = {};
    (window as unknown as { topcoatClient: object }).topcoatClient = c;
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    vi.useFakeTimers();
    const marks: (string | null)[] = [];
    installOverlayMotion(() => 0, (m) => marks.push(m))();
    installOverlayMotion(() => 0, (m) => marks.push(m));
    c.leave!();
    vi.advanceTimersByTime(0);
    expect(marks[0]).toBeNull();
    expect(assign).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});
