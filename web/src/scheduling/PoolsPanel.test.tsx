import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { announcePolicyReplaced } from "./policyReplaced";
import { PoolsPanel } from "./PoolsPanel";

const model = (name: string, available = true) => ({
  name,
  loaded: false,
  available,
  kinds: ["chat"],
  kinds_source: "detected" as const,
  kinds_found: ["chat"],
  kinds_found_source: "detected" as const,
  size_mb: 4096,
  tps: name === "big" ? 33.1 : null,
  tags: name === "big" ? ["chat", "26B", "moe"] : ["chat", "4B", "small"],
});

const NO_MODELS = {
  node: "node-files",
  node_id: "n2",
  house: null,
  worker: false,
  connected: true,
  restricted: false,
  max_loaded: null,
  models: [],
};

function setup() {
  let view = {
    default_model: "big",
    nodes: [
      {
        node: "node-nvidia",
        node_id: "n1",
        house: null as string | null,
        worker: false,
        connected: true,
        restricted: false,
        max_loaded: null as number | null,
        models: [model("big"), model("small")],
      },
    ],
  };
  const mock = mockFetch({
    "GET /api/scheduling/pools": () => jsonResponse(view),
    "PUT /api/scheduling/pools": (init?: RequestInit) => {
      const body = JSON.parse(String(init?.body)) as {
        pools: Record<string, { available: string[] }>;
      };
      const avail = body.pools["node-nvidia"]?.available;
      view = {
        ...view,
        nodes: [
          {
            node: "node-nvidia",
            node_id: "n1",
            house: null,
            worker: false,
            connected: true,
            restricted: !!avail,
            max_loaded: view.nodes[0]?.max_loaded ?? null,
            models: ["big", "small"].map((m) =>
              model(m, !avail || avail.includes(m)),
            ),
          },
        ],
      };
      return jsonResponse(view);
    },
    "PUT /api/scheduling/max-loaded": (init?: RequestInit) => {
      const body = JSON.parse(String(init?.body)) as {
        max_loaded: Record<string, number>;
      };
      const node = view.nodes[0];
      if (node)
        view = {
          ...view,
          nodes: [
            { ...node, max_loaded: body.max_loaded["node-nvidia"] ?? null },
          ],
        };
      return jsonResponse(view);
    },
    "PUT /api/scheduling/model-kinds": () => jsonResponse(view),
    "PUT /api/scheduling/house": () => jsonResponse(view),
    "PUT /api/nodes/n1/residents/big": () => jsonResponse({ changed: true }),
    "POST /api/scheduling/model-probes": () => {
      const node = view.nodes[0];
      if (node) {
        const models = node.models.map((m) =>
          m.name === "big"
            ? { ...m, capabilities: { tools: true, embedding: false } }
            : m,
        );
        view = { ...view, nodes: [{ ...node, models }] };
      }
      return jsonResponse({
        results: { tools: { ok: true }, embedding: { ok: false } },
      });
    },
  });
  return { mock, api: new ApiClient({ token: "t", fetchImpl: mock.fetch }) };
}

