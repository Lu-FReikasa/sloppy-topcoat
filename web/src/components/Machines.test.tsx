import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { hubEvents } from "../data/hubEvents";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { makeNode } from "../test/fixtures";
import type { ActivityView, MachinesView, NodeMetricPoint } from "../types";
import { metersOf } from "./MachineMeters";
import { Overview } from "./Overview";

afterEach(cleanup);

const host = makeNode({ id: "h", name: "node-host", roles: ["gpu"] });
const tool = makeNode({
  id: "t",
  name: "tools-guest",
  gpus: [],
  loaded: [],
  roles: ["tools"],
  ram_total_mb: 8192,
  ram_used_mb: 4096,
  capabilities: ["docker.ps"],
});

const VIEW: MachinesView = {
  machines: [
    {
      key: "host",
      name: "Host",
      kind: "physical",
      host: null,
      configured: true,
      nodes: ["node-host"],
    },
    {
      key: "guest",
      name: "Guest",
      kind: "vm",
      host: "host",
      configured: true,
      nodes: ["tools-guest"],
    },
  ],
  node_machine: { "node-host": "host", "tools-guest": "guest" },
  assign: {},
};

const point = (
  t: number,
  cpu: number | null,
  gpu: number | null,
): NodeMetricPoint => ({
  t,
  ram_used_mb: 1000,
  cpu_util: cpu,
  gpu_util: gpu,
  vram_used_mb: 500,
});

function hub(view: MachinesView = VIEW) {
  const mock = mockFetch({
    "GET /api/machines": () => jsonResponse(view),
    "GET /api/nodes/metrics": () =>
      jsonResponse({
        window_seconds: 1800,
        nodes: {
          h: [point(1, 10, 20), point(2, 30, 60), point(3, 55, 80)],
          t: [point(1, 5, null), point(2, 7, null)],
        },
      }),
    "GET /api/activity": () => jsonResponse({ detail: "n/a" }, 503),
    "PUT /api/machines": (init?: RequestInit) =>
      jsonResponse({ ...VIEW, assign: JSON.parse(String(init?.body)).assign }),
  });
  return { mock, api: new ApiClient({ token: "t", fetchImpl: mock.fetch }) };
}

describe("metersOf", () => {
  it("takes each reading from the node that reports it, the compute node first", () => {
    const m = metersOf([tool, host], {
      h: [point(1, 10, 20), point(2, 30, 60)],
      t: [point(1, 5, null)],
    });
    expect(m.cpu).toEqual([10, 30]);
    expect(m.gpu).toEqual([20, 60]);
    expect(m.ram).toEqual({ usedMb: 8192, totalMb: 32768 });
    expect(m.vram.map((g) => g.totalMb)).toEqual([24576]);
  });

  it("falls back to a tool node for the CPU and leaves out what nobody reports", () => {
    const m = metersOf([tool], { t: [point(1, 5, null), point(2, 7, null)] });
    expect(m.cpu).toEqual([5, 7]);
    expect(m.gpu).toEqual([]);
    expect(m.vram).toEqual([]);
  });

  it("shows nothing for a machine whose nodes are all offline", () => {
    const m = metersOf([{ ...host, state: "offline" }], {
      h: [point(1, 10, 20)],
    });
    expect(m.cpu).toEqual([]);
    expect(m.ram).toBeNull();
    expect(m.vram).toEqual([]);
  });
});

const activityView: ActivityView = {
  nodes: [
    {
      name: "node-host",
      state: "available",
      work: [{ node: "node-host", model: "gemma-12b", kind: "chat", seconds: 12 }],
      queued: { chat: 1, answer: 0, idle: 2 },
      waiting: [
        { place: 0, seconds: 4, kind: "chat", model: "gemma-12b" },
        { place: 2, seconds: 95, kind: "care", model: "qwen-9b" },
      ],
    },
    { name: "tools-guest", state: "available", work: [] },
  ],
  roles: [{ key: "chat", model: "gemma-12b", node: null }],
  background_nodes: [],
  digest: { running: 0, waiting: 0 },
};

