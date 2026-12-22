import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { takeIntent } from "../layout/intent";
import type { NodeSummary } from "../types";
import {
  browsable,
  childPath,
  inside,
  MachineFiles,
  parentPath,
} from "./MachineFiles";
import { linesOf, locate, openPlace } from "./place";

const LIST = "POST /api/nodes/n1/capabilities/files.list";
const READ = "POST /api/nodes/n1/capabilities/files.read";
const SEARCH = "POST /api/nodes/n1/capabilities/files.search";
const HIT_OFFSET = 4096;
const HIT_LINE = 88;
const LOG_SIZE = 120;

const nodes = [
  {
    id: "n1",
    name: "node-amd",
    connected: true,
    capabilities: ["files.list", "files.read", "files.search"],
  },
  {
    id: "n2",
    name: "node-nvidia",
    connected: true,
    capabilities: ["web.search"],
  },
] as unknown as NodeSummary[];

function inputOf(init: RequestInit | undefined): Record<string, unknown> {
  return (
    JSON.parse(String(init?.body ?? "{}")) as { input: Record<string, unknown> }
  ).input;
}

const ok = (output: unknown) => jsonResponse({ ok: true, output });

/** The button whose text contains this text (paths hold backslashes, so no patterns). */
async function button(text: string): Promise<HTMLElement> {
  return waitFor(() => {
    const found = screen
      .getAllByRole("button")
      .find((b) => (b.textContent ?? "").includes(text));
    if (found === undefined) throw new Error(`no button with ${text}`);
    return found;
  });
}

function listedPaths(calls: { url: string; body: unknown }[]): unknown[] {
  return calls
    .filter((c) => c.url.endsWith("files.list"))
    .map((c) => (c.body as { input: { path?: unknown } }).input.path);
}

function machine() {
  return mockFetch({
    [LIST]: (init: RequestInit | undefined) => {
      const path = inputOf(init).path;
      if (path === undefined)
        return ok({ roots: [{ path: "D:\\Logs", available: true }] });
      if (path === "D:\\Logs")
        return ok({
          path,
          entries: [
            { name: "plex", kind: "dir" },
            { name: "backup.log", kind: "file", size: LOG_SIZE },
          ],
          truncated: false,
        });
      return ok({ path, entries: [], truncated: false });
    },
    [READ]: (init: RequestInit | undefined) => {
      const input = inputOf(init);
      return ok({
        content: input.offset ? "line at the hit" : "first line\nsecond line",
        next_offset: null,
      });
    },
    [SEARCH]: ok({
      files: [
        {
          path: "D:\\Logs\\backup.log",
          matches: 1,
          shown: [
            { line: HIT_LINE, offset: HIT_OFFSET, text: "ERROR disk full" },
          ],
        },
      ],
    }),
  });
}

