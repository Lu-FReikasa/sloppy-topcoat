// What the dashboard engine (#41) places where: views per region for this person, and the grid.
import { describe, expect, it } from "vitest";
import { moduleInfo, workspace } from "../test/layoutFixtures";
import { boardGrid, boardRegions, parseView } from "./dashboardGrid";
import { themeProblems, type ThemeManifest } from "./theme";

const BOARD: ThemeManifest = {
  key: "board",
  name: "Board",
  version: 2,
  engine: "dashboard",
  regions: { areas: ["left right", "left low"], columns: "1fr 2fr" },
  views: {
    "*": {
      left: ["alpha:page.library", "alpha:page.library", "beta:page.access"],
      right: ["ghost:page.library", "alpha:page.wiki", "alpha:page.node", "alpha:page.archive"],
      low: ["admin:page.overview"],
    },
    beta: { left: ["beta:page.access"] },
  },
  layout: { kind: "tile" },
  bar: { position: "bottom", items: ["start", "programs", "me"] },
  chrome: { buttons: ["close"], titlebar: "top" },
  motion: { style: "none", ms: 0 },
};

const PROGRAMS = [
  workspace("alpha", ["page.library", "page.node", "page.archive"]),
  workspace("beta", ["page.access"]),
  workspace("admin", ["page.overview"]),
];
const MODULES = new Map(
  ["page.library", "page.node", "page.archive", "page.access"].map((id) => [id, moduleInfo(id)] as const),
);

describe("the dashboard's regions", () => {
  it("reads <plug-in>:<view id>", () => {
    expect(parseView("chat:page.home")).toEqual({ program: "chat", module: "page.home" });
    // a theme saved before the inbox became a part of the Overview (#946)
    expect(parseView("chat:page.inbox")).toEqual({ program: "chat", module: "page.home" });
    expect(parseView("page.home")).toBeNull();
    expect(parseView(":page.home")).toBeNull();
    expect(parseView("chat:")).toBeNull();
  });

  it("keeps the grid's order and only what the person can open, once each", () => {
    const regions = boardRegions(BOARD, PROGRAMS, MODULES);
    expect(regions.map((r) => r.name)).toEqual(["left", "right", "low"]);
    // the views for every program (*): a program's own entry is for the other engines
    expect(regions[0]?.views).toEqual([
      { program: "alpha", module: "page.library" },
      { program: "beta", module: "page.access" },
    ]);
    // an unknown program, a view the program lacks, one that needs a record: left out
    expect(regions[1]?.views).toEqual([{ program: "alpha", module: "page.archive" }]);
    // a page the person may not open (here not offered at all): an empty region
    expect(regions[2]?.views).toEqual([]);
  });

  it("leaves out a page the hub does not allow this person", () => {
    const modules = new Map(MODULES).set("page.access", moduleInfo("page.access", { allowed: false }));
    expect(boardRegions(BOARD, PROGRAMS, modules)[0]?.views).toEqual([{ program: "alpha", module: "page.library" }]);
  });
});

describe("the dashboard's grid", () => {
  it("is the theme's areas and tracks", () => {
    expect(boardGrid(BOARD)).toEqual({ areas: '"left right" "left low"', columns: "1fr 2fr" });
  });

  it("stacks the regions when the grid is no grid", () => {
    expect(boardGrid({ ...BOARD, regions: undefined })).toBeNull();
    expect(boardGrid({ ...BOARD, regions: { areas: ["a b", "b a"] } })).toBeNull();
    expect(boardGrid({ ...BOARD, regions: { areas: ["a"], columns: "url(x)" } })).toBeNull();
  });
});

describe("a dashboard theme", () => {
  // a board like the former built-in one, as a custom theme may still be
  const theme: ThemeManifest = {
    key: "board",
    name: "Board",
    version: 2,
    engine: "dashboard",
    regions: { areas: ["inbox chat", "work machines"], columns: "minmax(18rem, 2fr) 3fr", rows: "repeat(2, minmax(0, 1fr))" },
    views: {
      "*": {
        inbox: ["chat:page.home"],
        chat: ["chat:page.chat"],
        work: ["project:page.project"],
        machines: ["admin:page.overview", "project:page.research"],
      },
    },
    layout: { kind: "tile" },
    bar: { position: "bottom", items: ["start", "programs", "clock", "status", "me"] },
    chrome: { buttons: ["minimise", "maximise", "close"], titlebar: "top" },
    motion: { style: "fade", ms: 120 },
  };

  it("is a valid version 2 theme", () => {
    expect(theme.key).toBe("board");
    expect(theme.engine).toBe("dashboard");
    expect(themeProblems(theme)).toEqual([]);
    expect(boardGrid(theme)).not.toBeNull();
  });

  it("shows an admin the machines and anyone else the research in their place", () => {
    const programs = [
      workspace("chat", ["page.home", "page.chat", "page.handovers"]),
      workspace("project", ["page.project", "page.research"]),
      workspace("admin", ["page.overview"]),
    ];
    const ids = ["page.home", "page.chat", "page.handovers", "page.project", "page.research", "page.overview"];
    const admin = new Map(ids.map((id) => [id, moduleInfo(id)] as const));
    const machines = (m: Map<string, ReturnType<typeof moduleInfo>>, p = programs) =>
      boardRegions(theme, p, m).find((r) => r.name === "machines")?.views.map((v) => v.module);
    expect(machines(admin)).toEqual(["page.overview", "page.research"]);
    const person = new Map(admin).set("page.overview", moduleInfo("page.overview", { allowed: false }));
    expect(machines(person, programs.filter((p) => p.key !== "admin"))).toEqual(["page.research"]);
    expect(boardRegions(theme, programs, admin).every((r) => r.views.length > 0)).toBe(true);
  });

  it("shows a page no navigation lists under the area it belongs to", () => {
    const programs = [workspace("chat", ["page.home"]), workspace("settings", ["page.settings"])];
    const ids = ["page.home", "page.handovers", "page.programs", "page.files"];
    const modules = new Map(ids.map((id) => [id, moduleInfo(id)] as const));
    const board = {
      regions: { areas: ["main"] },
      views: { "*": { main: ["chat:page.handovers", "settings:page.programs", "chat:page.programs", "chat:page.files"] } },
    };
    expect(boardRegions(board, programs, modules)[0]?.views).toEqual([
      { program: "chat", module: "page.handovers" },
      { program: "settings", module: "page.programs" },
    ]);
  });
});
