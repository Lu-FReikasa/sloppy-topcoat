import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { NodeConfigForm } from "./NodeConfigForm";
import { applyWorkshop, workshopFromConfig } from "./workshopConfigModel";

const CONFIG = {
  roles: ["gpu"],
  runner: { type: "llamaserver", backend: "auto", model_dirs: [] },
  watcher: { grace_seconds: 5, cooldown_seconds: 60, rules: [] },
};

function setup(putRoute: unknown) {
  const mock = mockFetch({ "PUT /api/nodes/n1/config": putRoute });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  const onSaved = vi.fn();
  render(<NodeConfigForm api={api} nodeId="n1" config={CONFIG} onSaved={onSaved} />);
  fireEvent.click(screen.getByRole("button", { name: "Einstellungen ändern" }));
  return { mock, onSaved };
}

describe("NodeConfigForm", () => {
  it("sets the VRAM that stays free with a slider and saves it in the runner config (#673)", async () => {
    const { mock, onSaved } = setup({ config: CONFIG, config_hash: "a".repeat(64) });
    const field = screen.getByText("VRAM, der frei bleibt").closest(".node-config-field") as HTMLElement;
    expect(within(field).queryByRole("slider")).toBeNull(); // automatic until the box is cleared
    fireEvent.click(within(field).getByRole("checkbox"));
    fireEvent.change(within(field).getByRole("slider"), { target: { value: "512" } });
    expect(within(field).getByText("512")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const body = mock.calls[0]?.body as { runner: Record<string, unknown> };
    expect(body.runner.fit_margin_mb).toBe(512);
  });

  it("saves a changed backend and keeps the keys the form does not show", async () => {
    const { mock, onSaved } = setup({ config: CONFIG, config_hash: "a".repeat(64) });
    fireEvent.change(screen.getByLabelText("Backend"), { target: { value: "vulkan" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const body = mock.calls[0]?.body as { runner: Record<string, unknown>; roles: string[] };
    expect(body.runner.backend).toBe("vulkan");
    expect(body.runner.type).toBe("llamaserver");
    expect(body.roles).toEqual(["gpu"]);
  });

  it("shows the hub's rejection and keeps the form open", async () => {
    const { onSaved } = setup(() =>
      jsonResponse(
        { detail: { code: "invalid_config", message: "node_config: runner/backend: bad" } },
        400,
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Vom Hub abgelehnt: node_config: runner/backend: bad",
    );
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Backend")).toBeTruthy();
  });

  it("refuses a malformed llama.cpp release before it reaches the hub", () => {
    const { mock } = setup({});
    fireEvent.change(screen.getByLabelText("llama.cpp-Version"), { target: { value: "11223" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(screen.getByRole("alert").textContent).toMatch(/b11223/);
    expect(mock.calls).toHaveLength(0);
  });

  it("closes after a save in the expert view, so no old values are written back", async () => {
    const { mock, onSaved } = setup({ config: CONFIG, config_hash: "a".repeat(64) });
    const drops = /ungespeicherten Änderungen gehen verloren/;
    fireEvent.click(screen.getByRole("button", { name: "Expertenansicht (JSON)" }));
    expect(screen.queryByText(drops)).toBeNull(); // nothing changed in the form
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    fireEvent.change(screen.getByLabelText("Backend"), { target: { value: "cpu" } });
    fireEvent.click(screen.getByRole("button", { name: "Expertenansicht (JSON)" }));
    expect(screen.getByText(drops)).toBeTruthy();
    const next = { ...CONFIG, runner: { ...CONFIG.runner, backend: "vulkan" } };
    fireEvent.change(screen.getByRole("textbox", { name: "Konfiguration (JSON)" }), {
      target: { value: JSON.stringify(next) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(mock.calls[0]?.body).toEqual(next);
    expect(screen.queryByLabelText("Backend")).toBeNull();
    expect(screen.getByRole("status").textContent).toMatch(/startet neu/);
  });

  it("switches to the JSON expert view and back", () => {
    setup({});
    fireEvent.click(screen.getByRole("button", { name: "Expertenansicht (JSON)" }));
    expect(screen.getByRole("textbox", { name: "Konfiguration (JSON)" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    expect(screen.getByLabelText("Backend")).toBeTruthy();
  });

  it("can be cancelled", () => {
    setup({});
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(screen.queryByLabelText("Backend")).toBeNull();
  });

  it("shows a dev node the workshop settings instead of the GPU values and keeps unknown keys", async () => {
    const config = {
      roles: ["dev"],
      runner: { type: "none" },
      capabilities: ["repo.read"],
      tools: { workshop: { dir: "/srv/work", runner: { type: "docker", images: { pytest: "img:1" } } } },
    };
    const mock = mockFetch({ "PUT /api/nodes/n1/config": { config, config_hash: "a".repeat(64) } });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const onSaved = vi.fn();
    render(<NodeConfigForm api={api} nodeId="n1" config={config} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen ändern" }));
    expect(screen.queryByLabelText("Backend")).toBeNull();
    fireEvent.change(screen.getByLabelText("Erlaubte Hosts"), {
      target: { value: "github.com\ngit.example.lan" },
    });
    fireEvent.change(screen.getByLabelText("Speicher je Lauf (MB)"), { target: { value: "4096" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(mock.calls[0]?.body).toEqual({
      ...config,
      tools: {
        workshop: {
          dir: "/srv/work",
          allowed_hosts: ["github.com", "git.example.lan"],
          runner: { type: "docker", images: { pytest: "img:1" }, memory_mb: 4096 },
        },
      },
    });
  });

  it("writes nothing into a dev config that was not changed", () => {
    const config = { roles: ["dev"], runner: { type: "none" } };
    expect(applyWorkshop(config, workshopFromConfig(config))).toEqual(config);
  });
});
