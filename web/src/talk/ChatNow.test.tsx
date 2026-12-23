import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import type { RunningData, RunningItem } from "../home/types";
import { setNarrow } from "../test/layoutFixtures";
import { mockFetch } from "../test/mockFetch";
import { ChatNow } from "./ChatNow";

function item(ref_id: string, over: Partial<RunningItem> = {}): RunningItem {
  return {
    kind: "task",
    ref_id,
    title: `Work ${ref_id}`,
    application: "research",
    since: null,
    nodes: ["node-a"],
    reason: null,
    akte: null,
    open: { module: "page.project", props: {} },
    stop: null,
    step: null,
    origin: "chat",
    ended: null,
    percent: null,
    detail: null,
    ...over,
  };
}

const MACHINES: RunningData["machines"] = [
  { name: "node-a", state: "available", models: ["m1"], busy: true },
  { name: "node-b", state: "offline", models: [], busy: false },
];

function show(running: RunningItem[], machines = MACHINES) {
  const { fetch } = mockFetch({ "GET /api/overview/running?language=de": { running, machines } });
  return render(<ChatNow api={new ApiClient({ token: "t", fetchImpl: fetch })} conversationId="c1" />);
}

beforeEach(() => setNarrow(false));
afterEach(() => window.localStorage.clear());

describe("what runs now, in the chat", () => {
  it("shows the machines and how far the work is; not this chat's own answer, not housekeeping", async () => {
    show([
      item("1", { percent: 40 }),
      item("2", { kind: "answer", open: { module: "page.chat", props: { id: "c1" } } }),
      item("3", { origin: "hub" }),
      item("4", { kind: "answer", open: { module: "page.chat", props: { id: "c2" } } }),
    ]);
    expect(await screen.findByText("2 Sachen laufen")).toBeTruthy();
    expect(screen.getByText("40 %")).toBeTruthy();
    expect(screen.queryByText("Work 2")).toBeNull();
    expect(screen.queryByText("Work 3")).toBeNull();
    expect(screen.getByText("Work 4")).toBeTruthy();
    expect(document.querySelector(".chat-now-machine.is-busy")?.textContent).toContain("node-a");
    expect(document.querySelector(".chat-now-machine.is-off")?.textContent).toContain("node-b");
  });

  it("keeps to two lines until more is asked for", async () => {
    show([item("1"), item("2"), item("3")]);
    fireEvent.click(await screen.findByRole("button", { name: "noch 1" }));
    expect(screen.getByText("Work 3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "weniger" }));
    expect(screen.queryByText("Work 3")).toBeNull();
  });

  it("folds to its one line, and stays folded in the next chat", async () => {
    const first = show([item("1")]);
    fireEvent.click(await screen.findByRole("button", { name: "1 Sache läuft" }));
    expect(screen.queryByText("Work 1")).toBeNull();
    first.unmount();
    show([item("1")]);
    const line = await screen.findByRole("button", { name: "1 Sache läuft" });
    expect(line.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("Work 1")).toBeNull();
  });

  it("begins as one line on a phone, and opens there when asked", async () => {
    setNarrow(true);
    show([item("1")]);
    const line = await screen.findByRole("button", { name: "1 Sache läuft" });
    expect(screen.queryByText("Work 1")).toBeNull();
    fireEvent.click(line);
    expect(screen.getByText("Work 1")).toBeTruthy();
  });

  it("is not there when nothing is known", async () => {
    const { container } = show([], []);
    await waitFor(() => expect(container.querySelector(".chat-now")).toBeNull());
  });
});
