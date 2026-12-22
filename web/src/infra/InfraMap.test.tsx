import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { InfraMap } from "./InfraMap";
import { cabling } from "./layout";
import type { InfraEntry, InfraLink, InfraMapView, InfraSource } from "./types";

const link = (to: string, port: number | null, over: Partial<InfraLink> = {}): InfraLink => ({
  to,
  port,
  wireless: false,
  ssid: null,
  speed_mbit: null,
  profile: null,
  native_vlan: null,
  tagged_vlans: [],
  ...over,
});
const entry = (id: string, kind: InfraEntry["kind"], over: Partial<InfraEntry> = {}): InfraEntry => ({
  id,
  kind,
  name: id,
  online: true,
  host: null,
  inferred: false,
  model: null,
  macs: [],
  ips: [],
  vlans: [],
  links: [],
  nodes: [],
  machine: null,
  ...over,
});
const source = (over: Partial<InfraSource> = {}): InfraSource => ({
  node: "tools-alpha",
  part: "topology",
  capability: "omada.topology",
  state: "ok",
  error: null,
  read_at: "2026-12-22T10:00:00Z",
  age_seconds: 5,
  truncated: false,
  notes: [],
  ...over,
});

const ENTRIES = [
  entry("core", "switch"),
  entry("ap", "ap", { links: [link("core", 8, { speed_mbit: 1000, native_vlan: 1, tagged_vlans: [40] })] }),
  entry("big", "host", { vlans: [30], links: [link("core", 24)] }),
  entry("web", "vm", { host: "big", vlans: [30], links: [link("core", 24)], ips: ["10.0.30.5"], inferred: true }),
  entry("lamp", "client", { vlans: [40], links: [link("ap", null, { wireless: true, ssid: "Home" })] }),
  entry("plug", "client", { vlans: [40], links: [link("ap", null, { wireless: true, ssid: "Home" })] }),
  entry("spare", "host", { online: null }),
];
const MAP: InfraMapView = {
  entries: ENTRIES,
  networks: [
    { vlan: 30, name: "Servers", subnet: "10.0.30.0/24" },
    { vlan: 40, name: "IoT", subnet: null },
  ],
  warnings: [],
  sources: [source()],
};

function show(map: InfraMapView = MAP, refreshed: unknown = map) {
  const mock = mockFetch({ "GET /api/infra-map": map, "POST /api/infra-map/refresh": refreshed });
  render(<InfraMap api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
}

describe("cabling", () => {
  it("puts a guest into its host's card, clients into one group, and the unseen aside", () => {
    const { cards, unplaced } = cabling(ENTRIES, new Set());
    const by = new Map(cards.map((c) => [c.id, c]));
    expect([...by.keys()].sort()).toEqual(["ap", "big", "core", "group:ap"]);
    expect(by.get("big")?.rows.map((e) => e.id)).toEqual(["web"]);
    expect(by.get("group:ap")?.rows).toHaveLength(2);
    expect(by.get("group:ap")!.x).toBeGreaterThan(by.get("ap")!.x);
    expect(unplaced.map((e) => e.id)).toEqual(["spare"]);
  });

  it("never lets two cards of a column overlap, also with an open group", () => {
    const { cards } = cabling(ENTRIES, new Set(["group:ap"]));
    for (const a of cards)
      for (const b of cards)
        if (a !== b && a.x === b.x) expect(a.y + a.h <= b.y || b.y + b.h <= a.y).toBe(true);
  });

  it("ends when two devices name each other as their uplink", () => {
    const { cards } = cabling(
      [entry("a", "switch", { links: [link("b", 1)] }), entry("b", "switch", { links: [link("a", 1)] })],
      new Set(),
    );
    expect(cards.filter((c) => c.parent === null)).toHaveLength(1);
  });

  it("keeps a host nobody sees on the plan when its guests are known", () => {
    const { cards, unplaced } = cabling([entry("h", "host"), entry("v", "vm", { host: "h", online: false })], new Set());
    expect(cards.map((c) => c.id)).toEqual(["h"]);
    expect(unplaced).toEqual([]);
  });

  it("keeps a program on a virtual machine in sight, on the card of the machine below", () => {
    const controller = entry("ctl", "controller", { host: "web", inferred: true });
    const { cards } = cabling([...ENTRIES, controller], new Set());
    expect(cards.find((c) => c.id === "big")?.rows.map((e) => e.id)).toEqual(["web", "ctl"]);
  });
});

describe("InfraMap", () => {
  it("shows the cabling, opens a client group and tells what it concluded itself", async () => {
    show();
    const ap = await screen.findByTestId("infra-card-ap");
    expect(ap.textContent).toContain("Port 8 · 1 Gbit/s");
    expect(screen.queryByText("lamp")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Clients: 2/ }));
    expect(screen.getByText("lamp")).toBeTruthy();
    fireEvent.click(screen.getByText("web"));
    const details = screen.getByRole("complementary", { name: "Details" });
    expect(within(details).getByText("10.0.30.5")).toBeTruthy();
    expect(within(details).getByText(/niemand hat es eingetragen/)).toBeTruthy();
  });

  it("highlights a VLAN with the ports that carry it and dims the rest", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: /IoT/ }));
    const dim = (id: string) => screen.getByTestId(`infra-card-${id}`).className.includes("is-dim");
    expect([dim("ap"), dim("group:ap"), dim("core"), dim("big")]).toEqual([false, false, false, true]);
  });

  it("lists hosts with their guests and networks with their members", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Hosts und VMs" }));
    expect(screen.getByRole("heading", { name: "Gäste: 1" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Netze" }));
    expect(screen.getByText(/etwa 10\.0\.30\.0\/24 · Mitglieder: 2/)).toBeTruthy();
    expect(screen.getByText(/Subnetz nicht bekannt/)).toBeTruthy();
  });

  it("lists a program on a virtual machine with the host of that machine", async () => {
    show({ ...MAP, entries: [...ENTRIES, entry("ctl", "controller", { host: "web" })] });
    fireEvent.click(await screen.findByRole("button", { name: "Hosts und VMs" }));
    expect(screen.getByRole("heading", { name: "Gäste: 2" })).toBeTruthy();
    fireEvent.click(screen.getByText("ctl"));
    const details = screen.getByRole("complementary", { name: "Details" });
    expect(within(details).getByText("web")).toBeTruthy();
  });

  it("says when a part is missing or only the last known", async () => {
    show({
      ...MAP,
      sources: [
        source({ state: "not_offered", read_at: null, age_seconds: null }),
        source({ part: "clients", state: "failed", error: "controller down", age_seconds: 600 }),
      ],
    });
    expect(await screen.findByText(/Eine Aktualisierung des Nodes bringt es mit/)).toBeTruthy();
    expect(screen.getByText(/controller down/)).toBeTruthy();
    expect(screen.getByText("Clients: Stand von vor 10 Minuten.")).toBeTruthy();
  });

  it("keeps the stored map when the fresh read fails", async () => {
    show(MAP, jsonResponse({ detail: { code: "x", message: "hub busy" } }, 500));
    expect(await screen.findByTestId("infra-card-core")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByTestId("infra-card-core")).toBeTruthy();
  });
});