describe("MachineFiles", () => {
  it("browses a saved folder, reads a file and opens a search hit, only through files.*", async () => {
    const mock = machine();
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    fireEvent.click(await button("D:\\Logs"));
    fireEvent.click(await button("backup.log"));
    await waitFor(() =>
      expect(screen.getByTestId("machine-reader").textContent).toContain(
        "second line",
      ),
    );

    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "disk" },
    });
    fireEvent.submit(screen.getByRole("searchbox"));
    fireEvent.click(await screen.findByTestId("machine-hit"));
    expect(await screen.findByText("line at the hit")).toBeTruthy();

    const posted = mock.calls.filter((c) => c.method === "POST");
    // read only: nothing but the node's three file capabilities, on the node that offers them
    expect(new Set(posted.map((c) => c.url.split("/").at(-1)))).toEqual(
      new Set(["files.list", "files.read", "files.search"]),
    );
    expect(posted.every((c) => c.url.startsWith("/api/nodes/n1/"))).toBe(true);
    const reads = posted
      .filter((c) => c.url.endsWith("files.read"))
      .map((c) => (c.body as { input: unknown }).input);
    expect(reads).toEqual([
      { path: "D:\\Logs\\backup.log" },
      { path: "D:\\Logs\\backup.log", offset: HIT_OFFSET },
    ]);
  });

  it("goes into a folder and back up to the saved folders", async () => {
    const mock = machine();
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    fireEvent.click(await button("D:\\Logs"));
    fireEvent.click(await button("plex"));
    await waitFor(() =>
      expect(listedPaths(mock.calls)).toContain("D:\\Logs\\plex"),
    );
    fireEvent.click(await button("D:\\Logs\\plex")); // the row that goes up
    await waitFor(() =>
      expect(listedPaths(mock.calls).at(-1)).toBe("D:\\Logs"),
    );
    fireEvent.click(await button("D:\\Logs")); // up from a saved folder: the saved folders again
    expect(await screen.findByText("D:\\Logs")).toBeTruthy();
  });

  it("says so when no machine has saved folders", () => {
    const api = new ApiClient({ token: "t", fetchImpl: mockFetch({}).fetch });
    render(<MachineFiles api={api} nodes={[nodes[1] as NodeSummary]} />);
    expect(screen.getByTestId("machine-files").textContent).toContain(
      "Auf keinem Rechner sind Ordner",
    );
  });

  it("joins paths with the folder's own separator", () => {
    expect(childPath("D:\\Logs", "a.log")).toBe("D:\\Logs\\a.log");
    expect(childPath("D:\\", "a.log")).toBe("D:\\a.log");
    expect(childPath("/srv/logs", "a.log")).toBe("/srv/logs/a.log");
    expect(browsable(nodes[0] as NodeSummary)).toBe(true);
    expect(browsable(nodes[1] as NodeSummary)).toBe(false);
  });

  it("finds the folder above and the path inside a folder, never above the saved folder", () => {
    expect(parentPath("D:\\Logs\\plex")).toBe("D:\\Logs");
    expect(parentPath("D:\\Logs")).toBe("D:\\");
    expect(parentPath("/srv/logs/")).toBe("/srv");
    expect(parentPath("/srv")).toBe("/");
    expect(inside("/srv/logs", "/srv/logs/a/b.log")).toBe("a/b.log");
    expect(inside("/srv/logs/", "/srv/logs/b.log")).toBe("b.log");
    // the node answered another form of the path (a link resolved): the whole path, not a cut one
    expect(inside("/srv/logs", "/data/logs/b.log")).toBe("/data/logs/b.log");
  });

  it("goes up to a saved folder written with a trailing separator, not above it", async () => {
    const mock = mockFetch({
      [LIST]: (init: RequestInit | undefined) => {
        const path = inputOf(init).path;
        if (path === undefined)
          return ok({ roots: [{ path: "/srv/logs/", available: true }] });
        if (path === "/srv/logs/")
          return ok({ path, entries: [{ name: "app", kind: "dir" }] });
        return ok({ path, entries: [] });
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    fireEvent.click(await button("/srv/logs/"));
    fireEvent.click(await button("app"));
    await waitFor(() =>
      expect(listedPaths(mock.calls)).toContain("/srv/logs/app"),
    );
    fireEvent.click(await button("/srv/logs/app")); // up
    await waitFor(() =>
      expect(listedPaths(mock.calls).at(-1)).toBe("/srv/logs/"),
    );
    expect(listedPaths(mock.calls)).not.toContain("/srv");
  });

  it("shows the newest file when an older read answers last", async () => {
    let releaseSlow: () => void = () => undefined;
    const slow = new Promise<void>((resolve) => {
      releaseSlow = resolve;
    });
    const mock = mockFetch({
      [LIST]: (init: RequestInit | undefined) => {
        const path = inputOf(init).path;
        if (path === undefined)
          return ok({ roots: [{ path: "/srv/logs", available: true }] });
        return ok({
          path,
          entries: [
            { name: "slow.log", kind: "file" },
            { name: "fast.log", kind: "file" },
          ],
        });
      },
      [READ]: async (init: RequestInit | undefined) => {
        if (String(inputOf(init).path).endsWith("slow.log")) {
          await slow;
          return ok({ content: "SLOW", next_offset: null });
        }
        return ok({ content: "FAST", next_offset: null });
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    fireEvent.click(await button("/srv/logs"));
    fireEvent.click(await button("slow.log"));
    fireEvent.click(await button("fast.log"));
    expect(await screen.findByText("FAST")).toBeTruthy();
    releaseSlow();
    await slow;
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByTestId("machine-reader").textContent).toContain("FAST");
    expect(screen.getByTestId("machine-reader").textContent).not.toContain(
      "SLOW",
    );
  });

  it("marks a saved folder the node cannot open now", async () => {
    const mock = mockFetch({
      [LIST]: ok({ roots: [{ path: "E:\\Gone", available: false }] }),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    expect((await button("E:\\Gone")).textContent).toContain(
      "gerade nicht erreichbar",
    );
  });

  it("does not go on loading when the hub refused the request", async () => {
    const mock = mockFetch({
      [LIST]: jsonResponse({ detail: "no answer" }, 503),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    expect((await screen.findByRole("alert")).textContent).toContain("no answer");
    expect(screen.queryByText("Lade …")).toBeNull();
  });

  it("drops the error when the node is back and names its folders", async () => {
    let up = false;
    const mock = mockFetch({
      [LIST]: () =>
        up
          ? ok({ roots: [{ path: "/srv/logs", available: true }] })
          : jsonResponse({ detail: "no answer" }, 503),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const page = render(<MachineFiles api={api} nodes={nodes} />);
    await screen.findByRole("alert");
    const away = nodes.map((n) => ({ ...n, connected: false }));
    page.rerender(<MachineFiles api={api} nodes={away} />);
    up = true;
    page.rerender(<MachineFiles api={api} nodes={nodes} />);
    await button("/srv/logs");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("a place a card opened (D139)", () => {
  const PATH = "D:\\Logs\\app.yml";
  const PAGE_END = 30;
  const FILE = "server:\r\n  port: 8080\r\n  name: a\r\ncache:\r\n  size: 10\r\n";
  const place = {
    node_id: "n1",
    node: "node-amd",
    place: "file",
    path: PATH,
    from: 5,
    to: 5,
    old: "  size: 10",
    new: "  size: 20",
  };
  afterEach(() => void takeIntent());

  function setup(text = FILE, list = nodes) {
    const mock = mockFetch({
      [LIST]: ok({ roots: [{ path: "D:\\Logs", available: true }] }),
      [READ]: (init: RequestInit | undefined) => {
        const at = Number(inputOf(init).offset ?? 0);
        const end = at + PAGE_END;
        return ok({
          content: text.slice(at, end),
          next_offset: end < text.length ? end : null,
        });
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={list} />);
    return mock;
  }

  it("opens the file at the lines, past the first page, with the suggestion beside it", async () => {
    expect(openPlace(place)).toBe(true);
    expect(takeIntent()?.module).toBe("page.machine-files");
    const mock = setup();
    expect((await screen.findByTestId("machine-marked")).textContent).toBe(
      "5  size: 10",
    );
    const beside = screen.getByTestId("machine-suggestion").textContent ?? "";
    expect(beside).toContain("  size: 10");
    expect(beside).toContain("  size: 20");
    // it only read: no other capability was asked
    const asked = new Set(mock.calls.map((c) => c.url.split("/").pop()));
    expect([...asked].sort()).toEqual(["files.list", "files.read"]);
    fireEvent.click(await button("Vorschlag ausblenden"));
    expect(screen.queryByTestId("machine-suggestion")).toBeNull();
    expect(screen.getByTestId("machine-reader").textContent).toContain("8080");
  });

  it("opens a place while the page already stands there", async () => {
    setup();
    await button("D:\\Logs");
    act(() => void openPlace(place));
    expect(await screen.findByTestId("machine-marked")).toBeTruthy();
  });

  it("follows the lines when the file changed above them", async () => {
    openPlace(place);
    setup(`# new\n${FILE}`);
    expect((await screen.findByTestId("machine-marked")).textContent).toBe(
      "6  size: 10",
    );
  });

  it("says when the lines are gone, and marks nothing", async () => {
    openPlace(place);
    setup("server:\n  port: 8080\n");
    await waitFor(() =>
      expect(screen.getByTestId("machine-suggestion").textContent).toContain(
        "(vorher Zeile 5) ist nicht mehr in der Datei",
      ),
    );
    expect(screen.queryByTestId("machine-marked")).toBeNull();
    const beside = screen.getByTestId("machine-suggestion").textContent;
    expect(beside).not.toContain("Die Zeilen jetzt");
  });

  it("never reads the path on another machine when its own is away", async () => {
    openPlace({ ...place, node_id: "n9" });
    const mock = setup();
    expect((await screen.findByRole("alert")).textContent).toContain(PATH);
    await button("D:\\Logs");
    expect(mock.calls.some((c) => c.url.endsWith("files.read"))).toBe(false);
  });

  it("keeps saying why the place cannot be read when the folders answer later", async () => {
    let folders: (r: Response) => void = () => undefined;
    openPlace(place);
    const mock = mockFetch({
      [LIST]: () => new Promise<Response>((r) => (folders = r)),
      [READ]: jsonResponse({ detail: "not released" }, 403),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<MachineFiles api={api} nodes={nodes} />);
    await screen.findByRole("alert");
    act(() => folders(ok({ roots: [{ path: "D:\\Logs", available: true }] })));
    await button("D:\\Logs");
    expect(screen.getByRole("alert").textContent).toContain("not released");
  });

  it("does not go back to the place when the machine returns", async () => {
    openPlace(place);
    const mock = mockFetch({
      [LIST]: ok({ roots: [{ path: "D:\\Logs", available: true }] }),
      [READ]: ok({ content: FILE, next_offset: null }),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const { rerender } = render(<MachineFiles api={api} nodes={nodes} />);
    await screen.findByTestId("machine-marked");
    const reads = () =>
      mock.calls.filter((c) => c.url.endsWith("files.read")).length;
    const before = reads();
    const away = nodes.map((n) => ({ ...n, connected: false }));
    rerender(<MachineFiles api={api} nodes={away} />);
    expect(screen.getByRole("alert").textContent).toContain(PATH);
    const lists = mock.calls.length;
    rerender(<MachineFiles api={api} nodes={nodes} />);
    await waitFor(() => expect(mock.calls.length).toBeGreaterThan(lists));
    expect(reads()).toBe(before);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("goes to the node's page for a setting, and nowhere for anything else", () => {
    expect(openPlace({ node_id: "n1", place: "node_settings", new: "x" })).toBe(
      true,
    );
    expect(takeIntent()).toEqual({ module: "page.node", props: { id: "n1" } });
    for (const bad of [
      null,
      "x",
      {},
      { ...place, node_id: 1 },
      { ...place, from: 0 },
      { ...place, to: 1 },
    ])
      expect(openPlace(bad)).toBe(false);
    expect(takeIntent()).toBeNull();
  });

  it("takes the match nearest to where the lines were", () => {
    const at = (from: number) =>
      locate(linesOf("x\ny\nx\ny\nx"), {
        nodeId: "n1",
        path: PATH,
        from,
        to: from,
        old: "x ",
        new: "",
      });
    expect(at(1)).toEqual({ from: 1, to: 1 });
    expect(at(4)).toEqual({ from: 3, to: 3 });
    expect(at(9)).toEqual({ from: 5, to: 5 });
  });
});