describe("PoolsPanel", () => {
  it("lists only the nodes that report a model", async () => {
    const node = (nodes: unknown[]) =>
      new ApiClient({
        token: "t",
        fetchImpl: mockFetch({
          "GET /api/scheduling/pools": () => jsonResponse({ default_model: null, nodes }),
        }).fetch,
      });
    const { unmount } = render(
      <PoolsPanel
        api={node([NO_MODELS, { ...NO_MODELS, node: "node-nvidia", node_id: "n1", models: [model("big")] }])}
      />,
    );
    expect(await screen.findByText("node-nvidia")).toBeTruthy();
    expect(screen.queryByText("node-files")).toBeNull();
    unmount();
    render(<PoolsPanel api={node([NO_MODELS])} />);
    expect(await screen.findByText("Kein Node meldet ein Modell.")).toBeTruthy();
    expect(screen.queryByText("node-files")).toBeNull();
  });

  it("puts a node's house model first and sends the house order (issue 2.27)", async () => {
    const node = (name: string, id: string, house: string, rank: number) => ({
      node: name,
      node_id: id,
      house,
      house_rank: rank,
      worker: false,
      connected: true,
      restricted: false,
      max_loaded: null,
      models: [model(house)],
    });
    const view = {
      default_model: "",
      nodes: [
        node("node-desk", "n1", "gpt-oss", 1),
        node("node-tower", "n2", "qwen3-coder", 2),
      ],
    };
    const mock = mockFetch({
      "GET /api/scheduling/pools": () => jsonResponse(view),
      "PUT /api/scheduling/pools": () => jsonResponse(view),
      "PUT /api/scheduling/house": () => jsonResponse(view),
    });
    render(
      <PoolsPanel api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />,
    );
    expect(await screen.findByText(/Platz 2/)).toBeTruthy();
    // the first node has no "First" button, the second has
    expect(
      screen.queryByRole("button", {
        name: "Hausmodell von node-desk zuerst nehmen",
      }),
    ).toBeNull();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Hausmodell von node-tower zuerst nehmen",
      }),
    );
    expect(screen.getByText(/Platz 1/).closest("p")?.textContent).not.toContain(
      "Zuerst",
    );
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    await waitFor(() =>
      expect(mock.calls.some((c) => c.url === "/api/scheduling/house")).toBe(
        true,
      ),
    );
    expect(
      mock.calls.find((c) => c.url === "/api/scheduling/house")?.body,
    ).toEqual({
      house: { "node-desk": "gpt-oss", "node-tower": "qwen3-coder" },
      workers: [],
      order: ["node-tower", "node-desk"],
      on_demand: [],
    });
  });

  it("saves a pool of the models that stay on", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    expect(mock.calls.some((c) => c.url === "/api/scheduling/max-loaded")).toBe(
      false,
    );
    fireEvent.click(await screen.findByLabelText("node-nvidia: big verfügbar"));
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    await waitFor(() =>
      expect(mock.calls.some((c) => c.method === "PUT")).toBe(true),
    );
    expect(mock.calls.find((c) => c.method === "PUT")?.body).toEqual({
      pools: { "node-nvidia": { available: ["small"] } },
    });
  });

  it("limits the models a node holds at once, and a cleared field means no limit", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    fireEvent.change(
      await screen.findByLabelText(
        "node-nvidia: Höchstens so viele Modelle gleichzeitig geladen",
      ),
      {
        target: { value: "1" },
      },
    );
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    await waitFor(() =>
      expect(
        mock.calls.some((c) => c.url === "/api/scheduling/max-loaded"),
      ).toBe(true),
    );
    expect(
      mock.calls.find((c) => c.url === "/api/scheduling/max-loaded")?.body,
    ).toEqual({
      max_loaded: { "node-nvidia": 1 },
    });
  });

  it("sets several kinds of a model by hand, starting from what the hub found", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    const kind = await screen.findByLabelText<HTMLSelectElement>("small: Art");
    fireEvent.change(kind, { target: { value: "manual" } });
    const byHand = within(screen.getByRole("group", { name: "small: von Hand gesetzt" }));
    expect(byHand.getByLabelText<HTMLInputElement>("Chat").checked).toBe(true);
    fireEvent.click(byHand.getByLabelText("Bild"));
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    const sent = () => mock.calls.find((c) => c.url === "/api/scheduling/model-kinds");
    await waitFor(() => expect(sent()).toBeTruthy());
    expect(sent()?.body).toEqual({ model_kinds: { small: ["chat", "vision"] } });
  });

  it("names what the hub found beside a kind set by hand", async () => {
    const byHand = { ...model("small"), kinds: ["embedding"], kinds_source: "manual", kinds_found_source: "gguf" };
    const mock = mockFetch({
      "GET /api/scheduling/pools": { default_model: "", nodes: [{ ...NO_MODELS, models: [byHand] }] },
    });
    render(<PoolsPanel api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    const kind = await screen.findByLabelText<HTMLSelectElement>("small: Art");
    expect(kind.value).toBe("manual");
    expect(kind.options[0]?.textContent).toBe("aus der Datei: Chat");
  });

  it("refuses to save what the hub would read as something else, before anything is sent", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    const save = () => fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    fireEvent.click(await screen.findByRole("button", { name: "Alle aus" }));
    save();
    expect(screen.getByRole("alert").textContent).toContain("node-nvidia: Kein Modell ist an");
    fireEvent.click(screen.getByRole("button", { name: "Alle an" }));
    const limit = screen.getByLabelText("node-nvidia: Höchstens so viele Modelle gleichzeitig geladen");
    for (const bad of ["0", "17", "two"]) {
      fireEvent.change(limit, { target: { value: bad } });
      save();
      expect(screen.getByRole("alert").textContent).toContain("eine Zahl von 1 bis 16");
    }
    fireEvent.change(limit, { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("small: Art"), { target: { value: "manual" } });
    fireEvent.click(within(screen.getByRole("group", { name: "small: von Hand gesetzt" })).getByLabelText("Chat"));
    save();
    expect(screen.getByRole("alert").textContent).toContain("small: Hake mindestens eine Art an");
    expect(mock.calls.some((c) => c.method === "PUT")).toBe(false);
  });

  it("shows what is stored after the policy was replaced, so a save does not write the old view", async () => {
    let limit: number | null = 3;
    const mock = mockFetch({
      "GET /api/scheduling/pools": () =>
        jsonResponse({ default_model: "", nodes: [{ ...NO_MODELS, max_loaded: limit, models: [model("big")] }] }),
    });
    render(<PoolsPanel api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    const field = await screen.findByLabelText<HTMLInputElement>(
      "node-files: Höchstens so viele Modelle gleichzeitig geladen",
    );
    fireEvent.change(field, { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    expect(screen.getByRole("alert")).toBeTruthy();
    limit = null;
    act(() => announcePolicyReplaced());
    await waitFor(() => expect(field.value).toBe(""));
    expect(screen.queryByRole("alert")).toBeNull(); // it was about the value that is gone
  });

  it("shows the speed measured in real answers, only where there is one", async () => {
    const { api } = setup();
    render(<PoolsPanel api={api} />);
    expect(await screen.findByText(/33[.,]1 Token\/s gemessen/)).toBeTruthy();
    expect(screen.getAllByText(/Token\/s gemessen/)).toHaveLength(1);
  });

  it("proves a model on a node and shows what the probes found", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    // a change that is not saved yet stays through the test
    fireEvent.click(await screen.findByLabelText("node-nvidia: small verfügbar"));
    fireEvent.click(
      await screen.findByRole("button", { name: "node-nvidia: big Prüfen" }),
    );
    await waitFor(() =>
      expect(
        mock.calls.some((c) => c.url === "/api/scheduling/model-probes"),
      ).toBe(true),
    );
    expect(
      mock.calls.find((c) => c.url === "/api/scheduling/model-probes")?.body,
    ).toEqual({
      model: "big",
      node: "node-nvidia",
    });
    await waitFor(() =>
      expect(screen.getByTestId("proof-big").textContent).toBe(
        "Werkzeugaufruf: ja · Einbettung: nein",
      ),
    );
    expect(screen.getByLabelText<HTMLInputElement>("node-nvidia: small verfügbar").checked).toBe(false);
  });

  it("offers no test for a model that is not saved as available: the hub refuses it", async () => {
    const mock = mockFetch({
      "GET /api/scheduling/pools": {
        default_model: "",
        nodes: [{ ...NO_MODELS, restricted: true, models: [model("big"), model("small", false)] }],
      },
    });
    render(<PoolsPanel api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    const probe = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });
    await screen.findByText("node-files");
    expect(probe("node-files: big Prüfen").disabled).toBe(false);
    expect(probe("node-files: small Prüfen").disabled).toBe(true);
  });

  it("sends no pool for a node where every model is on", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    await screen.findByLabelText("node-nvidia: big verfügbar");
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    await waitFor(() =>
      expect(mock.calls.some((c) => c.method === "PUT")).toBe(true),
    );
    expect(mock.calls.find((c) => c.method === "PUT")?.body).toEqual({
      pools: {},
    });
  });

  it("sets a house model, which the node then keeps loaded, and a worker", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    fireEvent.change(await screen.findByLabelText("node-nvidia: Hausmodell"), {
      target: { value: "big" },
    });
    fireEvent.click(
      screen.getByLabelText("node-nvidia: Worker für Hintergrundarbeit"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    await waitFor(() =>
      expect(
        mock.calls.some((c) => c.url === "/api/nodes/n1/residents/big"),
      ).toBe(true),
    );
    expect(
      mock.calls.find((c) => c.url === "/api/scheduling/house")?.body,
    ).toEqual({
      house: { "node-nvidia": "big" },
      workers: ["node-nvidia"],
      on_demand: [],
    });
    expect(
      mock.calls.find((c) => c.url === "/api/nodes/n1/residents/big")?.body,
    ).toEqual({
      priority: 50,
      auto_reload: true,
    });
  });

  it("sets a house model on demand: no resident, the hub is told", async () => {
    const { api, mock } = setup();
    render(<PoolsPanel api={api} />);
    fireEvent.change(await screen.findByLabelText("node-nvidia: Hausmodell"), {
      target: { value: "big" },
    });
    fireEvent.click(
      screen.getByLabelText("node-nvidia: Hausmodell nur bei Bedarf laden"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Pools speichern" }));
    await waitFor(() =>
      expect(mock.calls.some((c) => c.url === "/api/scheduling/house")).toBe(
        true,
      ),
    );
    expect(
      mock.calls.find((c) => c.url === "/api/scheduling/house")?.body,
    ).toEqual({
      house: { "node-nvidia": "big" },
      workers: [],
      on_demand: ["node-nvidia"],
    });
    expect(
      mock.calls.some((c) => c.url === "/api/nodes/n1/residents/big"),
    ).toBe(false);
  });

  it("shows the tags of a model and filters by them", async () => {
    const { api } = setup();
    render(<PoolsPanel api={api} />);
    expect(
      (await screen.findByTestId("tags-node-nvidia-big")).textContent,
    ).toContain("moe");
    fireEvent.change(screen.getByLabelText("Tag hinzufügen …"), {
      target: { value: "small" },
    });
    expect(screen.queryByTestId("tags-node-nvidia-big")).toBeNull();
    expect(screen.getByTestId("tags-node-nvidia-small")).toBeTruthy();
    // the chosen tag is a chip that takes it away again
    fireEvent.click(screen.getByRole("button", { name: "small entfernen" }));
    expect(screen.getByTestId("tags-node-nvidia-big")).toBeTruthy();
    // the search reads the name and the tags, every word must match
    fireEvent.change(screen.getByLabelText("Modelle suchen"), {
      target: { value: "26b moe" },
    });
    expect(screen.getByTestId("tags-node-nvidia-big")).toBeTruthy();
    expect(screen.queryByTestId("tags-node-nvidia-small")).toBeNull();
  });
});
