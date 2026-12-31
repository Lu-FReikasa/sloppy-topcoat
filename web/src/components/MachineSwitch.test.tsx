import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { makeNode } from "../test/fixtures";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { MachineSwitch } from "./MachineSwitch";

afterEach(cleanup);

function setup(nodes: string[]) {
  const mock = mockFetch({
    "GET /api/machines": () =>
      jsonResponse({
        machines: [{ key: "box", name: "Box", kind: "physical", host: null, configured: true, nodes }],
        node_machine: {},
        assign: {},
      }),
    "GET /api/nodes": () =>
      jsonResponse([
        makeNode({ id: "g", name: "node-box", roles: ["gpu"] }),
        makeNode({ id: "d", name: "dev-box", roles: ["dev"] }),
      ]),
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  render(<MachineSwitch api={api} nodeId="d" />);
  return mock;
}

describe("MachineSwitch", () => {
  it("names the machine and links what else runs on it", async () => {
    setup(["node-box", "dev-box"]);
    const nav = await screen.findByRole("navigation", { name: "Nodes auf Box" });
    expect(nav.textContent).toContain("Box");
    expect(screen.getByRole("link", { name: "Entwicklung" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Rechnen" }).getAttribute("href")).toBe("#/admin/nodes/g");
  });

  it("shows nothing for a machine with one node", async () => {
    const mock = setup(["dev-box"]);
    await waitFor(() => expect(mock.calls).toHaveLength(2));
    expect(screen.queryByRole("navigation")).toBeNull();
  });
});
