import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { hubEvents } from "../data/hubEvents";
import { INTENT_EVENT, takeIntent } from "../layout/intent";
import { RunningPage } from "./RunningPage";
import type { RunningItem } from "./types";
import { WorkCounter } from "./WorkCounter";

function runs(over: Partial<RunningItem>): RunningItem {
  return {
    kind: "task",
    ref_id: over.title ?? "t1",
    title: "Zwei Tarife vergleichen",
    application: "research",
    since: null,
    nodes: ["node-amd"],
    reason: null,
    akte: null,
    open: {},
    stop: null,
    step: { code: "working", node: "node-amd" },
    origin: "person",
    ended: null,
    percent: null,
    detail: null,
    ...over,
  };
}

function hub(first: RunningItem[], waiting = 0) {
  const now = { items: first };
  const api = {
    overviewRunning: vi.fn(async () => ({ running: now.items, machines: [] })),
    overviewCount: vi.fn(async () => ({ waiting, notices: 0 })),
    stopAnswer: vi.fn(async () => {
      now.items = [];
    }),
  };
  return { now, api, client: api as unknown as ApiClient };
}

describe("Running now", () => {
  it("says that nothing runs, and shows no list", async () => {
    render(<RunningPage api={hub([]).client} tick={0} />);
    expect(await screen.findByText("Gerade läuft nichts.")).toBeTruthy();
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("groups the work by what it does, and names step, wait and end", async () => {
    const queued = { code: "node" as const, node: "node-nvidia", ahead: 1, before: "Sheet suchen" };
    const h = hub(
      [
        runs({ title: "Hinweis entfernen", step: { code: "waking", node: "node-nvidia" } }),
        runs({ title: "Fix testen", nodes: [], reason: queued, step: { code: "queued" } }),
        runs({ title: "Das Handbuch pflegen", kind: "chore", origin: "hub", application: "", detail: "model-a" }),
        runs({ title: "Alter Auftrag", ended: "failed", step: null }),
      ],
      2,
    );
    render(<RunningPage api={h.client} tick={0} />);
    await screen.findByText("Hinweis entfernen");
    expect(screen.getAllByRole("heading").map((x) => x.textContent)).toEqual([
      "Wird bearbeitet 1",
      "In der Warteschlange 1",
      "Im Hintergrund 1",
      "Gerade beendet 1",
    ]);
    for (const said of ["weckt den Rechner", "wartet auf node-nvidia, davor: Sheet suchen", "model-a", "gescheitert"])
      expect(screen.getByText(said)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "2 Sachen warten auf dich" }));
    expect(takeIntent()?.module).toBe("page.home");
  });

  it("stops an answer in the chat by its message", async () => {
    const h = hub([runs({ title: "Antwort", kind: "answer", stop: { kind: "answer", id: "7" } })]);
    render(<RunningPage api={h.client} tick={0} />);
    fireEvent.click(await screen.findByRole("button", { name: "Stoppen: Antwort" }));
    expect(await screen.findByText("Gerade läuft nichts.")).toBeTruthy();
    expect(h.api.stopAnswer).toHaveBeenCalledWith(7);
  });
});

describe("the counter in the taskbar", () => {
  it("is there while something works or waits, follows the hub's event and opens the view", async () => {
    const h = hub([]);
    const { container } = render(<WorkCounter api={h.client} tick={0} />);
    await waitFor(() => expect(h.api.overviewRunning).toHaveBeenCalled());
    expect(container.innerHTML).toBe("");
    h.now.items = [
      runs({ title: "a" }),
      runs({ title: "b" }),
      runs({ title: "c", reason: { code: "machine" } }),
      runs({ title: "d", ended: "done" }),
    ];
    act(() => hubEvents.publish({ event: "work", data: "{}" }));
    const button = await screen.findByRole("button", {
      name: "Gerade läuft: 2 in Arbeit, 1 in der Warteschlange",
    });
    expect(button.textContent).toBe("● 2◌ 1");
    const asked = vi.fn();
    window.addEventListener(INTENT_EVENT, asked);
    fireEvent.click(button);
    window.removeEventListener(INTENT_EVENT, asked);
    expect(asked).toHaveBeenCalled();
    expect(takeIntent()?.module).toBe("page.running");
  });
});
