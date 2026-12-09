import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { takeIntent } from "../layout/intent";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { FolderRelease, NodeDetail, NodeSummary } from "../types";
import { AccessPage } from "./AccessPage";

const MAX_READS = 200;
const MAX_BYTES = 20 * 1024 * 1024;
const USES = 3;

function release(over: Partial<FolderRelease> = {}): FolderRelease {
  return {
    id: "r1",
    node_id: "n1",
    node: "node-amd",
    path: "D:\\Games\\Foo\\logs",
    reason: "the crash log names the module",
    task_id: "t1",
    conversation_id: "c1",
    max_reads: MAX_READS,
    max_bytes: MAX_BYTES,
    uses: USES,
    expires_at: "2026-10-02T16:00:00Z",
    ended_at: null,
    end_reason: null,
    created_at: "2026-10-02T15:30:00Z",
    ...over,
  };
}

const nodes = [
  {
    id: "n1",
    name: "node-amd",
    os: "windows",
    capabilities: ["files.list", "files.read"],
  },
  { id: "n2", name: "node-nvidia", os: "linux", capabilities: ["web.search"] },
] as unknown as NodeSummary[];

const amd = {
  id: "n1",
  name: "node-amd",
  os: "windows",
  config: {
    capabilities: ["files.list", "files.read"],
    tools: { read_roots: ["D:\\Logs"], release_deny: ["savegames"] },
  },
} as unknown as NodeDetail;

describe("AccessPage", () => {
  it("lists every node's releases and ends one, without making any", async () => {
    let live = [
      release(),
      release({
        id: "r2",
        node_id: "n2",
        node: "node-nvidia",
        path: "E:\\Other",
      }),
    ];
    const mock = mockFetch({
      "GET /api/folder-releases": () => jsonResponse({ releases: live }),
      "GET /api/nodes/n1": amd,
      "POST /api/folder-releases/r1/revoke": () => {
        live = live.filter((r) => r.id !== "r1");
        return jsonResponse(
          release({ ended_at: "2026-10-02T15:40:00Z", end_reason: "revoked" }),
        );
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<AccessPage api={api} nodes={nodes} />);
    await screen.findByText("D:\\Games\\Foo\\logs");
    expect(screen.getByText("E:\\Other")).toBeTruthy();
    const [first] = screen.getAllByRole("button", { name: "Jetzt beenden" });
    if (first === undefined) throw new Error("no end button");
    fireEvent.click(first);
    await waitFor(() =>
      expect(screen.queryByText("D:\\Games\\Foo\\logs")).toBeNull(),
    );
    // the page reads and ends; the only write it ever sends is the revoke
    expect(
      mock.calls.filter((c) => c.method !== "GET").map((c) => c.url),
    ).toEqual(["/api/folder-releases/r1/revoke"]);
  });

  it("shows what agents read without a release, only for nodes that read files", async () => {
    const mock = mockFetch({
      "GET /api/folder-releases": { releases: [] },
      "GET /api/nodes/n1": amd,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<AccessPage api={api} nodes={nodes} />);
    await screen.findByText("D:\\Logs");
    expect(
      screen.getByText("Gerade ist kein Ordner freigegeben."),
    ).toBeTruthy();
    expect(screen.getByText("savegames")).toBeTruthy(); // the node's own addition to the deny list
    // a node without file reading is not asked for its details
    expect(mock.calls.some((c) => c.url === "/api/nodes/n2")).toBe(false);
  });

  it("shows the deny list from proto", async () => {
    const mock = mockFetch({ "GET /api/folder-releases": { releases: [] } });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<AccessPage api={api} nodes={[]} />);
    await screen.findByText("Gerade ist kein Ordner freigegeben.");
    const shown = screen.getByTestId("file-access").textContent ?? "";
    for (const name of ["keepass", "*.kdbx", "/proc"])
      expect(shown).toContain(name);
  });

  it("opens the conversation a release belongs to, and none for a release without one", async () => {
    const mock = mockFetch({
      "GET /api/folder-releases": {
        releases: [
          release(),
          release({ id: "r2", path: "D:\\Other", conversation_id: null }),
        ],
      },
      "GET /api/nodes/n1": amd,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<AccessPage api={api} nodes={nodes} />);
    await screen.findByText("D:\\Games\\Foo\\logs");
    const open = screen.getAllByRole("button", { name: "Gespräch öffnen" });
    expect(open).toHaveLength(1);
    takeIntent();
    fireEvent.click(open[0] as HTMLElement);
    expect(takeIntent()).toEqual({ module: "page.chat", props: { id: "c1" } });
  });
});
