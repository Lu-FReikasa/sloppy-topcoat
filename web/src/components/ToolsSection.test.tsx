import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { makeDetail } from "../test/fixtures";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { NodeCapabilities, ToolCallRow } from "../types";
import { ToolsSection } from "./ToolsSection";

const caps: NodeCapabilities = {
  node: { id: "n1", name: "vm-docker", roles: ["tools"] },
  offered: [
    {
      name: "docker.ps",
      description: "Containers of this host",
      read_only: true,
      input_schema: { properties: { all: { type: "boolean" } } },
    },
    {
      name: "docker.logs",
      description: "Log lines of one container",
      read_only: true,
      input_schema: { required: ["container"], properties: { container: { type: "string" } } },
    },
    {
      name: "docker.restart",
      description: "Restart a container",
      read_only: false,
      input_schema: { required: ["container"], properties: { container: { type: "string" } } },
    },
    {
      // a capability this GUI has no text for (a newer node): its own description is shown
      name: "acme.widgets",
      description: "Widgets of the ACME controller",
      read_only: true,
      input_schema: {},
    },
  ],
  enabled: ["docker.ps", "docker.logs", "docker.restart"],
  usable: ["docker.ps", "docker.logs"],
  named_only: [],
  grants: [],
};

const call: ToolCallRow = {
  id: 7,
  user_id: "u1",
  user: "admin",
  node: "vm-docker",
  capability: "docker.ps",
  input: {},
  via: "gui",
  ok: true,
  code: null,
  error: null,
  output_bytes: 123,
  output_excerpt: '{"total":1}',
  duration_ms: 5,
  created_at: "2026-09-30T08:00:00Z",
};

