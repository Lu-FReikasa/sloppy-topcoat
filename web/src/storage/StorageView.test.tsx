import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { NodeSummary } from "../types";
import { StorageView } from "./StorageView";

const nodes = [
  { id: "n1", name: "node-amd", connected: true, capabilities: ["storage.scan"] },
] as unknown as NodeSummary[];

const ok = (output: unknown) => jsonResponse({ ok: true, output });

describe("disk usage view", () => {
  it("waits for a running scan and goes into a folder and back by keyboard", async () => {
    let runs = 0;
    const scan = (path: string, name: string) => ({
      path,
      state: "done",
      size: 2048,
      files: 1,
      entries: [{ name, kind: name === "films" ? "dir" : "file", size: 2048 }],
      largest: [],
    });
    const mock = mockFetch({
      "POST /api/nodes/n1/capabilities/storage.scan": (init: RequestInit | undefined) => {
        const input = (JSON.parse(String(init?.body)) as { input: { path?: string } }).input;
        if (input.path === undefined) return ok({ roots: [{ path: "D:\\", available: true }] });
        if (runs++ === 0) return ok({ path: input.path, state: "running", files_seen: 7 });
        return ok(input.path === "D:\\" ? scan("D:\\", "films") : scan(input.path, "a.mkv"));
      },
    });
    render(<StorageView api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} nodes={nodes} />);
    fireEvent.click(await screen.findByRole("button", { name: "D:\\" }));
    const list = await screen.findByRole("listbox", {}, { timeout: 3000 });
    fireEvent.keyDown(list, { key: "l" });
    expect(await screen.findByRole("listbox", { name: "D:\\films" })).toBeTruthy();
    fireEvent.keyDown(screen.getByRole("listbox"), { key: "Backspace" });
    expect(await screen.findByRole("listbox", { name: "D:\\" })).toBeTruthy();
    expect(mock.calls.filter((c) => c.url.endsWith("storage.scan")).length).toBeGreaterThan(3);
  });
});
