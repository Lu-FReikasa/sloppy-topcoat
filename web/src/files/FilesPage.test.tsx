import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { NodeSummary } from "../types";
import { requestShow, takeShow } from "./bus";
import { FilesPage } from "./FilesPage";

afterEach(() => {
  cleanup();
  takeShow();
  vi.restoreAllMocks();
});

const NODE = {
  id: "n1",
  name: "dev-box",
  connected: true,
  roles: ["dev"],
} as unknown as NodeSummary;

const REPO = {
  id: "r1",
  kind: "local",
  node_id: "n1",
  name: "app",
  full_name: "acme/app",
  default_branch: "main",
  mode: "test-branch",
  test_template: "pytest",
  token_set: true,
  state: null,
  checked_at: null,
  created_at: null,
};

const TEXT = Array.from({ length: 60 }, (_, i) => `line ${i + 1}`).join("\n");

const LISTED = () =>
  jsonResponse({
    ok: true,
    capability: "repo.list",
    output: { files: ["README.md", "src/main.py"] },
  });
const refused = () =>
  jsonResponse(
    { detail: { code: "node_offline", message: "node is not connected" } },
    409,
  );
const ROUTES = {
  "GET /api/dev/repos": { repos: [REPO], modes: [], templates: [] },
  "POST /api/nodes/n1/capabilities/repo.list": LISTED,
  "POST /api/nodes/n1/capabilities/repo.read": () =>
    jsonResponse({
      ok: true,
      capability: "repo.read",
      output: {
        text: TEXT,
        start_line: 1,
        total_lines: 60,
        more_after: false,
      },
    }),
};

function setup() {
  const mock = mockFetch(ROUTES);
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  render(
    <FilesPage api={api} nodes={[NODE]} refreshNodes={async () => true} />,
  );
  return { mock };
}

describe("FilesPage", () => {
  it("lists the files of repo.list as a tree and reads a file on click", async () => {
    const { mock } = setup();
    const readme = await screen.findByText("README.md");
    expect(screen.getAllByTestId("files-row").length).toBeGreaterThan(1);
    fireEvent.click(readme);
    expect(await screen.findByText("line 60")).toBeTruthy();
    expect(
      mock.calls.some((c) => c.url.endsWith("/capabilities/repo.read")),
    ).toBe(true);
    expect(screen.queryByTestId("files-marked")).toBeNull();
  });

  it("marks the lines a show request points at", async () => {
    setup();
    await screen.findByText("README.md");
    requestShow({ path: "README.md", from: 5, to: 7 });
    expect(await screen.findByText("line 6")).toBeTruthy();
    expect(screen.getAllByTestId("files-marked")).toHaveLength(3);
  });

  it("says that the node is offline, asks again on a click and loads once it is back", async () => {
    const mock = mockFetch(ROUTES);
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const refreshNodes = vi.fn(async () => true);
    const page = (connected: boolean) => (
      <FilesPage
        api={api}
        nodes={[{ ...NODE, connected }]}
        refreshNodes={refreshNodes}
      />
    );
    const { rerender } = render(page(false));
    expect(
      await screen.findByText(
        /Der Node dev-box ist offline. Die Dateien erscheinen wieder, sobald er verbunden ist/,
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Lade …")).toBeNull();
    expect(mock.calls.some((c) => c.url.includes("/capabilities/"))).toBe(
      false,
    );

    fireEvent.click(screen.getByRole("button", { name: "Erneut versuchen" }));
    expect(await screen.findByText(/Zuletzt geprüft um/)).toBeTruthy();
    expect(refreshNodes).toHaveBeenCalledTimes(1);

    rerender(page(true));
    expect(await screen.findByText("README.md")).toBeTruthy();
    expect(screen.queryByText(/ist offline/)).toBeNull();
  });

  it("says offline too when only the hub's answer shows it, and keeps what was asked to be shown", async () => {
    let gone = true;
    const mock = mockFetch({
      ...ROUTES,
      "POST /api/nodes/n1/capabilities/repo.list": () =>
        gone ? refused() : LISTED(),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    requestShow({ path: "README.md", from: 5, to: 7 });
    render(
      <FilesPage api={api} nodes={[NODE]} refreshNodes={async () => true} />,
    );
    expect(
      await screen.findByText(
        /Der Node dev-box ist offline. Die Dateien erscheinen wieder, sobald er verbunden ist/,
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/nicht in diesem Repository/)).toBeNull();

    gone = false;
    fireEvent.click(screen.getByRole("button", { name: "Erneut versuchen" }));
    expect(await screen.findByText("line 6")).toBeTruthy();
    expect(screen.queryByText(/ist offline/)).toBeNull();
  });

  it("loads by itself when a node the list calls connected answers again", async () => {
    let gone = true;
    const mock = mockFetch({
      ...ROUTES,
      "POST /api/nodes/n1/capabilities/repo.list": () =>
        gone ? refused() : LISTED(),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const lists = () =>
      mock.calls.filter((c) => c.url.includes("repo.list")).length;
    // each report of the node is a new object, still connected
    const page = () => (
      <FilesPage
        api={api}
        nodes={[{ ...NODE }]}
        refreshNodes={async () => true}
      />
    );
    const { rerender } = render(page());
    await screen.findByText(/ist offline/);
    expect(lists()).toBe(1); // a refusal alone does not ask again and again

    gone = false;
    rerender(page());
    expect(await screen.findByText("README.md")).toBeTruthy();
    rerender(page());
    await screen.findByText("README.md");
    expect(lists()).toBe(2); // and a tree that is there is not loaded for every report
  });

  it("says when the check itself failed", async () => {
    const mock = mockFetch(ROUTES);
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <FilesPage
        api={api}
        nodes={[{ ...NODE, connected: false }]}
        refreshNodes={async () => false}
      />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Erneut versuchen" }),
    );
    expect(await screen.findByText("Das hat nicht geklappt.")).toBeTruthy();
    expect(screen.queryByText(/Zuletzt geprüft/)).toBeNull();
  });

  it("hides the tree but keeps an open file while the node is offline, and forgets the old check", async () => {
    const mock = mockFetch(ROUTES);
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const page = (connected: boolean) => (
      <FilesPage
        api={api}
        nodes={[{ ...NODE, connected }]}
        refreshNodes={async () => true}
      />
    );
    const { rerender } = render(page(true));
    fireEvent.click(await screen.findByText("README.md"));
    await screen.findByText("line 6");

    rerender(page(false));
    expect(screen.queryByRole("tree")).toBeNull();
    expect(screen.getByText("line 6")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Erneut versuchen" }));
    await screen.findByText(/Zuletzt geprüft um/);

    rerender(page(true));
    expect(await screen.findByRole("tree")).toBeTruthy();
    await vi.waitFor(() =>
      expect(
        mock.calls.filter((c) => c.url.includes("repo.list")),
      ).toHaveLength(2),
    );
    await screen.findAllByTestId("files-row");
    rerender(page(false));
    await screen.findByText(/ist offline/);
    expect(screen.queryByText(/Zuletzt geprüft/)).toBeNull();
  });

  it("says in the person's language that the node left when a file is opened", async () => {
    const mock = mockFetch({
      ...ROUTES,
      "POST /api/nodes/n1/capabilities/repo.read": refused,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <FilesPage api={api} nodes={[NODE]} refreshNodes={async () => true} />,
    );
    fireEvent.click(await screen.findByText("README.md"));
    expect(await screen.findByText("Der Node ist offline.")).toBeTruthy();
    expect(screen.queryByText("node is not connected")).toBeNull();
  });
});
