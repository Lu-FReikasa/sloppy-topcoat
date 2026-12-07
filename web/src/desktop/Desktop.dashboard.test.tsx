// The dashboard engine on the desktop (#41): the theme's grid of views is the stage's ground, a
// program opens over it, the overlay keeps it on the primary screen and a solo window ignores it.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { ModuleCtx } from "../layout/modules/render";
import type { UiBootstrap } from "../layout/types";
import { bootstrap, setNarrow, workspace } from "../test/layoutFixtures";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { Desktop } from "./Desktop";
import type { ThemeManifest } from "./theme";

const BOARD: ThemeManifest = {
  key: "board",
  name: "Board",
  base: "terminal",
  version: 2,
  engine: "dashboard",
  regions: { areas: ["left right"], columns: "1fr 2fr" },
  views: { "*": { left: ["archive:page.library"], right: ["settings:page.access", "archive:page.archive"] } },
  layout: { kind: "tile" },
  bar: { position: "bottom", items: ["start", "programs", "me"] },
  chrome: { buttons: ["minimise", "maximise", "close"], titlebar: "top" },
  motion: { style: "none", ms: 0 },
};

const PROGRAMS = [
  workspace("start", ["page.home", "page.library"], { icon: "tc", title: "Start" }),
  workspace("settings", ["page.access"], { icon: "::", title: "Settings" }),
  workspace("archive", ["page.library", "page.archive"], { icon: "#", title: "Archive" }),
];

function desk(open: string[], focus = open[open.length - 1] ?? null): UiBootstrap {
  const b = bootstrap(PROGRAMS);
  return {
    ...b,
    themes: [BOARD],
    prefs: { hue: 140, look: "board", desktop: { open, minimised: [], focus, maximised: null, views: {} } },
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
    "GET /api/conversations": { conversations: [] },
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
  render(
    <Desktop
      api={api}
      ctx={ctx}
      uiTick={0}
      status="live"
      onSaveLanguage={() => undefined}
      onLogout={() => undefined}
    />,
  );
  return { prefs: () => prefs };
}

const board = () => document.querySelector<HTMLElement>(".dt-dashboard");
const panes = () => [...document.querySelectorAll<HTMLElement>(".dt-pane")];
const windows = () => [...document.querySelectorAll<HTMLElement>(".dt-program:not(.dt-pane)")];

describe("the dashboard engine", () => {
  beforeEach(() => {
    setNarrow(false);
    window.localStorage.clear();
    window.location.hash = "#/w";
  });
  afterEach(() => {
    window.history.replaceState(null, "", "/");
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("draws the theme's regions as a grid, each pane with its views, and opens nothing over it", async () => {
    const h = show(desk([]));
    await waitFor(() => expect(board()).not.toBeNull());
    expect(document.querySelector(".dt-root")?.classList.contains("dt-engine-dashboard")).toBe(true);
    expect(board()?.style.gridTemplateAreas).toBe('"left right"');
    expect(board()?.style.gridTemplateColumns).toBe("1fr 2fr");
    expect(panes().map((p) => [p.dataset.region, p.style.gridArea])).toEqual([
      ["left", "left"],
      ["right", "right"],
    ]);
    // a region with two views shows the first and a row to switch
    const right = panes()[1]!;
    const tabs = [...right.querySelectorAll<HTMLButtonElement>(".dt-nav button")];
    expect(tabs).toHaveLength(2);
    expect(tabs.map((b) => b.getAttribute("aria-current"))).toEqual(["page", null]);
    fireEvent.click(tabs[1]!);
    expect(tabs.map((b) => b.getAttribute("aria-current"))).toEqual([null, "page"]);
    expect(right.dataset.boardProgram).toBe("archive");
    // the dashboard is the start: Start does not open over it on the first load (#115 elsewhere)
    expect(windows()).toEqual([]);
    expect(h.prefs().desktop?.open).toEqual([]);
    expect(screen.queryByText(/No application is open|Keine Anwendung/)).toBeNull();
  });

  it("opens a pane's view as its program, over the grid, which then takes no input", async () => {
    const h = show(desk([]));
    await waitFor(() => expect(panes()).toHaveLength(2));
    const left = panes()[0]!;
    fireEvent.click(left.querySelector<HTMLButtonElement>(".dt-pane-open")!);
    await waitFor(() => expect(h.prefs().desktop?.focus).toBe("archive"));
    expect(h.prefs().desktop?.views?.archive).toEqual({ module: "page.library", props: {} });
    await waitFor(() => expect(windows().map((w) => w.dataset.program)).toEqual(["archive"]));
    expect(board()?.hasAttribute("inert")).toBe(true);
  });

  it("draws only the program in front over it, the whole stage", async () => {
    show(desk(["settings", "archive"], "archive"));
    await waitFor(() => expect(windows().map((w) => w.dataset.program)).toEqual(["archive"]));
    const w = windows()[0]!;
    expect([w.style.left, w.style.top, w.style.width, w.style.height]).toEqual(["0%", "0%", "100%", "100%"]);
  });

  it("keeps the grid on the primary screen of the overlay, under its floating windows", async () => {
    window.history.replaceState(null, "", "/?overlay=1&screens=0,0,0.6,1;0.6,0.3,0.4,0.7#/w");
    show(desk(["settings", "archive"], "archive"));
    await waitFor(() => expect(board()).not.toBeNull());
    expect([board()!.style.left, board()!.style.top, board()!.style.width, board()!.style.height]).toEqual([
      "0%",
      "0%",
      "60%",
      "100%",
    ]);
    // the overlay's windows float over it, all of them, and it stays usable around them
    await waitFor(() =>
      expect(
        windows()
          .map((w) => w.dataset.program)
          .sort(),
      ).toEqual(["archive", "settings"]),
    );
    expect(board()!.hasAttribute("inert")).toBe(false);
  });

  it("is not drawn in a solo window, which shows its one program", async () => {
    window.history.replaceState(null, "", "/?solo=archive#/w/archive");
    show(desk([]));
    await waitFor(() => expect(windows().map((w) => w.dataset.program)).toEqual(["archive"]));
    expect(board()).toBeNull();
    expect(document.querySelector(".dt-root")?.classList.contains("dt-engine-dashboard")).toBe(false);
  });

  it("stacks the regions when the theme's grid is no grid", async () => {
    const broken = { ...BOARD, key: "broken", regions: { areas: ["left right", "right left"] } };
    const b = desk([]);
    show({ ...b, themes: [broken], prefs: { ...b.prefs, look: "broken" } });
    await waitFor(() => expect(board()).not.toBeNull());
    expect(board()!.classList.contains("dt-dashboard-stacked")).toBe(true);
    expect(board()!.style.gridTemplateAreas).toBe("");
    expect(panes().every((p) => p.style.gridArea === "")).toBe(true);
  });
});
