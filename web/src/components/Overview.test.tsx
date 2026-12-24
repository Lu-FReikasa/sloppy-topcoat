import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { makeNode } from "../test/fixtures";
import { ApiClient } from "../api/client";
import { mockFetch } from "../test/mockFetch";
import { Overview } from "./Overview";

describe("Overview (one row per machine)", () => {
  it("shows a single node as one row: readings once, in GB, the node as a badge and a tooltip", () => {
    render(<Overview nodes={[makeNode()]} loaded error={null} />);
    const row = screen.getByTestId("machine-node:n1");
    expect(within(row).getByText("node-nvidia")).toBeTruthy();
    expect(within(row).getByText("Rechnen")).toBeTruthy(); // the kind, a small badge
    expect(within(row).getByText("Verfügbar")).toBeTruthy();
    // no second card with the same readings
    expect(screen.queryByTestId("node-card-n1")).toBeNull();
    expect(screen.getAllByText("node-nvidia")).toHaveLength(1);
    // RAM and VRAM once, as a percentage; the exact figures in one unit as the tooltip
    const meters = within(row).getAllByRole("meter");
    expect(meters.map((m) => m.getAttribute("aria-label"))).toEqual(["RAM", "VRAM"]);
    expect(meters[0]!.getAttribute("aria-valuenow")).toBe("25");
    expect(meters[1]!.getAttribute("aria-valuenow")).toBe("33");
    expect(meters[1]!.closest("[title]")!.getAttribute("title")).toBe("VRAM: Fake GPU: 8,0 / 24,0 GB");
    expect(meters[0]!.closest("[title]")!.getAttribute("title")).toBe("RAM: 8,0 / 32,0 GB");
    expect(row.textContent).not.toContain("MB");
    expect(within(row).getByText("llama-8b")).toBeTruthy();
    expect(within(row).getByRole("link", { name: /node-nvidia/ }).getAttribute("href")).toBe(
      "#/admin/nodes/n1",
    );
  });

  it.each([
    ["available", "Verfügbar"],
    ["busy_gaming", "Spielt"],
    ["degraded", "Eingeschränkt"],
    ["offline", "Offline"],
  ] as const)("shows state %s as %s", (state, label) => {
    render(<Overview nodes={[makeNode({ state })]} loaded error={null} />);
    expect(screen.getByText(label)).toBeTruthy();
  });

  it("handles unknown VRAM usage", () => {
    const node = makeNode({
      gpus: [{ index: 0, name: "Fake AMD", vendor: "amd", vram_total_mb: 16384, vram_used_mb: null }],
      loaded: [],
    });
    render(<Overview nodes={[node]} loaded error={null} />);
    const vram = screen.getByRole("meter", { name: "VRAM" });
    expect(vram.getAttribute("aria-valuenow")).toBeNull();
    expect(vram.getAttribute("aria-valuetext")).toBe("Fake AMD: ? / 16,0 GB");
  });

  it("shows the empty state and the loading hint", () => {
    const { unmount } = render(<Overview nodes={[]} loaded error={null} />);
    expect(screen.getByText(/Noch keine Nodes gekoppelt/)).toBeTruthy();
    expect(screen.queryByTestId("machine-table")).toBeNull();
    unmount();
    render(<Overview nodes={[]} loaded={false} error={null} />);
    expect(screen.getByText("Lade …")).toBeTruthy();
  });

  it("has a table with column headers and a row that can be reached by keyboard", () => {
    render(<Overview nodes={[makeNode()]} loaded error={null} />);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Rechner",
      "Zustand",
      "CPU",
      "GPU",
      "RAM",
      "VRAM",
      "Arbeit / Modelle",
    ]);
    expect(within(table).getByRole("rowheader").textContent).toContain("node-nvidia");
    expect(within(table).getByRole("link", { name: /node-nvidia/ })).toBeTruthy(); // focusable
  });

  it("opens the machine when the row is clicked", () => {
    render(<Overview nodes={[makeNode()]} loaded error={null} />);
    fireEvent.click(within(screen.getByTestId("machine-node:n1")).getByText("llama-8b"));
    expect(window.location.hash).toBe("#/admin/nodes/n1");
  });
});

describe("Overview by node kind", () => {
  const tool = makeNode({
    id: "t1",
    name: "tools-a",
    gpus: [],
    loaded: [],
    roles: ["tools"],
    capabilities: ["web.fetch", "web.search", "dns.lookup"],
  });
  const gpu = makeNode({ roles: ["gpu"] });

  it("shows compute nodes first and the tool nodes apart, in a compact table (#831)", () => {
    render(<Overview nodes={[gpu, tool]} loaded error={null} />);
    const compute = screen.getByRole("region", { name: /^Rechen-Nodes/ });
    const tools = screen.getByRole("region", { name: /^Werkzeug- und Überwachungs-Nodes/ });
    expect(compute.compareDocumentPosition(tools) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(compute).getByTestId("machine-node:n1")).toBeTruthy();
    expect(within(compute).queryByTestId("tools-node:t1")).toBeNull();
    const row = within(tools).getByTestId("tools-node:t1");
    expect(within(row).getByText("Werkzeuge")).toBeTruthy();
    expect(within(row).getByText("Werkzeuge: dns, web")).toBeTruthy();
    // compact: no GPU or VRAM columns, the version instead
    expect(within(tools).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Rechner",
      "Zustand",
      "CPU",
      "RAM",
      "Version",
      "Aufrufe jetzt / zuletzt",
    ]);
    expect(screen.queryByRole("button", { name: /^Werkzeug-Nodes/ })).toBeNull(); // no filter
  });

  it("shows no readings for an offline node", () => {
    render(<Overview nodes={[makeNode({ state: "offline", roles: ["gpu"] })]} loaded error={null} />);
    const row = screen.getByTestId("machine-node:n1");
    expect(within(row).getByText(/keine aktuellen Daten/)).toBeTruthy();
    expect(within(row).queryByRole("meter")).toBeNull();
    expect(row.textContent).not.toContain("GB");
    expect(row.textContent).not.toContain("llama-8b");
  });
});

describe("Overview and the infrastructure map", () => {
  it("shows the map in place of the list, for an admin", async () => {
    const empty = { entries: [], networks: [], warnings: [], sources: [] };
    const mock = mockFetch({ "GET /api/infra-map": empty, "POST /api/infra-map/refresh": empty });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const { unmount } = render(<Overview nodes={[makeNode()]} loaded error={null} api={api} canAdd />);
    fireEvent.click(screen.getByRole("button", { name: "Infrastruktur-Karte" }));
    expect(await screen.findByText(/Kein verbundener Node bietet die Omada-Anbindung an/)).toBeTruthy();
    expect(screen.queryByTestId("machine-table")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Node-Liste" }));
    expect(screen.getByTestId("machine-table")).toBeTruthy();
    unmount();
    render(<Overview nodes={[makeNode()]} loaded error={null} api={api} />);
    expect(screen.queryByRole("button", { name: "Infrastruktur-Karte" })).toBeNull();
  });
});
