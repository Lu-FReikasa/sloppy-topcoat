// The single engine (D113, #40): one program at a time, full size, with a navigation that comes
// from where the theme puts its bar; it works in the overlay of the desktop client and in solo
// windows too.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { ModuleCtx } from "../layout/modules/render";
import type { UiBootstrap } from "../layout/types";
import { bootstrap, setNarrow, workspace } from "../test/layoutFixtures";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { Desktop } from "./Desktop";
import type { BarPosition, ThemeManifest } from "./theme";

/** A Theme v2 document (D113). */
const V2 = 2 as const;
/** The person's hue in the preferences. */
const HUE = 140;
/** Long enough for a change that would happen (a preference written) to have happened. */
const SETTLE_MS = 20;

const single = (position: BarPosition): ThemeManifest => ({
  key: "one",
  name: "One",
  version: V2,
  engine: "single",
  base: "terminal",
  layout: { kind: "nest" }, // ignored by the single engine
  bar: { position, items: ["start", "programs", "status", "me"] },
  chrome: { buttons: ["minimise", "maximise", "close"], titlebar: "top" },
  motion: { style: "none", ms: 0 },
});

const PROGRAMS = [
  workspace("settings", ["page.access", "page.library"], { icon: "::", title: "Settings" }),
  workspace("archive", ["page.library"], { icon: "#", title: "Archive" }),
];

function desk(open: string[], theme: ThemeManifest | null = single("left"), look = "one"): UiBootstrap {
  const b = bootstrap(PROGRAMS);
  return {
    ...b,
    themes: theme ? [theme] : [],
    prefs: {
      hue: HUE,
      look,
      desktop: { open, minimised: [], focus: open[open.length - 1] ?? null, maximised: null, views: {} },
    },
  };
}

