import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import "../i18n";
import { SystemUpdates } from "./SystemUpdates";

const node = {
  node_id: "n1",
  node: "node-amd",
  online: true,
  enabled: true,
  collected_at: "2027-01-01T10:00:00Z",
  error: null,
  distro: "Ubuntu 24.04",
  lists_updated_at: null,
  reboot_required: false,
  truncated: false,
  held: [],
  drivers: [],
  section_errors: {},
  packages: [{ name: "foo", version: "2", old: "1", research_task_id: null }],
};

describe("SystemUpdates", () => {
  it("starts a research only on the click", async () => {
    const researchUpdate = vi.fn().mockResolvedValue({ task_id: "t1" });
    const api = {
      systemUpdates: vi.fn().mockResolvedValue({ nodes: [node] }),
      researchUpdate,
    } as unknown as ApiClient;
    render(<SystemUpdates api={api} />);
    const button = await screen.findByRole("button", { name: /check|prüfen/i, hidden: true });
    expect(researchUpdate).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(researchUpdate).toHaveBeenCalledWith("n1", "foo", expect.any(String)));
  });
});