function hubWithActivity(view: MachinesView = VIEW) {
  const mock = mockFetch({
    "GET /api/machines": () => jsonResponse(view),
    "GET /api/nodes/metrics": () =>
      jsonResponse({
        window_seconds: 1800,
        nodes: { h: [point(1, 10, 20), point(2, 30, 60), point(3, 55, 80)], t: [point(1, 5, null), point(2, 7, null)] },
      }),
    "GET /api/activity": () => jsonResponse(activityView),
  });
  return new ApiClient({ token: "t", fetchImpl: mock.fetch });
}

describe("Overview by machine", () => {
  it("shows the host as a row with its readings and its tools VM indented in the tools group", async () => {
    const { api } = hub();
    render(<Overview nodes={[host, tool]} loaded error={null} api={api} />);
    const row = await screen.findByTestId("machine-host");
    const vm = screen.getByTestId("tools-guest");
    expect(within(row).getByRole("link", { name: /node-host/ })).toBeTruthy();
    expect(within(vm).getByText("VM auf Host")).toBeTruthy();
    expect(within(screen.getByTestId("tools-table")).queryByTestId("tools-host")).toBeNull();
    expect(vm.className).toContain("mt-vm");
    expect(row.className).not.toContain("mt-vm");
    // a node is not shown as a second thing
    expect(screen.queryByTestId("node-card-h")).toBeNull();
    await waitFor(() => {
      const spark = within(row).getAllByRole("img").map((i) => i.getAttribute("aria-label"));
      expect(spark).toContain("CPU-Last, aktuell 55 %");
      expect(spark).toContain("GPU-Last, aktuell 80 %");
    });
    expect(within(row).getAllByRole("meter").length).toBe(2); // RAM and VRAM
    expect(within(vm).queryByLabelText(/GPU-Last/)).toBeNull();
    expect(within(vm).getAllByRole("meter").length).toBe(1); // RAM only, no VRAM
  });

  it("shows a machine with several nodes as one row with a chip and a link per node", async () => {
    const dev = makeNode({ id: "d", name: "dev-guest", gpus: [], loaded: [], roles: ["dev"] });
    const { api } = hub({
      ...VIEW,
      machines: VIEW.machines.map((m) => (m.key === "guest" ? { ...m, nodes: [...m.nodes, "dev-guest"] } : m)),
      node_machine: { ...VIEW.node_machine, "dev-guest": "guest" },
    });
    render(<Overview nodes={[host, tool, dev]} loaded error={null} api={api} />);
    const guest = await screen.findByTestId("tools-guest");
    expect(screen.getAllByTestId(/^(machine|tools)-/).filter((r) => r.tagName === "TR")).toHaveLength(2);
    const chipT = within(guest).getByTestId("node-chip-t");
    const chipD = within(guest).getByTestId("node-chip-d");
    expect(within(chipT).getByText("Werkzeuge")).toBeTruthy();
    expect(within(chipD).getByText("Entwicklung")).toBeTruthy();
    expect(within(chipD).getByRole("link", { name: /dev-guest/ }).getAttribute("href")).toBe("#/admin/nodes/d");
    expect(within(chipT).getByText("Verfügbar")).toBeTruthy();
  });

  it("keeps the short machine name on screen and gives the full node name as tooltip and label (#77)", async () => {
    const { api } = hub();
    render(<Overview nodes={[host, tool]} loaded error={null} api={api} />);
    const row = await screen.findByTestId("machine-host");
    const link = within(row).getByRole("link", { name: "Details zu node-host anzeigen" });
    expect(link.textContent).toBe("Host");
    expect(link.getAttribute("title")).toBe("node-host");
  });

  it("lists a machine that computes once, with its other nodes on the same row", async () => {
    const both: MachinesView = {
      machines: [{ key: "box", name: "Box", kind: "physical", host: null, configured: true, nodes: ["node-host", "tools-guest"] }],
      node_machine: { "node-host": "box", "tools-guest": "box" },
      assign: {},
    };
    const { api } = hub(both);
    render(<Overview nodes={[tool, host]} loaded error={null} api={api} />);
    const row = await screen.findByTestId("machine-box");
    expect(screen.queryByTestId("tools-table")).toBeNull();
    expect(screen.getAllByText("Box")).toHaveLength(1);
    // the compute node leads the row, so a click on the machine opens it
    expect(within(row).getByRole("link", { name: /node-host, tools-guest|Box/ }).getAttribute("href")).toBe(
      "#/admin/nodes/h",
    );
    expect(within(row).getByTestId("node-chip-t")).toBeTruthy();
  });

  it("shows what runs now, otherwise free and the loaded models, and the waiting work below", async () => {
    const api = hubWithActivity();
    render(<Overview nodes={[host, tool]} loaded error={null} api={api} />);
    const row = await screen.findByTestId("machine-host");
    await waitFor(() => expect(within(row).getByTestId("machine-work").textContent).toContain("gemma-12b · 12 s"));
    expect(within(row).getByTestId("machine-work").textContent).toContain("Chat-Antwort");
    expect(row.textContent).toContain("3 wartend");
    const waiting = screen.getByTestId("waiting-work");
    expect(within(waiting).getByTestId("activity-queued-node-host").textContent).toContain(
      "wartet: 1 Chat, 0 nach einer Antwort, 2 übrige",
    );
    // SCH-03 step 3: the single waiting requests, in the order they will be served
    const list = within(waiting).getByTestId("activity-waiting-node-host");
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("Chat-Antwort"),
      expect.stringContaining("qwen-9b"),
    ]);
    // the tools node is not busy: its tool groups, no work line
    const guest = screen.getByTestId("tools-guest");
    expect(within(guest).queryByTestId("machine-work")).toBeNull();
    expect(within(guest).getByText("Werkzeuge: docker")).toBeTruthy();
    // the standing tasks sit in a collapsed section
    expect((screen.getByTestId("activity-panel") as HTMLDetailsElement).open).toBe(false);
  });

  it("says free for an idle compute node and shows its models", async () => {
    const idle = makeNode({ id: "h", name: "node-host", roles: ["gpu"] });
    const mock = mockFetch({
      "GET /api/machines": () => jsonResponse(VIEW),
      "GET /api/nodes/metrics": () => jsonResponse({ window_seconds: 1800, nodes: {} }),
      "GET /api/activity": () =>
        jsonResponse({ ...activityView, nodes: activityView.nodes.map((n) => ({ ...n, work: [], queued: undefined })) }),
    });
    render(
      <Overview
        nodes={[idle, tool]}
        loaded
        error={null}
        api={new ApiClient({ token: "t", fetchImpl: mock.fetch })}
      />,
    );
    const row = await screen.findByTestId("machine-host");
    await waitFor(() => expect(within(row).getByText("frei")).toBeTruthy());
    expect(within(row).getByText("llama-8b")).toBeTruthy();
    expect(screen.queryByTestId("waiting-work")).toBeNull();
  });

  it("gives a node the machine view does not know a row of its own", async () => {
    const stray = makeNode({ id: "s", name: "node-stray", roles: ["gpu"] });
    const { api } = hub();
    render(<Overview nodes={[host, tool, stray]} loaded error={null} api={api} />);
    await screen.findByTestId("machine-host");
    expect(screen.getByTestId("machine-node:s")).toBeTruthy();
  });

  it("shows no stale values for an offline machine, and never a chat title", async () => {
    const api = hubWithActivity();
    const off = { ...host, state: "offline" as const };
    render(<Overview nodes={[off, tool]} loaded error={null} api={api} />);
    const row = await screen.findByTestId("machine-host");
    expect(within(row).getByText("Offline")).toBeTruthy();
    expect(within(row).queryByRole("meter")).toBeNull();
    expect(within(row).queryByRole("img")).toBeNull();
    expect(row.textContent).not.toContain("llama-8b");
    expect(row.textContent).not.toContain("GB");
  });

  it("shows an asleep machine that the hub is waking, and nothing else of its work (#102)", async () => {
    const view: ActivityView = {
      ...activityView,
      nodes: [
        {
          name: "node-host",
          state: "offline",
          work: [
            { node: "node-host", model: "llama-8b", kind: "chat", seconds: 300 },
            { node: "node-host", model: "gemma-12b", kind: "waking", seconds: 7 },
          ],
        },
      ],
    };
    const mock = mockFetch({
      "GET /api/machines": () => jsonResponse(VIEW),
      "GET /api/nodes/metrics": () => jsonResponse({ window_seconds: 1800, nodes: {} }),
      "GET /api/activity": () => jsonResponse(view),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<Overview nodes={[{ ...host, state: "offline" }, tool]} loaded error={null} api={api} />);
    const row = await screen.findByTestId("machine-host");
    await waitFor(() => expect(within(row).getAllByTestId("machine-work")).toHaveLength(1));
    expect(within(row).getByTestId("machine-work").textContent).toBe("Wird geweckt … gemma-12b · 7 s");
    expect(row.textContent).not.toContain("llama-8b");
  });

  it("lets an admin say which machine is a VM and where it runs", async () => {
    const view: MachinesView = {
      machines: [
        {
          key: "host",
          name: "host",
          kind: "physical",
          host: null,
          configured: false,
          nodes: ["node-host"],
        },
        {
          key: "guest",
          name: "guest",
          kind: "physical",
          host: null,
          configured: false,
          nodes: ["tools-guest"],
        },
      ],
      node_machine: { "node-host": "host", "tools-guest": "guest" },
      assign: {},
    };
    const { api, mock } = hub(view);
    render(
      <Overview nodes={[host, tool]} loaded error={null} api={api} canAdd />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Nodes ordnen" }),
    );
    const list = await screen.findByTestId("machines-list");
    fireEvent.change(
      within(list).getByRole("combobox", { name: "Art von guest" }),
      {
        target: { value: "vm" },
      },
    );
    fireEvent.change(
      within(list).getByRole("combobox", { name: "Host von guest" }),
      {
        target: { value: "host" },
      },
    );
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() =>
      expect(mock.calls.some((c) => c.method === "PUT")).toBe(true),
    );
    const body = mock.calls.find((c) => c.method === "PUT")!.body as {
      machines: { key: string; kind: string; host?: string }[];
      assign: Record<string, string>;
    };
    expect(body.machines.find((m) => m.key === "guest")).toMatchObject({
      kind: "vm",
      host: "host",
    });
    expect(body.machines.find((m) => m.key === "host")?.kind).toBe("physical");
    expect(body.assign).toEqual({}); // the names already say where the nodes are
  });

  it("removes a node left over from an earlier name, and offers it for no other", async () => {
    const old = { key: "old", name: "old", kind: "physical" as const, host: null, configured: true, nodes: [] };
    const { api, mock } = hub({ ...VIEW, machines: [...VIEW.machines, old] });
    render(<Overview nodes={[host, tool]} loaded error={null} api={api} canAdd />);
    fireEvent.click(await screen.findByRole("button", { name: "Nodes ordnen" }));
    const list = await screen.findByTestId("machines-list");
    // host carries a service and a VM, guest a service: only the unused one can go
    const remove = within(list).getAllByRole("button");
    expect(remove.map((b) => b.getAttribute("aria-label"))).toEqual(["old entfernen"]);
    fireEvent.click(remove[0]!);
    expect(within(list).queryByDisplayValue("old")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(mock.calls.some((c) => c.method === "PUT")).toBe(true));
    const body = mock.calls.find((c) => c.method === "PUT")!.body as { machines: { key: string }[] };
    expect(body.machines.map((m) => m.key)).toEqual(["host", "guest"]);
  });
});

