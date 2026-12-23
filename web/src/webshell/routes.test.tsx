// Every address of route.ts, loaded fresh (a bookmark, a shared link, a reload) in the navigation
// shell: the page the address names wins over the workspace the person used last (issue #76).
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { TOKEN_KEY } from "../auth";
import { bootstrap, setNarrow, workspace } from "../test/layoutFixtures";
import { jsonResponse, mockFetch } from "../test/mockFetch";

/** The built-in programs of the hub (hub/src/topcoat_hub/ui/seeds.py), the person last used Sheets. */
function boot() {
  const b = bootstrap([
    workspace("chat", ["page.home", "page.chat", "page.archive", "page.incognito", "page.voice"], {
      title: "Start",
      position: 10,
    }),
    workspace("research", [], { title: "Research", position: 15 }),
    workspace("project", ["page.project", "page.library", "page.research"], { title: "Projects", position: 20 }),
    workspace("sheets", ["page.sheets"], { title: "Sheets", position: 30 }),
    workspace("wiki", ["page.wiki", "page.kb", "page.knowledge"], { title: "Knowledge", position: 40 }),
    workspace("admin", ["page.overview", "page.models", "page.machine-files"], { title: "Homelab", position: 50 }),
    workspace("dev", ["page.workshop", "page.repos", "page.releases"], { title: "Development", position: 60 }),
    workspace("settings", ["page.settings"], { title: "Settings", position: 95 }),
  ]);
  b.prefs.desktop = { ...b.prefs.desktop!, open: ["sheets"], focus: "sheets" };
  return b;
}

// the hub answers slower than the first render, as it does for real: the shell is ready only after
// the address has been read
const slow = (body: unknown) => () =>
  new Promise<Response>((done) => setTimeout(() => done(jsonResponse(body)), 30));

async function load(address: string, b = boot()) {
  window.history.replaceState(null, "", `/${address}`);
  const mock = mockFetch({
    "GET /api/me": { id: "u1", name: "Admin", role: "admin", language: "en" },
    "GET /api/nodes": [],
    "GET /api/stream": () => new Promise<Response>(() => undefined),
    "GET /api/ui/bootstrap": slow(b),
    "GET /api/overview/count": { waiting: 0, notices: 0 },
  });
  vi.stubGlobal("fetch", mock.fetch);
  render(<App />);
  await screen.findByRole("navigation", { name: "Navigation" });
  // let the shell settle: the address it writes, a view opened a moment later
  await new Promise((r) => setTimeout(r, 80));
  return {
    crumb: document.querySelector(".ws-crumb > span")?.textContent ?? null,
    hash: window.location.hash,
    // read when asked: a page loads its own chunk on first use (#509)
    get section() {
      return document.querySelector('.ws-main [aria-current="page"]')?.textContent ?? null;
    },
    moved: document.querySelector(".ws-moved")?.textContent ?? null,
    asked: () => mock.calls.map((c) => c.url),
  };
}

interface Shown {
  hash: string;
  crumb: string;
  /** The section of Settings the page opens on. */
  section?: string;
  /** What the page asked the hub for: the item the address names. */
  asks?: string;
  moved?: true;
}

const MOVED = "This page has moved or does not exist.";