function setup(routes: Record<string, unknown> = {}, config?: Record<string, unknown>) {
  const mock = mockFetch({
    "GET /api/nodes/n1/capabilities": caps,
    "GET /api/tool-calls?limit=25&node_id=n1": [call],
    "GET /api/users": jsonResponse({ detail: { code: "forbidden" } }, 403),
    ...routes,
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  const node = makeDetail({ id: "n1", name: "vm-docker", connected: true, state: "available" });
  if (config) node.config = config;
  render(<ToolsSection api={api} node={node} />);
  return mock;
}

describe("ToolsSection", () => {
  it("warns when docker is read through the daemon's own socket (#388)", async () => {
    setup({}, { capabilities: ["docker.ps"], tools: {} });
    await screen.findByRole("table");
    expect(screen.getByRole("status").textContent).toContain("unix:///var/run/docker.sock");
  });

  it("does not warn when docker is read through the read proxy (#388)", async () => {
    setup({}, { capabilities: ["docker.ps"], tools: { docker_host: "unix:///run/topcoat-docker-read.sock" } });
    await screen.findByRole("table");
    expect(screen.queryByText(/docker_host/)).toBeNull();
  });

  it("shows a long description in one line and folds the whole text behind it", async () => {
    const inspect = {
      name: "docker.inspect",
      description: "Status details of one container",
      read_only: true,
      input_schema: {},
    };
    setup({ "GET /api/nodes/n1/capabilities": { ...caps, offered: [...caps.offered, inspect] } });
    const table = await screen.findByRole("table");
    const row = within(table)
      .getAllByRole("row")
      .find((r) => r.textContent?.includes("docker.inspect"))!;
    const details = row.querySelector("details")!;
    expect(details.open).toBe(false);
    expect(details.querySelector("summary")?.textContent).toBe("Zustandsdetails eines Containers");
    expect(details.textContent).toContain("Nie seine Umgebungsvariablen.");
    // a short one stays plain text
    const logs = within(table)
      .getAllByRole("row")
      .find((r) => r.textContent?.includes("docker.logs"))!;
    expect(logs.querySelector("details")).toBeNull();
  });

  it("lists the capabilities with their state for the user", async () => {
    setup();
    const table = await screen.findByRole("table");
    // known capabilities in the GUI's language (issue #11), an unknown one as the node sent it
    expect(within(table).getByText(/^Container dieses Docker-Hosts/)).toBeTruthy();
    expect(within(table).queryByText("Containers of this host")).toBeNull();
    expect(within(table).getByText("Widgets of the ACME controller")).toBeTruthy();
    const rows = within(table).getAllByRole("row");
    const restart = rows.find((r) => r.textContent?.includes("docker.restart"));
    expect(restart?.textContent).toContain("nur nach Bestätigung");
    const ps = rows.find((r) => r.textContent?.includes("docker.ps"));
    expect(ps?.textContent).toContain("darfst du nutzen");
    // a capability that changes state can not even be picked
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(["docker.ps", "docker.logs"]);
  });

  it("runs a capability with the typed input and shows the output", async () => {
    const mock = setup({
      "POST /api/nodes/n1/capabilities/docker.logs": {
        ok: true,
        call_id: 8,
        output: { container: "web", lines: 2, log: "line one\nline two" },
        bytes: 99,
        duration_ms: 12,
      },
    });
    await screen.findByRole("table");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "docker.logs" } });
    const box = screen.getByLabelText("Eingabe (JSON)") as HTMLTextAreaElement;
    expect(JSON.parse(box.value)).toEqual({ container: "" }); // the template of the required fields
    fireEvent.change(box, { target: { value: '{"container":"web"}' } });
    fireEvent.click(screen.getByRole("button", { name: "Ausführen" }));
    expect(await screen.findByText(/line one/)).toBeTruthy();
    expect(screen.getByText(/Ergebnis \(99 Bytes, 12 ms\)/)).toBeTruthy();
    const post = mock.calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ input: { container: "web" } });
  });

  it("does not send input that is not a JSON object", async () => {
    const mock = setup();
    await screen.findByRole("table");
    fireEvent.change(screen.getByLabelText("Eingabe (JSON)"), { target: { value: "[1" } });
    fireEvent.click(screen.getByRole("button", { name: "Ausführen" }));
    expect(await screen.findByText("Die Eingabe muss ein JSON-Objekt sein.")).toBeTruthy();
    expect(mock.calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("explains a refusal in words", async () => {
    setup({
      "POST /api/nodes/n1/capabilities/docker.ps": jsonResponse(
        { detail: { code: "not_granted", message: "you may not use docker.ps on this node" } },
        403,
      ),
    });
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Ausführen" }));
    expect(await screen.findByText(/darfst du auf diesem Node nicht nutzen/)).toBeTruthy();
  });

  it("shows the recent calls with their details", async () => {
    setup();
    await screen.findByRole("table");
    expect(await screen.findByText("ok, 123 Bytes")).toBeTruthy();
    expect(screen.getByText('{"total":1}')).toBeTruthy();
  });

  it("says so when nothing may be run", async () => {
    setup({ "GET /api/nodes/n1/capabilities": { ...caps, usable: [] } });
    expect(await screen.findByText(/keine Fähigkeit zum Ausführen/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ausführen" })).toBeNull();
  });

  it("lets an admin grant capabilities per user", async () => {
    const mock = setup({
      "GET /api/users": [
        { id: "u1", name: "admin", role: "admin" },
        { id: "u2", name: "anna", role: "user" },
      ],
      "GET /api/nodes/n1/grants": [{ user_id: "u2", user: "anna", capabilities: ["docker.ps"] }],
      "PUT /api/nodes/n1/grants/u2": { user_id: "u2", capabilities: ["docker.logs", "docker.ps"] },
    });
    const box = await screen.findByRole("checkbox", { name: "anna: docker.logs" });
    expect(
      (screen.getByRole("checkbox", { name: "anna: docker.ps" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect((box as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByRole("checkbox", { name: /admin:/ })).toBeNull(); // admins need no grant
    fireEvent.click(box);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await screen.findByRole("button", { name: "Gespeichert" });
    const put = mock.calls.find((c) => c.method === "PUT");
    expect(put?.body).toEqual({ capabilities: ["docker.logs", "docker.ps"] });
  });

  it("ticks and locks beside “all” only what it covers", async () => {
    const files = { name: "files.read", description: "Reads a file", read_only: true, input_schema: {} };
    const mock = setup({
      "GET /api/nodes/n1/capabilities": { ...caps, offered: [...caps.offered, files], named_only: ["files.read"] },
      "GET /api/users": [{ id: "u2", name: "anna", role: "user" }],
      "GET /api/nodes/n1/grants": [{ user_id: "u2", user: "anna", capabilities: ["docker.ps"] }],
      "PUT /api/nodes/n1/grants/u2": { user_id: "u2", capabilities: ["*", "files.read"] },
    });
    const box = (name: string) => screen.getByRole("checkbox", { name }) as HTMLInputElement;
    fireEvent.click(await screen.findByRole("checkbox", { name: "anna: alle lesenden Fähigkeiten" }));
    expect([box("anna: docker.ps").checked, box("anna: docker.ps").disabled]).toEqual([true, true]);
    expect([box("anna: files.read").checked, box("anna: files.read").disabled]).toEqual([false, false]);
    fireEvent.click(box("anna: files.read"));
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await screen.findByRole("button", { name: "Gespeichert" });
    expect(mock.calls.find((c) => c.method === "PUT")?.body).toEqual({ capabilities: ["*", "files.read"] });
  });

  it("shows no grants section to a user who may not manage them", async () => {
    setup();
    await screen.findByRole("table");
    await waitFor(() => expect(screen.queryByText("Wer was nutzen darf")).toBeNull());
  });
});

describe("capability switches", () => {
  it("switches a whole group and saves the list into the node's config", async () => {
    const mock = setup(
      { "PUT /api/nodes/n1/config": { config: {}, config_hash: "a".repeat(64) } },
      { roles: ["tools"], capabilities: ["system.gone", "docker.ps"] },
    );
    await screen.findByRole("table");
    const group = screen.getByRole<HTMLInputElement>("checkbox", { name: "Alle Fähigkeiten von docker" });
    expect(group.indeterminate).toBe(true);
    expect(screen.queryByRole("button", { name: "Fähigkeiten speichern" })).toBeNull();
    fireEvent.click(group);
    fireEvent.click(screen.getByRole("button", { name: "Fähigkeiten speichern" }));
    await waitFor(() => expect(mock.calls.some((c) => c.method === "PUT")).toBe(true));
    expect(mock.calls.find((c) => c.method === "PUT")?.body).toEqual({
      roles: ["tools"],
      // a capability that is on but not offered right now stays
      capabilities: ["system.gone", "docker.ps", "docker.logs", "docker.restart"],
    });
  });
});