function show(boot: UiBootstrap) {
  let prefs = boot.prefs;
  const mock = mockFetch({
    "GET /api/inbox/counts": () => jsonResponse({ unread: 0, urgent: 0, applications: {} }),
    "GET /api/ui/bootstrap": () => jsonResponse({ ...boot, prefs }),
    "PUT /api/ui/prefs": (init?: RequestInit) => {
      prefs = { ...prefs, ...(JSON.parse(String(init?.body)) as Partial<typeof prefs>) };
      return jsonResponse(prefs);
    },
    "GET /api/keys": [],
    "GET /api/artifacts": { artifacts: [] },
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  const ctx: ModuleCtx = {
    api,
    me: { id: "u1", name: "Lu", role: "admin" },
    isAdmin: true,
    nodes: [],
    nodesLoaded: true,
    nodesError: null,
    refreshNodes: () => undefined,
    tick: 0,
    inboxTick: 0,
    dispatch: () => undefined,
  };
  const { container } = render(
    <Desktop
      api={api}
      ctx={ctx}
      uiTick={0}
      status="live"
      onSaveLanguage={() => undefined}
      onLogout={() => undefined}
    />,
  );
  return { prefs: () => prefs, root: () => container.querySelector<HTMLElement>(".dt-root")! };
}

const place = (el: HTMLElement) => [el.style.left, el.style.top, el.style.width, el.style.height];

describe("the single engine", () => {
  beforeEach(() => {
    setNarrow(false);
    window.localStorage.clear();
    window.location.hash = "#/w";
  });
  afterEach(() => {
    window.history.replaceState(null, "", "/");
    vi.restoreAllMocks();
  });

  it("shows the program in front alone and full size, and the sidebar moves between programs", async () => {
    const h = show(desk(["settings", "archive"]));
    const archive = await screen.findByRole("region", { name: "Archive" });
    expect(h.root().classList.contains("dt-engine-single")).toBe(true);
    // one program: the other one is open but not drawn
    expect(screen.queryByRole("region", { name: "Settings" })).toBeNull();
    expect(place(archive)).toEqual(["0%", "0%", "100%", "100%"]);
    // no window buttons: there is no window to minimise, maximise or close
    expect(archive.querySelector(".dt-minimise, .dt-maximise, .dt-close")).toBeNull();
    // the navigation is the theme's bar, beside the program (bar left: a sidebar)
    const frame = archive.closest(".dt-single") as HTMLElement;
    expect(frame.classList.contains("dt-single-sidebar")).toBe(true);
    const nav = within(frame).getByRole("navigation", { name: "Anwendungen" });
    expect(within(nav).getByRole("button", { name: "Archive" }).getAttribute("aria-current")).toBe("page");

    // a click shows the other program; nothing is minimised
    fireEvent.click(within(nav).getByRole("button", { name: "Settings" }));
    const settings = await screen.findByRole("region", { name: "Settings" });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Archive" })).toBeNull());
    expect(place(settings)).toEqual(["0%", "0%", "100%", "100%"]);
    await waitFor(() => expect(h.prefs().desktop.focus).toBe("settings"));
    expect(h.prefs().desktop.minimised).toEqual([]);
    expect(within(nav).getByRole("button", { name: "Settings" }).getAttribute("aria-current")).toBe("page");

    // a click on the program shown keeps it (on the desktop it would minimise)
    fireEvent.click(within(nav).getByRole("button", { name: "Settings" }));
    await new Promise((r) => setTimeout(r, SETTLE_MS));
    expect(screen.getByRole("region", { name: "Settings" })).toBe(settings);
    expect(h.prefs().desktop.minimised).toEqual([]);

    // Esc leaves it too: there is nothing to minimise to
    fireEvent.keyDown(window, { key: "Escape" });
    await new Promise((r) => setTimeout(r, SETTLE_MS));
    expect(h.prefs().desktop.minimised).toEqual([]);
    // the keys still pick programs (Alt+2: the second one)
    fireEvent.keyDown(window, { key: "2", altKey: true });
    expect(await screen.findByRole("region", { name: "Archive" })).toBeTruthy();
  });

  it("opens a program that was never open", async () => {
    const h = show(desk(["archive"]));
    await screen.findByRole("region", { name: "Archive" });
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(await screen.findByRole("region", { name: "Settings" })).toBeTruthy();
    await waitFor(() => expect(h.prefs().desktop.open).toEqual(["archive", "settings"]));
  });

  it("takes tabs from a bar at the top or bottom and only the palette from a hidden bar", async () => {
    show(desk(["archive"], single("top")));
    const archive = await screen.findByRole("region", { name: "Archive" });
    expect(archive.closest(".dt-single")!.classList.contains("dt-single-tabs")).toBe(true);
    expect(screen.getByRole("navigation", { name: "Anwendungen" })).toBeTruthy();
  });

  it("with a hidden bar has a search line that opens the palette", async () => {
    show(desk(["archive"], single("hidden")));
    const archive = await screen.findByRole("region", { name: "Archive" });
    const frame = archive.closest(".dt-single") as HTMLElement;
    expect(frame.classList.contains("dt-single-palette")).toBe(true);
    expect(screen.queryByRole("navigation", { name: "Anwendungen" })).toBeNull();
    // the search line's German name: "Anwendung, Ansicht, Einstellung …" matches, "Archive" does not
    fireEvent.click(within(frame).getByRole("button", { name: /^Anwendung, Ansicht/ }));
    expect(await screen.findByRole("dialog")).toBeTruthy();
  });

  it("comes as the built-in Terminal Single", async () => {
    const h = show(desk(["archive"], null, "terminal-single"));
    await screen.findByRole("region", { name: "Archive" });
    expect(h.root().classList.contains("dt-engine-single")).toBe(true);
    expect(h.root().classList.contains("dt-theme-terminal-single")).toBe(true);
    expect(screen.getByRole("navigation", { name: "Anwendungen" })).toBeTruthy();
  });

  it("stands on the primary screen in the overlay: no moving or sizing, but pinning still works", async () => {
    window.history.replaceState(null, "", "/?overlay=1&screens=0,0,0.6,1;0.6,0.3,0.4,0.7#/w");
    const h = show(desk(["settings", "archive"]));
    const archive = await screen.findByRole("region", { name: "Archive" });
    expect(h.root().classList.contains("dt-overlay")).toBe(true);
    expect(screen.queryByRole("region", { name: "Settings" })).toBeNull();
    const frame = archive.closest(".dt-single") as HTMLElement;
    expect([frame.style.left, frame.style.top, frame.style.width, frame.style.height]).toEqual([
      "0%",
      "0%",
      "60%",
      "100%",
    ]);
    expect(place(archive)).toEqual(["0%", "0%", "100%", "100%"]);
    expect(archive.querySelector(".dt-grip")).toBeNull();
    // the pin button's German name: "Archive an den Desktop heften" matches, "Archive schließen" does not
    expect(within(archive).getByRole("button", { name: /heften/ })).toBeTruthy();
    // the overlay's tiles are left alone
    expect(window.localStorage.getItem("topcoat.overlay.tiles")).toBeNull();
    expect(within(frame).getByRole("navigation", { name: "Anwendungen" })).toBeTruthy();
  });

  it("in an overlay window of one screen keeps no room for a taskbar it no longer has, and finds it again", async () => {
    window.history.replaceState(null, "", "/?overlay=1&screens=0,0,1,1#/w");
    // a layout for jsdom: the screen, its taskbar at the bottom
    const SCREEN_W = 1000;
    const SCREEN_H = 800;
    const BAR_H = 40;
    const rect = (x: number, y: number, w: number, h: number) =>
      ({ x, y, left: x, top: y, width: w, height: h, right: x + w, bottom: y + h, toJSON: () => ({}) }) as DOMRect;
    const real = HTMLElement.prototype.getBoundingClientRect;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.classList.contains("dt-taskbar")) return rect(0, SCREEN_H - BAR_H, SCREEN_W, BAR_H);
      if (this.classList.contains("dt-screen")) return rect(0, 0, SCREEN_W, SCREEN_H);
      return real.call(this);
    });
    vi.spyOn(HTMLElement.prototype, "offsetParent", "get").mockImplementation(function (this: HTMLElement) {
      return this.parentElement;
    });
    const {
      version: _v,
      engine: _e,
      ...windows
    } = { ...single("bottom"), key: "win", name: "Fenster", layout: { kind: "tile" as const } };
    const boot = desk(["archive"], single("left"), "win");
    show({ ...boot, themes: [windows, single("left")] });
    await screen.findByRole("region", { name: "Archive" });
    const stage = () => document.querySelector<HTMLElement>(".dt-stage")!;
    // the windows end where the taskbar begins
    await waitFor(() => expect(stage().style.bottom).toBe(`${BAR_H}px`));

    const pick = async (name: string) => {
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      fireEvent.change(await screen.findByRole("combobox"), { target: { value: "Optik" } });
      // an option reads "<name> Optik"
      const look = (await screen.findAllByRole("option")).find((o) => o.textContent?.trim() === `${name} Optik`);
      fireEvent.click(look!);
    };
    // the single engine: its program fills the stage beside the sidebar, no room is kept below it
    await pick("One");
    await waitFor(() => expect(document.querySelector(".dt-single")).not.toBeNull());
    expect(stage().style.bottom).toBe("");
    // back to windows: the taskbar is measured again
    await pick("Fenster");
    await waitFor(() => expect(document.querySelector(".dt-single")).toBeNull());
    await waitFor(() => expect(stage().style.bottom).toBe(`${BAR_H}px`));
  });

  it("shows only its program in a solo window, without a navigation", async () => {
    window.history.replaceState(null, "", "/?solo=settings#/w/settings");
    const h = show(desk(["archive"]));
    const settings = await screen.findByRole("region", { name: "Settings" });
    expect(h.root().classList.contains("dt-solo")).toBe(true);
    expect(place(settings)).toEqual(["0%", "0%", "100%", "100%"]);
    expect(screen.queryByRole("region", { name: "Archive" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Anwendungen" })).toBeNull();
  });

  it("is not used by a version 1 theme with the same bar", async () => {
    const { version: _v, engine: _e, ...v1 } = single("left");
    show(desk(["settings", "archive"], v1));
    await screen.findByRole("region", { name: "Archive" });
    expect(screen.getByRole("region", { name: "Settings" })).toBeTruthy();
    expect(document.querySelector(".dt-single")).toBeNull();
  });
});
