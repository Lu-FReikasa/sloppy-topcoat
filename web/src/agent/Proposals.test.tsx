import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { takePlace } from "../files/place";
import { takeIntent } from "../layout/intent";
import type { AgentProposal } from "../types";
import { Proposals } from "./Proposals";

function proposal(over: Partial<AgentProposal> = {}): AgentProposal {
  return {
    id: "p1",
    task_id: "t1",
    node: "vm-docker",
    capability: "docker.restart",
    input: { container: "web" },
    reason: "web restarts after an out-of-memory kill (E1)",
    effect: "stops and starts the web container",
    who_notices: "everybody using the web site, about 10 seconds",
    way_back: "nothing to undo",
    evidence: ["E1"],
    hash: "a".repeat(64),
    status: "pending",
    expires_at: "2026-10-02T16:00:00Z",
    decided_at: null,
    result: null,
    created_at: "2026-10-02T15:30:00Z",
    ...over,
  };
}

afterEach(() => {
  window.location.hash = "";
});

function setup(
  routes: Record<string, unknown>,
  proposals: AgentProposal[],
  onChanged = vi.fn(),
) {
  const mock = mockFetch(routes);
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  render(
    <Proposals
      api={api}
      question="Why does web restart?"
      proposals={proposals}
      onChanged={onChanged}
    />,
  );
  return { mock, onChanged };
}

describe("a restart card's target", () => {
  it("shows the container as the node showed it, its stack and what could not be read", () => {
    setup({}, [
      proposal({
        target: {
          at: "2026-10-02T15:30:00Z",
          container: "web",
          image: "nginx:1.27",
          state: "running",
          started_at: "2026-10-01T08:00:00Z",
          restart_count: 2,
          networks: ["site_default"],
          compose_project: "site",
          peers: [{ name: "site-db-1", state: "running" }],
        },
      }),
    ]);
    const box = screen.getByTestId("proposal-target");
    expect(box.textContent).toContain("nginx:1.27");
    expect(box.textContent).toContain("running seit");
    expect(box.textContent).toContain("bisher Neustarts: 2");
    expect(box.textContent).toContain("site_default");
    expect(box.textContent).toContain("site-db-1");
    expect(box.textContent).not.toContain("ließ sich");
  });

  it("says when the node could not be read, and a card without a target shows nothing extra", () => {
    setup({}, [
      proposal({
        target: {
          at: "2026-10-02T15:30:00Z",
          unavailable: "no such container",
        },
      }),
      proposal({ id: "p2" }),
    ]);
    expect(screen.getAllByTestId("proposal-target")).toHaveLength(1);
    expect(
      screen.getByTestId("proposal-target").querySelector("dl"),
    ).toBeNull();
    expect(
      screen.getByText(/Nicht alles ließ sich lesen: no such container/),
    ).toBeTruthy();
  });
});

