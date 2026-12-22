import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { requestOpen } from "../layout/intent";
import type { ModuleCtx } from "../layout/modules/render";
import type { UiBootstrap } from "../layout/types";
import { bootstrap, setNarrow, workspace } from "../test/layoutFixtures";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { WebShell } from "./WebShell";
import { shellChoice, wantsNav } from "./shell";

function boot(): UiBootstrap {
  const b = bootstrap([
    workspace("chat", ["page.home", "page.library"], { icon: ">_", title: "Chat", position: 10 }),
    workspace("admin", ["page.library", "page.access"], { icon: "~", title: "Homelab", position: 20 }),
    // an employee without an area: no entry
    workspace("research", [], { icon: "~", title: "Research", position: 15 }),
    workspace("settings", ["page.access"], { icon: "::", title: "Settings", position: 95 }),
  ]);
  return { ...b, prefs: { hue: 140, look: "terminal", desktop: { open: [], minimised: [], focus: null, maximised: null, views: {} } } };
}

const DOC = "0a1b2c3d-0000-4000-8000-000000000001";

function show(b = boot(), artifacts: unknown[] = []) {
  const mock = mockFetch({
    "GET /api/ui/bootstrap": () => jsonResponse(b),
    "GET /api/overview/count": { waiting: 3, notices: 4 },
    "GET /api/overview?language=de": { waiting: [], done: [], reports: [] },
    "GET /api/keys": [],
    "GET /api/artifacts": { artifacts },
    "GET /api/reports": { reports: [] },
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  const ctx: ModuleCtx = {
    api,
    me: { id: "u1", name: "Lu", role: "admin" },
    isAdmin: true,
    nodes: [],
    nodesLoaded: true,
    nodesError: null,
    refreshNodes: () => Promise.resolve(true),
    tick: 0,
    inboxTick: 0,
    dispatch: () => undefined,
  };
  render(<WebShell api={api} ctx={ctx} status="live" onSaveLanguage={() => undefined} onLogout={() => undefined} />);
}

describe("the web shell", () => {
  beforeEach(() => {
    setNarrow(false);
    window.location.hash = "#/w";
  });

  it("shows beside the Overview how much waits, and a dot for failures and reminders without their number", async () => {
    show();
    const overview = await screen.findByRole("button", { name: /Übersicht/ });
    expect(await within(overview).findByRole("img", { name: /^Fehler oder Erinnerungen/ })).toBeTruthy();
    expect(overview.textContent).toBe("Übersicht3");
  });

  it("is the browser's default; windows only when chosen, never inside the client", () => {
    window.localStorage.removeItem("topcoat.shell");
    expect(shellChoice()).toBe("nav");
    expect(wantsNav("")).toBe(true);
    expect(wantsNav("?solo=chat")).toBe(false);
    expect(wantsNav("?overlay=1")).toBe(false);
    window.localStorage.setItem("topcoat.shell", "windows");
    expect(wantsNav("")).toBe(false);
  });

  it("lists the areas, shows the views of the open one and moves between them", async () => {
    show();
    const side = await screen.findByRole("navigation", { name: "Navigation" });
    await waitFor(() => expect(within(side).getByRole("button", { name: /Übersicht/ }).textContent).toContain("3"));
    // the Overview is on top, not again under Chat; an area that is opened lists its two views under it
    expect(within(side).getAllByRole("button", { name: /Übersicht/ })).toHaveLength(1);
    expect(within(side).queryByRole("button", { name: "Ergebnisse" })).toBeNull();
    fireEvent.click(within(side).getByRole("button", { name: /Homelab/ }));
    await waitFor(() => expect(window.location.hash).toBe("#/w/admin"));
    expect(within(side).getByRole("button", { name: "Ergebnisse" })).toBeTruthy();
    expect(within(side).queryByRole("button", { name: /Research/ })).toBeNull();
    // an application has its ⚙ to Settings; a view of Settings is one click away
    fireEvent.click(screen.getByRole("button", { name: /Einstellungen von Homelab/ }));
    await waitFor(() => expect(window.location.hash).toBe("#/w/settings"));
  });

  it("opens what a page asks for, in the program that has it", async () => {
    show();
    await screen.findByRole("navigation", { name: "Navigation" });
    requestOpen({ module: "page.access", props: {}, program: "admin" });
    await waitFor(() => expect(window.location.hash).toBe("#/w/admin"));
  });

  it("opens a document from the results, in the area that lists them", async () => {
    show(
      {
        ...boot(),
        ...bootstrap([
          workspace("chat", ["page.home"], { title: "Start", position: 10 }),
          workspace("project", ["page.library"], { title: "Cases", position: 20 }),
        ]),
      },
      [{ id: DOC, kind: "report", title: "Why web restarts", task_id: "t1", conversation_id: null, unread: true, created_at: "2026-12-21T08:00:00Z", updated_at: "2026-12-21T08:00:00Z", application: "dev", auto: false }],
    );
    fireEvent.click(await screen.findByRole("button", { name: "Cases" }));
    fireEvent.click(await screen.findByRole("link", { name: "Why web restarts" }));
    await waitFor(() => expect(document.querySelector(".ws-crumb")?.textContent).toContain("Dokument"));
    expect(window.location.hash).toBe("#/w/project");
  });

  it("opens the document of a link also for a person without the area that lists the results", async () => {
    window.location.hash = "#/w/chat";
    show({ ...boot(), ...bootstrap([workspace("chat", ["page.home"], { title: "Start" })]) });
    await screen.findByRole("navigation", { name: "Navigation" });
    requestOpen({ module: "page.document", props: { kind: "artifact", id: DOC } });
    await waitFor(() => expect(document.querySelector(".ws-crumb")?.textContent).toContain("Dokument"));
    expect(window.location.hash).toBe("#/w/chat");
  });

  it("closes the user menu on Escape and on a click outside, the focus back on its button", async () => {
    show();
    const me = await screen.findByRole("button", { name: /Lu/ });
    fireEvent.click(me);
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(me);
    // a click inside the menu leaves it open; one on the page closes it
    fireEvent.click(me);
    fireEvent.click(screen.getByRole("menu"));
    expect(screen.getByRole("menu")).toBeTruthy();
    me.blur();
    fireEvent.click(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(me);
  });

  it("closes the phone drawer on Escape and on a tap beside it, the focus back on the menu button", async () => {
    setNarrow(true);
    show();
    const side = await screen.findByRole("navigation", { name: "Navigation" });
    const burger = screen.getByRole("button", { name: "Navigation öffnen" });
    const backdrop = () => document.querySelector(".ws-backdrop");
    expect(side.className).toContain("ws-side-closed");
    expect(backdrop()).toBeNull();
    fireEvent.click(burger);
    expect(side.className).not.toContain("ws-side-closed");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(side.className).toContain("ws-side-closed");
    expect(document.activeElement).toBe(burger);
    fireEvent.click(burger);
    burger.blur();
    fireEvent.click(backdrop()!);
    expect(side.className).toContain("ws-side-closed");
    expect(backdrop()).toBeNull();
    expect(document.activeElement).toBe(burger);
  });
});