describe("what each node is doing now (#831)", () => {
  const busyHost = makeNode({
    id: "h",
    name: "node-host",
    roles: ["gpu"],
    allowed_actions: ["models.load", "node.benchmark", "node.benchmark_cancel"],
  });
  const view: ActivityView = {
    nodes: [
      {
        name: "node-host",
        state: "available",
        compute: true,
        work: [
          { node: "node-host", model: "gemma-12b", kind: "chat", seconds: 30, application: "research" },
        ],
        node_work: [
          {
            kind: "benchmark",
            benchmark_id: "b1",
            models: ["qwen-9b", "gemma-12b"],
            model: "qwen-9b",
            backend: "cpu",
            threads: 6,
            run: 3,
            runs: 5,
            seconds: 1260,
          },
          { kind: "download", model: "mistral-7b", percent: 42, seconds: 95, download_kind: "model" },
          { kind: "load", model: "phi-4" },
        ],
      },
      {
        name: "tools-guest",
        state: "available",
        compute: false,
        work: [],
        tool_calls_running: [{ capability: "docker.ps", via: "agent", task_id: "t-1", seconds: 3 }],
        tool_calls: [
          {
            capability: "logs.read",
            via: "gui",
            task_id: null,
            ok: false,
            code: "timeout",
            at: "2026-12-08T21:00:00Z",
            duration_ms: 30000,
          },
        ],
      },
    ],
    roles: [],
    background_nodes: [],
    digest: { running: 0, waiting: 0 },
  };

  function busyHub() {
    const mock = mockFetch({
      "GET /api/machines": () => jsonResponse(VIEW),
      "GET /api/nodes/metrics": () => jsonResponse({ window_seconds: 1800, nodes: {} }),
      "GET /api/activity": () => jsonResponse(view),
      "POST /api/nodes/h/actions": () =>
        jsonResponse({ ok: true, result: { cancelled: true, benchmark_id: "b1" } }),
    });
    return { mock, api: new ApiClient({ token: "t", fetchImpl: mock.fetch }) };
  }

  it("shows the request with its application, the benchmark, the download and a load on the compute node", async () => {
    const { api } = busyHub();
    render(<Overview nodes={[busyHost, tool]} loaded error={null} api={api} canAdd />);
    const row = await screen.findByTestId("machine-host");
    await waitFor(() => expect(within(row).getAllByTestId("node-own-work")).toHaveLength(3));
    expect(within(row).getByTestId("machine-work").textContent).toContain("gemma-12b · Recherche · 30 s");
    const [bench, download, load] = within(row).getAllByTestId("node-own-work");
    expect(bench!.textContent).toContain("Benchmark");
    expect(bench!.textContent).toContain("qwen-9b · cpu, 6 Threads · Lauf 3 von 5 · 21 min");
    expect(download!.textContent).toContain("mistral-7b · 42 % · 2 min");
    expect(load!.textContent).toContain("phi-4");
    // busy: the loaded models are named after the work, not "free"
    expect(within(row).queryByText("frei")).toBeNull();
    expect(within(row).getByTestId("machine-loaded").textContent).toBe("geladen: llama-8b");
  });

  it("stops the benchmark with its id after a yes, and asks the hub again", async () => {
    const { api, mock } = busyHub();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<Overview nodes={[busyHost, tool]} loaded error={null} api={api} canAdd />);
    const button = await screen.findByRole("button", { name: "Abbrechen" });
    const reads = () => mock.calls.filter((c) => c.url === "/api/activity").length;
    const before = reads();
    fireEvent.click(button);
    await waitFor(() =>
      expect(mock.calls.find((c) => c.method === "POST")?.body).toEqual({
        name: "node.benchmark_cancel",
        args: { benchmark_id: "b1" },
      }),
    );
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    expect(confirm).toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("offers no stop where the node does not allow it or the person may not act", async () => {
    const { api } = busyHub();
    render(<Overview nodes={[{ ...busyHost, allowed_actions: ["models.load"] }, tool]} loaded error={null} api={api} canAdd />);
    await screen.findAllByTestId("node-own-work");
    expect(screen.queryByTestId("benchmark-cancel")).toBeNull();
    cleanup();
    render(<Overview nodes={[busyHost, tool]} loaded error={null} api={busyHub().api} />);
    await screen.findAllByTestId("node-own-work");
    expect(screen.queryByTestId("benchmark-cancel")).toBeNull();
  });

  it("shows a tools node's running call and its last calls with their outcome", async () => {
    const { api } = busyHub();
    render(<Overview nodes={[busyHost, tool]} loaded error={null} api={api} canAdd />);
    const guest = await screen.findByTestId("tools-guest");
    await waitFor(() => expect(within(guest).getByTestId("tool-call-running").textContent).toContain("docker.ps"));
    expect(within(guest).getByTestId("tool-call-running").textContent).toContain("für eine Aufgabe · 3 s");
    const last = within(guest).getByTestId("tool-call-last");
    expect(last.textContent).toContain("logs.read · von Hand");
    expect(last.textContent).toContain("fehlgeschlagen (timeout)");
  });

  it("reads the activity again when the hub reports a node event", async () => {
    const { api, mock } = busyHub();
    render(<Overview nodes={[busyHost, tool]} loaded error={null} api={api} canAdd />);
    await screen.findAllByTestId("node-own-work");
    const reads = () => mock.calls.filter((c) => c.url === "/api/activity").length;
    const before = reads();
    hubEvents.publish({ event: "node_event", data: "{}" });
    await waitFor(() => expect(reads()).toBe(before + 1), { timeout: 3000 });
  });
});
