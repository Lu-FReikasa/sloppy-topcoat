import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { FolderRelease, NodeDetail } from "../types";
import { FolderReleasesSection } from "./FolderReleasesSection";

function release(over: Partial<FolderRelease> = {}): FolderRelease {
  return {
    id: "r1",
    node_id: "n1",
    node: "node-amd",
    path: "D:\\Games\\Foo\\logs",
    reason: "the crash log names the module",
    task_id: "t1",
    conversation_id: "c1",
    max_reads: 200,
    max_bytes: 20 << 20,
    uses: 3,
    expires_at: "2026-10-02T16:00:00Z",
    ended_at: null,
    end_reason: null,
    created_at: "2026-10-02T15:30:00Z",
    ...over,
  };
}

const node = { id: "n1" } as NodeDetail;

describe("FolderReleasesSection", () => {
  it("lists this node's releases only and ends one on a click", async () => {
    let live = [
      release(),
      release({ id: "r2", node_id: "n2", path: "E:\\Other" }),
    ];
    const mock = mockFetch({
      "GET /api/folder-releases": () => jsonResponse({ releases: live }),
      "POST /api/folder-releases/r1/revoke": () => {
        live = [];
        return jsonResponse(
          release({ ended_at: "2026-10-02T15:40:00Z", end_reason: "revoked" }),
        );
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<FolderReleasesSection api={api} node={node} />);
    await screen.findByText("D:\\Games\\Foo\\logs");
    expect(screen.queryByText("E:\\Other")).toBeNull();
    expect(screen.getByText(/3 von 200/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Jetzt beenden" }));
    await waitFor(() =>
      expect(screen.queryByTestId("folder-releases")).toBeNull(),
    );
    expect(
      mock.calls.filter((c) => c.method === "POST").map((c) => c.url),
    ).toEqual(["/api/folder-releases/r1/revoke"]);
  });

  it("says a release still waits for its question on a line of its own", async () => {
    const mock = mockFetch({
      "GET /api/folder-releases": {
        releases: [release({ task_id: null, uses: 0 })],
      },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<FolderReleasesSection api={api} node={node} />);
    const waiting = await screen.findByText(
      "Wartet auf die nächste Frage im Gespräch.",
    );
    expect(waiting.tagName).toBe("P");
  });

  it("shows nothing when no folder is released", async () => {
    const mock = mockFetch({ "GET /api/folder-releases": { releases: [] } });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const { container } = render(
      <FolderReleasesSection api={api} node={node} />,
    );
    await waitFor(() => expect(mock.calls.length).toBeGreaterThan(0));
    expect(container.textContent).toBe("");
  });
});
