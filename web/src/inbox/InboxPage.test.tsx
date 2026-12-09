import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { INTENT_EVENT, takeIntent } from "../layout/intent";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { InboxItem } from "../types";
import { InboxPage, rowsOf } from "./InboxPage";

function item(id: string, over: Partial<InboxItem> = {}): InboxItem {
  return {
    id,
    application: "chat",
    kind: "task_done",
    title: `Item ${id}`,
    summary: "",
    ref: {},
    urgent: false,
    unresolved: false,
    read: false,
    group: "results",
    created_at: "2026-10-22T09:00:00Z",
    read_at: null,
    resolved_at: null,
    ...over,
  };
}

const counts = (items: InboxItem[]) => ({
  unread: items.filter((i) => !i.read).length,
  urgent: items.filter((i) => i.unresolved).length,
  applications: {} as Record<string, number>,
});

/** A small hub: the items it holds, what each route does to them. */
function hub(start: InboxItem[]) {
  let items = start;
  const patch = (id: string, over: Partial<InboxItem>) => {
    items = items.map((i) => (i.id === id ? { ...i, ...over } : i));
    return items.find((i) => i.id === id)!;
  };
  const mock = mockFetch({
    "GET /api/inbox": () =>
      jsonResponse({
        items: items.filter((i) => !i.read || i.unresolved),
        counts: counts(items),
      }),
    "POST /api/inbox/a/open": () => jsonResponse(patch("a", { read: true })),
    "POST /api/inbox/u/open": () => jsonResponse(patch("u", { read: true })),
    "POST /api/inbox/u/resolve": () =>
      jsonResponse(
        patch("u", {
          unresolved: false,
          group: "results",
          resolved_at: "2026-10-22T10:00:00Z",
        }),
      ),
    "POST /api/inbox/read-all": () => {
      const before = items.filter((i) => !i.read && !i.unresolved).length;
      items = items.map((i) => (i.unresolved ? i : { ...i, read: true }));
      return jsonResponse({ read: before });
    },
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  return { api, mock };
}

describe("InboxPage", () => {
  afterEach(() => vi.restoreAllMocks());

  it("starts one look into a lab digest item and opens its task (D133)", async () => {
    const lab = item("l", {
      kind: "lab_finding",
      application: "admin",
      group: "errors",
      title: "Lab digest: 2 new findings on node-a",
    });
    let looks = 0;
    const mock = mockFetch({
      "GET /api/inbox": () =>
        jsonResponse({ items: [lab], counts: counts([lab]) }),
      "POST /api/inbox/l/open": () => jsonResponse({ ...lab, read: true }),
      "POST /api/lab-digest/look/l": () => {
        looks += 1;
        return jsonResponse({ task_id: "t1", started: looks === 1 });
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const opened = vi.fn();
    window.addEventListener(INTENT_EVENT, opened);
    render(<InboxPage api={api} tick={0} />);
    fireEvent.click(
      await screen.findByText("Lab digest: 2 new findings on node-a"),
    );
    fireEvent.click(await screen.findByTestId("inbox-look"));
    await waitFor(() => expect(looks).toBe(1));
    await waitFor(() => expect(opened).toHaveBeenCalled());
    expect(takeIntent()).toMatchObject({
      module: "page.tasks",
      props: { id: "t1" },
    });
    window.removeEventListener(INTENT_EVENT, opened);
    // the button now shows the task that was started
    expect((await screen.findByTestId("inbox-look")).textContent).toBe(
      "Untersuchung zeigen",
    );
  });

  it("writes a lab digest item in the person's language from its findings (#695)", async () => {
    const lab = item("l", {
      kind: "lab_finding",
      application: "admin",
      group: "errors",
      title: "Lab digest: 4 new findings on node-a",
      summary: "node-a: monitor_down: web",
      ref: {
        total: 4,
        findings: [
          { kind: "monitor_down", node: "node-a", text: "web", params: { monitor: "web" } },
          { kind: "restart", node: "node-a", text: "app oom_killed", params: { component: "app", event: "oom_killed" } },
          { kind: "error_burst", node: "node-a", text: "x", params: { label: "app: timeout", count: 13, usual: "2" } },
        ],
      },
    });
    const old = item("o", { kind: "lab_finding", application: "dev", title: "Lab digest: 1 new finding on node-b" });
    const mock = mockFetch({
      "GET /api/inbox": () => jsonResponse({ items: [lab, old], counts: counts([lab, old]) }),
      "POST /api/inbox/l/open": () => jsonResponse({ ...lab, read: true }),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<InboxPage api={api} tick={0} />);
    // an item made before #695 keeps the hub's text
    expect(await screen.findByText("Lab digest: 1 new finding on node-b")).toBeTruthy();
    fireEvent.click(await screen.findByText("Labor-Übersicht: 4 neue Befunde auf node-a"));
    const summary = (await screen.findByTestId("inbox-reading")).querySelector(".inbox-summary");
    expect(summary?.textContent).toBe(
      [
        "node-a: Monitor web ist ausgefallen",
        "node-a: app wegen Speichermangel beendet",
        "node-a: app: timeout: ×13, sonst ×2",
        "… und 1 weitere",
      ].join("\n"),
    );
  });

  it("marks everything read in one click; what waits for an action stays", async () => {
    const { api, mock } = hub([item("a"), item("b"), item("u", { urgent: true, unresolved: true, group: "decide" })]);
    render(<InboxPage api={api} tick={0} />);
    fireEvent.click(await screen.findByRole("button", { name: "Alle als gelesen markieren" }));
    await waitFor(() => expect(screen.queryByText("Item a")).toBeNull());
    expect(screen.getByText("Item u")).toBeTruthy();
    expect(mock.calls.some((c) => c.method === "POST" && c.url === "/api/inbox/read-all")).toBe(true);
  });

  it("lists what waits, each with the application it comes from", async () => {
    const { api } = hub([
      item("a", { application: "admin", title: "Backup done" }),
      item("b", { application: "dev" }),
    ]);
    render(<InboxPage api={api} tick={0} />);
    expect(await screen.findByText("Backup done")).toBeTruthy();
    const tags = screen.getAllByTestId("app-tag").map((t) => t.textContent);
    expect(tags).toContain("Admin");
    expect(tags).toContain("Dev");
    expect((await screen.findByTestId("inbox-unread")).textContent).toBe("2");
  });

  it("says so when nothing waits", async () => {
    const { api } = hub([]);
    render(<InboxPage api={api} tick={0} />);
    expect(await screen.findByTestId("inbox-empty")).toBeTruthy();
  });

  it("opens an item on a click: it is read and leaves the list", async () => {
    const { api, mock } = hub([
      item("a", { title: "Backup done", summary: "All good." }),
    ]);
    render(<InboxPage api={api} tick={0} />);
    fireEvent.click(await screen.findByRole("button", { name: /Backup done/ }));
    const reading = await screen.findByTestId("inbox-reading");
    expect(within(reading).getByText("All good.")).toBeTruthy();
    expect(
      mock.calls.some(
        (c) => c.method === "POST" && c.url === "/api/inbox/a/open",
      ),
    ).toBe(true);
    await waitFor(() => expect(screen.getByTestId("inbox-empty")).toBeTruthy());
    expect(screen.getByTestId("inbox-reading")).toBeTruthy(); // still open until it is closed
    fireEvent.click(within(reading).getByRole("button", { name: "Schließen" }));
    expect(screen.queryByTestId("inbox-reading")).toBeNull();
  });

  it("keeps an urgent item in the list after it was read, until it is settled", async () => {
    const urgent = item("u", {
      title: "Needs a click",
      urgent: true,
      unresolved: true,
      group: "decide",
    });
    const { api } = hub([urgent]);
    render(<InboxPage api={api} tick={0} />);
    fireEvent.click(
      await screen.findByRole("button", { name: /Needs a click/ }),
    );
    const reading = await screen.findByTestId("inbox-reading");
    expect(
      within(reading).getByText("braucht deine Aufmerksamkeit"),
    ).toBeTruthy();
    expect(screen.queryByTestId("inbox-empty")).toBeNull(); // read, but it stays
    fireEvent.click(
      within(reading).getByRole("button", { name: "Als erledigt markieren" }),
    );
    await waitFor(() => expect(screen.getByTestId("inbox-empty")).toBeTruthy());
  });

  it("shows one list in three groups and offers no board, pin or marks", async () => {
    const { api } = hub([
      item("a", { title: "Backup done" }),
      item("e", { title: "Task failed", kind: "task_failed", group: "errors" }),
      item("d", { title: "Click me", kind: "proposal", urgent: true, unresolved: true, group: "decide" }),
    ]);
    render(<InboxPage api={api} tick={0} />);
    await screen.findByText("Backup done");
    const groups = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(groups).toEqual(["Entscheiden", "Fehler", "Ergebnisse"]);
    expect(within(screen.getByTestId("inbox-group-errors")).getByText("Task failed")).toBeTruthy();
    expect(screen.queryByRole("tab")).toBeNull(); // no "Abgelegt" any more
    fireEvent.click(screen.getByRole("button", { name: /Backup done/ }));
    const reading = await screen.findByTestId("inbox-reading");
    expect(within(reading).queryByRole("button", { name: /Pinnwand/ })).toBeNull();
    expect(within(reading).queryByText(/Post-it|Aufkleber|Kommentar/)).toBeNull();
    expect(within(reading).getByRole("button", { name: "Löschen" })).toBeTruthy();
  });

  it("shows the window an item is about", async () => {
    const heard = vi.fn();
    window.addEventListener(INTENT_EVENT, heard);
    const { api } = hub([
      item("a", {
        title: "A task",
        ref: { module: "page.tasks", props: { id: "t1" } },
      }),
    ]);
    render(<InboxPage api={api} tick={0} />);
    fireEvent.click(await screen.findByRole("button", { name: /A task/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Zeigen" }));
    expect(heard).toHaveBeenCalled();
    expect(takeIntent()).toEqual({ module: "page.tasks", props: { id: "t1" } });
    window.removeEventListener(INTENT_EVENT, heard);
  });

  it("names the Akte of an order and opens it (D138)", async () => {
    const akte = { id: "p1", title: "Backup R" };
    const ref = { module: "page.project", props: { project: "p1" }, akte };
    const { api } = hub([
      item("a", { kind: "order_done", title: "Compare two backup tools", ref }),
      item("c", { kind: "order_done", title: "Backup R", ref }),
    ]);
    render(<InboxPage api={api} tick={0} />);
    const row = await screen.findByRole("button", { name: /Compare two backup tools/ });
    expect(within(row).getByText("Backup R")).toBeTruthy();
    // a confidential Akte's item is called by the Akte: its title is not said twice
    const secret = screen.getByRole("button", { name: /^\S+\s*Backup R/ });
    expect(within(secret).getAllByText("Backup R")).toHaveLength(1);
    fireEvent.click(row);
    const reading = await screen.findByTestId("inbox-reading");
    expect(within(reading).getByText("Ein Auftrag einer Akte ist fertig", { exact: false })).toBeTruthy();
    expect(within(reading).getByTestId("inbox-akte").textContent).toBe("Akte: Backup R");
    fireEvent.click(within(reading).getByRole("button", { name: "Zeigen" }));
    expect(takeIntent()).toEqual({ module: "page.project", props: { project: "p1" } });
  });

  it("offers a retry when the inbox cannot be loaded", async () => {
    const mock = mockFetch({
      "GET /api/inbox": () => jsonResponse({ detail: "down" }, 503),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<InboxPage api={api} tick={0} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Noch einmal" })).toBeTruthy();
  });
});

describe("rowsOf", () => {
  it("bundles the second look's notes per application in the place of the first, a single one stays an item", () => {
    const rows = rowsOf([
      item("a", { kind: "review_hint", application: "dev" }),
      item("b"),
      item("c", { kind: "review_error", application: "dev" }),
      item("d", { kind: "review_hint", application: "chat" }),
    ]);
    expect(rows.map((r) => ("item" in r ? r.item.id : `${r.bundle}:${r.items.map((i) => i.id).join("")}`))).toEqual([
      "dev:ac",
      "b",
      "d",
    ]);
  });
});
