import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { NodeSummary } from "../types";
import { browsable, childPath, MachineFiles } from "./MachineFiles";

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
});