describe("Proposals", () => {
  it("shows nothing without proposals", () => {
    const { container } = render(
      <Proposals
        api={new ApiClient({ token: "t", fetchImpl: mockFetch({}).fetch })}
        question="q"
        proposals={[]}
        onChanged={() => undefined}
      />,
    );
    expect(container.textContent).toBe("");
  });

  it("shows the exact action, the reason, who notices and the way back", () => {
    setup({}, [proposal()]);
    expect(screen.getByText("docker.restart")).toBeTruthy();
    expect(screen.getByText('{"container":"web"}')).toBeTruthy();
    expect(
      screen.getByText("web restarts after an out-of-memory kill (E1)"),
    ).toBeTruthy();
    expect(
      screen.getByText("everybody using the web site, about 10 seconds"),
    ).toBeTruthy();
    expect(screen.getByText("nothing to undo")).toBeTruthy();
  });

  it("says a node action is one for admins, and only for that kind", () => {
    setup({}, [
      proposal({
        id: "p2",
        kind: "node_action",
        capability: "models.cancel_download",
        input: { model: "qwen3-14b-q4", kind: "model" },
      }),
      proposal(),
    ]);
    expect(screen.getAllByTestId("proposal-node-action")).toHaveLength(1);
    expect(screen.getByTestId("proposal-node-action").textContent).toMatch(
      /Admins/i,
    );
    expect(screen.getByText("models.cancel_download")).toBeTruthy();
  });

  it("runs the one proposal on one click and nothing else", async () => {
    const { mock, onChanged } = setup(
      {
        "POST /api/agent/proposals/p1/execute": proposal({
          status: "executed",
        }),
      },
      [proposal(), proposal({ id: "p2" })],
    );
    fireEvent.click(screen.getAllByRole("button", { name: "Ausführen" })[0]!);
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    const posts = mock.calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.url)).toEqual([
      "/api/agent/proposals/p1/execute",
    ]);
  });

  it("refuses with one click", async () => {
    const { mock, onChanged } = setup(
      {
        "POST /api/agent/proposals/p1/refuse": proposal({ status: "refused" }),
      },
      [proposal()],
    );
    fireEvent.click(screen.getByRole("button", { name: "Ablehnen" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(mock.calls.map((c) => c.url)).toEqual([
      "/api/agent/proposals/p1/refuse",
    ]);
  });

  it("offers no button once a proposal was decided", () => {
    for (const status of [
      "executed",
      "failed",
      "refused",
      "expired",
    ] as const) {
      const { unmount } = render(
        <Proposals
          api={new ApiClient({ token: "t", fetchImpl: mockFetch({}).fetch })}
          question="q"
          proposals={[
            proposal({
              status,
              result: { ok: false, error: { message: "boom" } },
            }),
          ]}
          onChanged={() => undefined}
        />,
      );
      expect(screen.queryByRole("button", { name: "Ausführen" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Ablehnen" })).toBeNull();
      unmount();
    }
  });

  it("says why it did not work and shows an error of the hub", async () => {
    setup(
      {
        "POST /api/agent/proposals/p1/execute": jsonResponse(
          {
            detail: {
              code: "not_pending",
              message: "this proposal is expired",
            },
          },
          409,
        ),
      },
      [proposal()],
    );
    fireEvent.click(screen.getByRole("button", { name: "Ausführen" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });

  it("starts a read-only check after an executed proposal", async () => {
    const { mock } = setup(
      {
        "POST /api/agent/tasks": jsonResponse(
          { id: "t9", status: "queued" },
          201,
        ),
      },
      [
        proposal({
          status: "executed",
          result: { ok: true, output: { restarted: true } },
        }),
      ],
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Prüfen, ob es geholfen hat" }),
    );
    await waitFor(() => expect(window.location.hash).toBe("#/tasks/t9"));
    const body = mock.calls.find((c) => c.method === "POST")?.body as {
      prompt: string;
    };
    expect(body.prompt).toContain("docker.restart");
    expect(body.prompt).toContain("Why does web restart?");
  });

  it("shows a folder release as the folder, with its own button and no raw input", () => {
    setup({}, [
      proposal({
        kind: "folder_release",
        capability: "files.release",
        input: { path: "D:\\Games\\Foo\\logs" },
        evidence: [],
      }),
    ]);
    const line = screen.getByTestId("proposal-folder-release");
    expect(line.textContent).toContain("D:\\Games\\Foo\\logs");
    expect(
      screen.queryByText('{"path":"D:\\\\Games\\\\Foo\\\\logs"}'),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: "Ordner freigeben" }),
    ).toBeTruthy();
  });

  it("ends a release from its card, and offers no follow-up check", async () => {
    const release = {
      id: "r1",
      node_id: "n1",
      node: "vm-docker",
      path: "D:\\Games\\Foo\\logs",
      reason: "crash",
      task_id: null,
      conversation_id: "c1",
      max_reads: 200,
      max_bytes: 20 << 20,
      uses: 0,
      expires_at: "2026-10-02T16:00:00Z",
      ended_at: null,
      end_reason: null,
      created_at: "2026-10-02T15:30:00Z",
    };
    const { mock, onChanged } = setup(
      {
        "POST /api/folder-releases/r1/revoke": {
          ...release,
          ended_at: "2026-10-02T15:40:00Z",
          end_reason: "revoked",
        },
      },
      [
        proposal({
          kind: "folder_release",
          capability: "files.release",
          input: { path: release.path },
          status: "executed",
          result: { ok: true, output: release },
        }),
      ],
    );
    expect(screen.getByTestId("folder-release-done").textContent).toMatch(
      /Freigegeben bis/,
    );
    expect(
      screen.queryByRole("button", { name: /Hat es geholfen|geholfen/i }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Jetzt beenden" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(
      mock.calls.filter((c) => c.method === "POST").map((c) => c.url),
    ).toEqual(["/api/folder-releases/r1/revoke"]);
    expect(screen.getByTestId("folder-release-done").textContent).toMatch(
      /beendet/,
    );
  });

  describe("an open-place card (D139)", () => {
    const input = {
      place: "file",
      path: "/srv/web/config.yml",
      from: 6,
      to: 7,
      old: "  size: 10",
      new: "  size: 20",
    };
    const card = (over: Partial<AgentProposal> = {}) =>
      proposal({
        kind: "open_place",
        capability: "files.show",
        node: "node-amd",
        input,
        preview: "-  size: 10\n+  size: 20",
        evidence: [],
        expires_at: null,
        ...over,
      });
    const output = { node_id: "n1", node: "node-amd", ...input };

    it("shows the place and the suggestion, and the click goes there", async () => {
      setup(
        {
          "POST /api/agent/proposals/p1/execute": card({
            status: "executed",
            result: { ok: true, output },
          }),
        },
        [card()],
      );
      expect(screen.getByTestId("proposal-place").textContent).toBe(
        "/srv/web/config.yml Zeile 6 bis 7",
      );
      expect(screen.getByText(/\+ size: 20/)).toBeTruthy();
      expect(screen.queryByText(/"place"/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Stelle öffnen" }));
      await waitFor(() =>
        expect(takeIntent()?.module).toBe("page.machine-files"),
      );
      expect(takePlace()).toMatchObject({ nodeId: "n1", from: 6, to: 7 });
    });

    it("opens the place again once decided, without a second run", () => {
      const { mock } = setup({}, [
        card({ status: "executed", result: { ok: true, output } }),
      ]);
      expect(screen.getByText("Geöffnet")).toBeTruthy();
      fireEvent.click(
        screen.getByRole("button", { name: "Noch einmal öffnen" }),
      );
      expect(takePlace()?.path).toBe(input.path);
      expect(takeIntent()?.module).toBe("page.machine-files");
      expect(mock.calls).toHaveLength(0);
    });

    it("names the settings page for a setting of the node", () => {
      setup({}, [
        card({ input: { place: "node_settings", new: "x" }, preview: "x" }),
      ]);
      expect(screen.getByTestId("proposal-place").textContent).toContain(
        "node-amd",
      );
      expect(
        screen.getByRole("button", { name: "Einstellungsseite öffnen" }),
      ).toBeTruthy();
    });
  });
});