// address -> what it shows. The person last used Sheets: only "#/", "#/w" and Sheets' own
// addresses may show it.
const ROUTES: Record<string, Shown> = {
  "#/": { hash: "#/w/sheets", crumb: "Sheets" },
  "#/w": { hash: "#/w/sheets", crumb: "Sheets" },
  "#/w/wiki": { hash: "#/w/wiki", crumb: "Knowledge › Handbook" },
  // programs that left the navigation (#182)
  "#/w/research": { hash: "#/w/project", crumb: "Projects › New research" },
  "#/w/files": { hash: "#/w/dev", crumb: "Development › Files" },
  "#/w/incognito": { hash: "#/w/chat", crumb: "Start › Incognito" },
  "#/w/voice": { hash: "#/w/chat", crumb: "Start › Voice" },
  "#/w/inbox": { hash: "#/w/chat", crumb: "Start › Overview" },
  "#/talk": { hash: "#/w/chat", crumb: "Start › Chat" },
  // retired: the menu of everything
  "#/more": { hash: "#/w/chat", crumb: "Start › Overview" },
  "#/archive": { hash: "#/w/chat", crumb: "Start › Archive" },
  "#/nodes": { hash: "#/w/admin", crumb: "Homelab › Nodes" },
  "#/admin/nodes": { hash: "#/w/admin", crumb: "Homelab › Nodes" },
  "#/admin/nodes/n1": { hash: "#/w/admin", crumb: "Homelab › Node", asks: "/api/nodes/n1" },
  "#/models": { hash: "#/w/admin", crumb: "Homelab › Models" },
  "#/admin/models/m1": { hash: "#/w/admin", crumb: "Homelab › Model" },
  "#/access": { hash: "#/w/settings", crumb: "Settings", section: "Access" },
  "#/repos": { hash: "#/w/dev", crumb: "Development › Repositories" },
  "#/dev": { hash: "#/w/dev", crumb: "Development › Work" },
  "#/care": { hash: "#/w/settings", crumb: "Settings", section: "Maintenance" },
  // retired pages that became a section or a view of their own
  "#/scheduling": { hash: "#/w/settings", crumb: "Settings", section: "Distribution" },
  "#/params": { hash: "#/w/settings", crumb: "Settings", section: "Parameters" },
  "#/identity": { hash: "#/w/settings", crumb: "Settings", section: "Identities" },
  "#/inventory": { hash: "#/w/admin", crumb: "Homelab › Nodes" },
  "#/releases": { hash: "#/w/dev", crumb: "Development › Releases" },
  "#/memory": { hash: "#/w/settings", crumb: "Settings", section: "Memory" },
  "#/instructions": { hash: "#/w/settings", crumb: "Settings", section: "Assistant" },
  "#/programs": { hash: "#/w/settings", crumb: "Settings", section: "Flows" },
  "#/chat": { hash: "#/w/chat", crumb: "Start › Chat" },
  "#/chat/c1": { hash: "#/w/chat", crumb: "Start › Chat", asks: "c1" },
  "#/settings": { hash: "#/w/settings", crumb: "Settings", section: "General" },
  "#/knowledge": { hash: "#/w/wiki", crumb: "Knowledge › Notes" },
  "#/research": { hash: "#/w/project", crumb: "Projects › New research" },
  "#/project": { hash: "#/w/project", crumb: "Projects › Cases" },
  "#/tasks": { hash: "#/w/chat", crumb: "Start › Tasks" },
  "#/tasks/t1": { hash: "#/w/chat", crumb: "Start › Tasks", asks: "t1" },
  "#/library": { hash: "#/w/project", crumb: "Projects › Results" },
  "#/library/report:0a1b2c3d": { hash: "#/w/project", crumb: "Projects › Document", asks: "0a1b2c3d" },
  "#/wiki": { hash: "#/w/wiki", crumb: "Knowledge › Handbook" },
  "#/wiki/p1": { hash: "#/w/wiki", crumb: "Knowledge › Handbook", asks: "/api/wiki/pages/p1" },
  "#/sheets/s1": { hash: "#/w/sheets", crumb: "Sheets", asks: "s1" },
  "#/handovers": { hash: "#/w/chat", crumb: "Start › Hand-overs" },
  "#/handovers/h1": { hash: "#/w/chat", crumb: "Start › Hand-overs" },
  // the addresses of the GUI map: any view by its name, at a section, or at the view it is part of
  "#/v/wiki": { hash: "#/w/wiki", crumb: "Knowledge › Handbook" },
  "#/v/settings/memory": { hash: "#/w/settings", crumb: "Settings", section: "Memory" },
  "#/v/file-access": { hash: "#/w/settings", crumb: "Settings", section: "Approvals" },
  "#/v/machine-files": { hash: "#/w/admin", crumb: "Homelab › Files on nodes" },
  // the tabs views had before
  "#/v/overview/releases": { hash: "#/w/dev", crumb: "Development › Releases" },
  "#/v/overview/kb": { hash: "#/w/wiki", crumb: "Knowledge › Infrastructure" },
  "#/v/models/measurements": { hash: "#/w/settings", crumb: "Settings", section: "Measurements" },
  "#/v/applications/rights": { hash: "#/w/settings", crumb: "Settings", section: "Rights and profiles" },
  // a view that became part of another one
  "#/v/inbox": { hash: "#/w/chat", crumb: "Start › Overview" },
  "#/v/nowhere": { hash: "#/w/chat", crumb: "Start › Overview", moved: true },
  // nobody knows it: Start, with a note
  "#/nowhere": { hash: "#/w/chat", crumb: "Start › Overview", moved: true },
};

