import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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

  describe("a file with long lines", () => {
    /** Reads as the node does (node/internal/workshop, repo.read): at most 400 lines and 24 KB, cut
     *  inside a line, with a notice below that the node counts as a line. */
    const nodeRead =
      (file: string[], limit = 24 << 10) =>
      (init?: RequestInit) => {
        const { input } = JSON.parse(String(init?.body)) as {
          input: { start_line: number; end_line: number };
        };
        const start = input.start_line;
        let end = Math.min(input.end_line, start + 399, file.length);
        let text = file.slice(start - 1, end).join("\n");
        const truncated = text.length > limit;
        if (truncated) {
          text = `${text.slice(0, limit)}\n[… cut after ${limit} bytes]`;
          end = start + text.split("\n").length - 1;
        }
        return jsonResponse({
          ok: true,
          capability: "repo.read",
          output: {
            text,
            truncated,
            start_line: start,
            end_line: end,
            total_lines: file.length,
            more_after: end < file.length,
          },
        });
      };
    const long = (n: number, width: number) =>
      Array.from({ length: n }, (_, i) => `${i + 1}:`.padEnd(width, "x"));
    const show = (file: string[]) => {
      const mock = mockFetch({
        ...ROUTES,
        "POST /api/nodes/n1/capabilities/repo.read": nodeRead(file),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      render(
        <FilesPage api={api} nodes={[NODE]} refreshNodes={async () => true} />,
      );
      return mock;
    };
    /** Every line shown, as [number beside it, its text]. */
    const shown = () =>
      [...document.querySelectorAll(".files-code > div")].map((row) => [
        Number(row.querySelector(".files-ln")?.textContent),
        row.querySelector(".files-tx")?.textContent ?? "",
      ]);
    const inOrder = (file: string[], from = 1) =>
      file.slice(from - 1).map((text, i) => [from + i, text]);

    it("loses no line at the end of a part", async () => {
      const file = long(700, 100);
      show(file);
      fireEvent.click(await screen.findByText("README.md"));
      for (;;) {
        const before = await waitFor(() => {
          expect(shown().length).toBeGreaterThan(0);
          return shown().length;
        });
        const more = screen.queryByRole("button", { name: "Weitere Zeilen" });
        if (!more) break;
        fireEvent.click(more);
        await waitFor(() => expect(shown().length).toBeGreaterThan(before));
      }
      expect(shown()).toEqual(inOrder(file));
      expect(screen.queryByText(/cut after/)).toBeNull();
    });

    it("loses none above a place in the middle either", async () => {
      const file = long(900, 100);
      show(file);
      await screen.findByText("README.md");
      requestShow({ path: "README.md", from: 700, to: 700 });
      expect(await screen.findByTestId("files-marked")).toBeTruthy();
      const end = shown().at(-1)![0] as number;
      for (;;) {
        const first = shown()[0]![0];
        const earlier = screen.queryByRole("button", { name: "Frühere Zeilen" });
        if (!earlier) break;
        fireEvent.click(earlier);
        await waitFor(() => expect(shown()[0]![0]).not.toBe(first));
      }
      expect(shown()).toEqual(inOrder(file.slice(0, end)));
    });

    it("reaches a marked place below very long lines", async () => {
      const file = long(100, 2000);
      show(file);
      await screen.findByText("README.md");
      requestShow({ path: "README.md", from: 60, to: 60 });
      const marked = await screen.findByTestId("files-marked");
      expect(marked.textContent).toContain(file[59]);
    });

    it("goes up past a very long line in a few steps, not line by line", async () => {
      const file = ["z".repeat(30_000), ...long(399, 20)];
      const mock = show(file);
      await screen.findByText("README.md");
      requestShow({ path: "README.md", from: 330, to: 330 });
      expect(await screen.findByTestId("files-marked")).toBeTruthy();
      let clicks = 0;
      for (;;) {
        const first = shown()[0]![0];
        const earlier = screen.queryByRole("button", { name: "Frühere Zeilen" });
        if (!earlier) break;
        fireEvent.click(earlier);
        clicks++;
        await waitFor(() => expect(shown()[0]![0]).not.toBe(first));
      }
      expect(clicks).toBeLessThan(12);
      expect(shown().slice(1)).toEqual(inOrder(file, 2));
      expect(mock.calls.length).toBeLessThan(60);
    });

    it("keeps an empty line that is a part of its own", async () => {
      const file = ["", ...long(400, 10), ""];
      show(file);
      await screen.findByText("README.md");
      requestShow({ path: "README.md", from: 32, to: 32 }); // starts at line 2
      expect(await screen.findByTestId("files-marked")).toBeTruthy();
      expect(shown()[0]![0]).toBe(2);
      fireEvent.click(screen.getByRole("button", { name: "Frühere Zeilen" }));
      await waitFor(() => expect(shown()[0]![0]).toBe(1));
      fireEvent.click(screen.getByRole("button", { name: "Weitere Zeilen" }));
      await waitFor(() => expect(shown()).toHaveLength(402));
      // the page draws an empty line as a space
      expect(shown()).toEqual(inOrder(file.map((l) => l || " ")));
    });

    it("says that a line is too long to show and goes on with the next", async () => {
      show(["short", "y".repeat(30_000), "last"]);
      fireEvent.click(await screen.findByText("README.md"));
      expect(await screen.findByText("short")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Weitere Zeilen" }));
      expect(await screen.findByText(/^y+ \(der Rest dieser Zeile/)).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Weitere Zeilen" }));
      expect(await screen.findByText("last")).toBeTruthy();
      expect(shown().map((l) => l[0])).toEqual([1, 2, 3]);
    });
  });

  it("fetches a repository for the first time, however long it takes", async () => {
    let calls = 0;
    const mock = mockFetch({
      "GET /api/dev/repos": { repos: [REPO], modes: [], templates: [] },
      "POST /api/nodes/n1/capabilities/repo.list": () =>
        calls < 2
          ? jsonResponse({ ok: false, error: { code: "invalid_args", message: 'repository "app" is not cloned yet: run repo.sync first' } })
          : jsonResponse({ ok: true, output: { files: ["README.md"] } }),
      "POST /api/nodes/n1/capabilities/repo.sync": () =>
        jsonResponse({
          ok: true,
          output: ++calls < 2 ? { running: true, job_id: "a".repeat(24), elapsed_ms: 10 } : { head: "abc" },
        }),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<FilesPage api={api} nodes={[NODE]} refreshNodes={async () => true} />);
    fireEvent.click(await screen.findByRole("button", { name: "Abrufen" }));
    const busy = await screen.findByRole<HTMLButtonElement>("button", { name: "Ruft ab …" });
    expect(busy.disabled).toBe(true);
    expect(await screen.findByText("README.md")).toBeTruthy();
    expect(calls).toBe(2);
  });

  it("drops an answer that comes after another file was opened", async () => {
    const late: (() => void)[] = [];
    const read = (init?: RequestInit) => {
      const { input } = JSON.parse(String(init?.body)) as {
        input: { path: string; start_line: number };
      };
      const slow = input.start_line > 1;
      const answer = jsonResponse({
        ok: true,
        capability: "repo.read",
        output: {
          text: `${input.path} from ${input.start_line}`,
          start_line: input.start_line,
          total_lines: 2,
          more_after: !slow,
        },
      });
      return slow
        ? new Promise<Response>((done) => late.push(() => done(answer)))
        : answer;
    };
    const mock = mockFetch({
      ...ROUTES,
      "POST /api/nodes/n1/capabilities/repo.list": {
        ok: true,
        capability: "repo.list",
        output: { files: ["a.md", "b.md"] },
      },
      "POST /api/nodes/n1/capabilities/repo.read": read,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<FilesPage api={api} nodes={[NODE]} refreshNodes={async () => true} />);
    fireEvent.click(await screen.findByText("a.md"));
    expect(await screen.findByText("a.md from 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Weitere Zeilen" }));
    await waitFor(() => expect(late).toHaveLength(1));
    fireEvent.click(screen.getByRole("treeitem", { name: /b\.md/ }));
    expect(await screen.findByText("b.md from 1")).toBeTruthy();
    late[0]!();
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByText("b.md from 1")).toBeTruthy();
    expect(screen.queryByText("a.md from 2")).toBeNull();
  });

  it("asks the node of the local clone for an external repository, and says so", async () => {
    const external = { ...REPO, id: "x1", kind: "external", node_id: null, name: "far", mode: "read" };
    const clone = { ...REPO, id: "l1", node_id: "n1", name: "far-local", upstream_id: "x1" };
    const mock = mockFetch({
      ...ROUTES,
      "GET /api/dev/repos": { repos: [external, clone], modes: [], templates: [] },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const first = { ...NODE, id: "n0", name: "other-box" };
    render(
      <FilesPage api={api} nodes={[first, NODE]} refreshNodes={async () => true} />,
    );
    await screen.findByText("README.md");
    expect(screen.getByTestId("files-place").textContent).toBe("dev-box");
    fireEvent.change(screen.getByLabelText("Repository"), { target: { value: "far" } });
    expect(screen.getByTestId("files-place").textContent).toContain("far-local auf dev-box");
    expect(await screen.findByText("README.md")).toBeTruthy();
    expect(mock.calls.some((c) => c.url.includes("/api/nodes/n0/"))).toBe(false);
  });
});
