import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { NodeSummary } from "../types";
import { DevWorkshop } from "./DevWorkshop";

afterEach(() => {
  vi.restoreAllMocks();
});

const repo = (over: object) => ({
  id: "r1",
  name: "app",
  full_name: "acme/app",
  default_branch: "trunk",
  mode: "test-branch",
  test_template: "pytest",
  token_set: true,
  state: null,
  checked_at: null,
  created_at: null,
  ...over,
});

const NODE = {
  id: "n1",
  name: "dev-box",
  connected: true,
  roles: ["dev"],
} as unknown as NodeSummary;

const JOB = "0123456789abcdef01234567";

const cap = (name: string, output: unknown) => ({
  [`POST /api/nodes/n1/capabilities/${name}`]: () =>
    jsonResponse({ ok: true, capability: name, output }),
});

function api(mock: ReturnType<typeof mockFetch>) {
  return new ApiClient({ token: "t", fetchImpl: mock.fetch });
}

describe("DevWorkshop", () => {
  it("shows the state and the diff, and runs the tests with the repository's name", async () => {
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [repo({})], modes: [], templates: [] },
      ...cap("repo.status", {
        branch: "topcoat/fix",
        head: "abc123",
        last_commit: "first",
        changed: ["M a.py"],
      }),
      ...cap("repo.diff", {
        diff: "diff --git a/a.py b/a.py\n+x = 1\n",
        masked: 0,
      }),
      ...cap("repo.test_start", { repo: "app", job_id: JOB, state: "running" }),
      ...cap("repo.test_status", {
        repo: "app",
        job_id: JOB,
        state: "passed",
        running: false,
        passed: true,
        exit_code: 0,
        log: "3 passed",
      }),
    });
    render(<DevWorkshop api={api(mock)} nodes={[NODE]} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Stand und Änderung" }),
    );
    expect(await screen.findByText(/\+x = 1/)).toBeTruthy();
    expect(screen.getByText(/topcoat\/fix/)).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Tests laufen lassen" }),
    );
    expect(await screen.findByText("Tests bestanden.")).toBeTruthy();
    expect(screen.getByText("3 passed")).toBeTruthy();
    const start = mock.calls.find((c) => c.url.endsWith("/repo.test_start"));
    expect(start?.body).toEqual({ input: { repo: "app" } });
    const ask = mock.calls.find((c) => c.url.endsWith("/repo.test_status"));
    expect(ask?.body).toEqual({
      input: { repo: "app", job_id: JOB, wait_seconds: 10 },
    });
    // a test run is never one synchronous call: that one is cut off after seconds
    expect(mock.calls.some((c) => c.url.endsWith("/repo.test"))).toBe(false);
  });

  it("keeps asking while the run goes on and can cancel it", async () => {
    let canceled = false;
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [repo({})], modes: [], templates: [] },
      ...cap("repo.test_start", { repo: "app", job_id: JOB, state: "running" }),
      "POST /api/nodes/n1/capabilities/repo.test_status": () =>
        jsonResponse({
          ok: true,
          output: canceled
            ? {
                state: "canceled",
                running: false,
                passed: false,
                exit_code: -1,
                log: "",
              }
            : {
                state: "running",
                running: true,
                elapsed_ms: 4000,
                log: "collecting …",
              },
        }),
      "POST /api/nodes/n1/capabilities/repo.test_cancel": () => {
        canceled = true;
        return jsonResponse({
          ok: true,
          capability: "repo.test_cancel",
          output: { state: "canceled" },
        });
      },
    });
    render(<DevWorkshop api={api(mock)} nodes={[NODE]} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Tests laufen lassen" }),
    );
    expect(await screen.findByText(/laufen seit 4 s/)).toBeTruthy();
    expect(screen.getByText("collecting …")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Lauf abbrechen" }));
    expect(await screen.findByText("Der Lauf wurde abgebrochen.")).toBeTruthy();
    const cancel = mock.calls.find((c) => c.url.endsWith("/repo.test_cancel"));
    expect(cancel?.body).toEqual({ input: { repo: "app", job_id: JOB } });
  });

  it("keeps asking for a build that goes on after its call", async () => {
    let done = false;
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [repo({})], modes: [], templates: [] },
      "POST /api/nodes/n1/capabilities/repo.build_node": () =>
        jsonResponse({
          ok: true,
          output: done
            ? { built: true, folder: "out/app/1", artefacts: [] }
            : { running: true, job_id: JOB, elapsed_ms: 12000, log: "go build" },
        }),
    });
    render(<DevWorkshop api={api(mock)} nodes={[NODE]} />);
    fireEvent.change(await screen.findByLabelText("Version"), {
      target: { value: "1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Node bauen" }));
    expect(await screen.findByText(/seit 12 s gebaut/)).toBeTruthy();
    expect(screen.getByText("go build")).toBeTruthy();
    // not over yet: neither done nor failed is said
    expect(screen.queryByText(/^Gebaut/)).toBeNull();
    done = true;
    expect(await screen.findByText(/^Gebaut/)).toBeTruthy();
    const builds = mock.calls.filter((c) => c.url.endsWith("/repo.build_node"));
    expect(builds[0]?.body).toEqual({
      input: { repo: "app", version: "1", wait_seconds: 10 },
    });
    expect(builds.at(-1)?.body).toEqual({
      input: { repo: "app", version: "1", wait_seconds: 10, job_id: JOB },
    });
  });

  it("makes the plain call to a node that does not know how to wait", async () => {
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [repo({})], modes: [], templates: [] },
      "POST /api/nodes/n1/capabilities/repo.sync": (init: RequestInit | undefined) =>
        String(init?.body).includes("wait_seconds")
          ? jsonResponse(
              { detail: { code: "invalid_input", message: "takes only: repo" } },
              422,
            )
          : jsonResponse({ ok: true, output: { head: "abc123" } }),
    });
    render(<DevWorkshop api={api(mock)} nodes={[NODE]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Abrufen" }));
    expect(await screen.findByText(/abc123/)).toBeTruthy();
    expect(mock.calls.at(-1)?.body).toEqual({ input: { repo: "app" } });
  });

  it("builds with a version and says the files are unsigned; a read-only repository has no change buttons", async () => {
    const mock = mockFetch({
      "GET /api/dev/repos": {
        repos: [repo({}), repo({ id: "r2", name: "docs", mode: "read" })],
        modes: [],
        templates: [],
      },
      ...cap("repo.build_node", {
        built: true,
        folder: "out/app/0.1.6-dev1",
        artefacts: [
          {
            name: "topcoat-node-linux-amd64",
            bytes: 2048,
            sha256: "a".repeat(64),
          },
        ],
      }),
    });
    render(<DevWorkshop api={api(mock)} nodes={[NODE]} />);
    await screen.findAllByTestId("workshop-repo");
    expect(
      screen.getAllByRole("button", { name: "Tests laufen lassen" }),
    ).toHaveLength(1);
    fireEvent.change(screen.getByLabelText(/Version/), {
      target: { value: "0.1.6-dev1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Node bauen" }));
    expect(await screen.findByText(/topcoat-node-linux-amd64/)).toBeTruthy();
    expect(screen.getByText(/Unsigniert: Dateien/)).toBeTruthy();
    const call = mock.calls.find((c) => c.url.endsWith("/repo.build_node"));
    expect(call?.body).toEqual({
      input: { repo: "app", version: "0.1.6-dev1", wait_seconds: 10 },
    });
  });

  it("says so when there is no dev node and does not offer to run anything offline", async () => {
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [repo({})], modes: [], templates: [] },
    });
    render(
      <DevWorkshop api={api(mock)} nodes={[{ ...NODE, connected: false }]} />,
    );
    expect(await screen.findByText("Der Dev-Node ist offline.")).toBeTruthy();
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Abrufen" })
          .hasAttribute("disabled"),
      ).toBe(true),
    );
    expect(
      screen
        .getByRole("button", { name: "Prüfen und pushen …" })
        .hasAttribute("disabled"),
    ).toBe(true);
  });

  it("keeps an open push panel when its node drops, but sends nothing until the node is back", async () => {
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [repo({})], modes: [], templates: [] },
    });
    const client = api(mock);
    const view = render(<DevWorkshop api={client} nodes={[NODE]} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Prüfen und pushen …" }),
    );
    fireEvent.change(screen.getByLabelText("Commit-Nachricht"), {
      target: { value: "Fix the list" },
    });
    const send = () =>
      screen.getByRole<HTMLButtonElement>("button", {
        name: "Änderung zeigen",
      });
    expect(send().disabled).toBe(false);
    view.rerender(
      <DevWorkshop api={client} nodes={[{ ...NODE, connected: false }]} />,
    );
    expect(send().disabled).toBe(true);
    expect(
      screen.getByLabelText<HTMLInputElement>("Commit-Nachricht").value,
    ).toBe("Fix the list");
    // the panel can still be closed
    fireEvent.click(screen.getByRole("button", { name: "Prüfen und pushen …" }));
    expect(screen.queryByLabelText("Commit-Nachricht")).toBeNull();
  });

  it("sends each step to the node a repository lives on, and shows the choice only while it counts", async () => {
    const TWO = { ...NODE, id: "n2", name: "dev-two" } as NodeSummary;
    const local = repo({ id: "l1", kind: "local", name: "app-local", full_name: "", node_id: "n2", node: "dev-two", upstream_id: "r1" });
    const external = repo({ kind: "external", mode: "read" });
    const other = repo({ id: "r3", kind: "external", name: "lib", full_name: "acme/lib" });
    const card = { id: "p1", task_id: null, origin: "manual", node: "dev-two", capability: "repo.push", input: {}, reason: "", effect: "", who_notices: "", way_back: "", evidence: [], preview: "+hello", hash: "h", status: "pending", expires_at: null, decided_at: null, result: null, created_at: null };
    let listed = [external, local, other];
    const mock = mockFetch({
      "GET /api/dev/repos": () => jsonResponse({ repos: listed, modes: [], templates: [] }),
      "POST /api/nodes/n2/capabilities/repo.sync": () => jsonResponse({ ok: true, output: {} }),
      "POST /api/dev/repos/l1/push-proposal": () => jsonResponse(card),
      "POST /api/dev/repos/r3/push-proposal": () => jsonResponse(card),
    });
    const { unmount } = render(<DevWorkshop api={api(mock)} nodes={[NODE, TWO]} />);
    const cards = await screen.findAllByTestId("workshop-repo");
    expect(within(cards[0]!).getByTestId("workshop-place").textContent).toContain("app-local auf dev-two");
    expect(within(cards[1]!).getByText("Der Assistent bearbeitet und testet es hier, auf dev-two.")).toBeTruthy();
    expect(within(cards[2]!).queryByTestId("workshop-place")).toBeNull();
    for (const c of [cards[0]!, cards[1]!])
      fireEvent.click(within(c).getByRole("button", { name: "Abrufen" }));
    await waitFor(() =>
      expect(mock.calls.filter((c) => c.url === "/api/nodes/n2/capabilities/repo.sync")).toHaveLength(2),
    );
    // the change is read on the same node as every other step
    const push = async (at: number, id: string) => {
      fireEvent.click(within(cards[at]!).getByRole("button", { name: /^Prüfen und pushen/ }));
      fireEvent.change(within(cards[at]!).getByLabelText("Commit-Nachricht"), { target: { value: "Fix paging" } });
      fireEvent.click(within(cards[at]!).getByRole("button", { name: "Änderung zeigen" }));
      await waitFor(() =>
        expect(mock.calls.some((c) => c.url === `/api/dev/repos/${id}/push-proposal`)).toBe(true),
      );
      return mock.calls.find((c) => c.url === `/api/dev/repos/${id}/push-proposal`)?.body;
    };
    expect(await push(1, "l1")).toEqual({ message: "Fix paging", node_id: "n2" });
    expect(await push(2, "r3")).toEqual({ message: "Fix paging", node_id: "n1" });
    expect(screen.getByLabelText("Dev-Node")).toBeTruthy();
    unmount();
    listed = [external, local];
    render(<DevWorkshop api={api(mock)} nodes={[NODE, TWO]} />);
    await screen.findAllByTestId("workshop-repo");
    expect(screen.queryByLabelText("Dev-Node")).toBeNull();
  });
});