describe("an address loaded fresh in the navigation shell shows the page it names", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.localStorage.setItem(TOKEN_KEY, "tok");
    setNarrow(false);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  for (const [address, want] of Object.entries(ROUTES)) {
    it(address, async () => {
      const got = await load(address);
      expect(got.crumb).toBe(want.crumb);
      expect(got.hash).toBe(want.hash);
      if (want.section) await waitFor(() => expect(got.section).toBe(want.section));
      if (want.asks) await waitFor(() => expect(got.asked().some((u) => u.includes(want.asks ?? ""))).toBe(true));
      expect(got.moved).toBe(want.moved ? MOVED : null);
    });
  }

  it("drops the note about a moved page once the person moves on", async () => {
    await load("#/nowhere");
    expect(screen.getByText(MOVED)).toBeTruthy();
    const side = screen.getByRole("navigation", { name: "Navigation" });
    fireEvent.click(within(side).getByRole("button", { name: /Knowledge/ }));
    await waitFor(() => expect(window.location.hash).toBe("#/w/wiki"));
    expect(screen.queryByText(MOVED)).toBeNull();
  });

  it("follows a link inside an open page, to another program and within the one shown", async () => {
    const got = await load("#/w/wiki");
    window.location.hash = "#/sheets/s1";
    await waitFor(() => expect(got.asked().some((u) => u.includes("s1"))).toBe(true));
    await waitFor(() => expect(window.location.hash).toBe("#/w/sheets"));
    window.location.hash = "#/sheets/s2";
    await waitFor(() => expect(got.asked().some((u) => u.includes("s2"))).toBe(true));
    await waitFor(() => expect(window.location.hash).toBe("#/w/sheets"));
    expect(document.querySelector(".ws-crumb > span")?.textContent).toBe("Sheets");
  });

  it("goes back to the program shown before a link, and forward to the page it opened", async () => {
    const got = await load("#/w/wiki");
    window.location.hash = "#/sheets/s1";
    await waitFor(() => expect(got.asked().some((u) => u.includes("s1"))).toBe(true));
    await waitFor(() => expect(window.location.hash).toBe("#/w/sheets"));
    window.history.back();
    await waitFor(() => expect(window.location.hash).toBe("#/w/wiki"));
    await waitFor(() => expect(document.querySelector(".ws-crumb > span")?.textContent).toBe("Knowledge › Handbook"));
    window.history.forward();
    await waitFor(() => expect(window.location.hash).toBe("#/w/sheets"));
    await waitFor(() => expect(document.querySelector(".ws-crumb > span")?.textContent).toBe("Sheets"));
  });

  // nothing used last (a fresh account, cleared preferences, a program that is gone): Start (#115)
  describe("a bare address with no program used last opens Start", () => {
    const remembering = (focus: string | null, startAt = 10) => {
      const b = boot();
      b.prefs.desktop = { ...b.prefs.desktop!, open: focus ? [focus] : [], focus };
      // the hub lists the programs by position
      b.workspaces = b.workspaces
        .map((w) => (w.key === "chat" ? { ...w, position: startAt } : w))
        .sort((x, y) => x.position - y.position);
      return b;
    };
    for (const address of ["#/", "#/w"]) {
      it(`${address}, nothing remembered`, async () => {
        const got = await load(address, remembering(null));
        expect(got.hash).toBe("#/w/chat");
        expect(got.crumb).toMatch(/^Start/);
      });
    }
    it("Start is not the first program by position", async () => {
      const got = await load("#/", remembering(null, 30));
      expect(got.hash).toBe("#/w/chat");
      expect(got.crumb).toMatch(/^Start/);
    });
    it("the program remembered no longer exists", async () => {
      const got = await load("#/", remembering("gone", 30));
      expect(got.hash).toBe("#/w/chat");
    });
    it("the program remembered is still there: that program", async () => {
      const got = await load("#/", remembering("wiki", 30));
      expect(got.hash).toBe("#/w/wiki");
    });
  });

  it("tells where tasks come from on the bare tasks address", async () => {
    await load("#/tasks");
    expect(screen.getByRole("heading", { name: "No task open" })).toBeTruthy();
  });
});
