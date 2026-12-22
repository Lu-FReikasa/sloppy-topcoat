import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { INTENT_EVENT, takeIntent } from "../layout/intent";
import { node } from "../test/projectFixtures";
import type { InboxItem } from "../types";
import { OverviewPage, WaitingPage } from "./OverviewPage";
import type { OverviewData, RunningData, RunningItem, WaitingItem } from "./types";

const EMPTY: OverviewData = { waiting: [], done: [], reports: [] };

function waits(over: Partial<WaitingItem>): WaitingItem {
  return {
    kind: "notice",
    ref_id: "w1",
    title: "Fehlgeschlagen: Zwei Tarife vergleichen",
    summary: "The page did not answer",
    application: "research",
    created_at: null,
    expires_at: null,
    akte: null,
    open: { module: "page.tasks", props: { id: "t1" } },
    ...over,
  };
}

function result(id: string, over: Partial<InboxItem> = {}): InboxItem {
  return {
    id,
    application: "research",
    kind: "task_done",
    title: `Result ${id}`,
    summary: "",
    ref: { module: "page.tasks", props: { id: `t-${id}` } },
    urgent: false,
    unresolved: false,
    read: false,
    created_at: null,
    read_at: null,
    resolved_at: null,
    ...over,
  };
}

function runs(over: Partial<RunningItem>): RunningItem {
  return {
    kind: "task",
    ref_id: "t1",
    title: "Zwei Tarife vergleichen",
    application: "research",
    since: null,
    nodes: ["node-amd"],
    reason: null,
    akte: null,
    open: { module: "page.tasks", props: { id: "t1" } },
    stop: { kind: "task", id: "t1" },
    ...over,
  };
}

const IDLE: RunningData = { running: [], machines: [] };

/** A hub that holds `data`; `drop` decides an entry the way a card's route does. */
function hub(data: OverviewData, live = IDLE) {
  let now = data;
  let work = live;
  const end = async (id: string) => {
    work = { ...work, running: work.running.filter((r) => r.stop?.id !== id) };
  };
  const drop = (id: string) => {
    now = {
      ...now,
      waiting: now.waiting.filter((w) => w.ref_id !== id),
      done: now.done.filter((d) => d.id !== id),
      reports: now.reports.filter((r) => !r.items.includes(id)),
    };
  };
  const api = {
    overview: vi.fn(async () => now),
    overviewRunning: vi.fn(async () => work),
    cancelAgentTask: vi.fn(end),
    stopResearch: vi.fn(end),
    resolveInboxItem: vi.fn(async (id: string) => drop(id)),
    openInboxItem: vi.fn(async (id: string) => drop(id)),
    answerProjectQuestion: vi.fn(async (id: string) => drop(id)),
    rolloutFix: vi.fn(async (id: string) => drop(id)),
    lookIntoLabFinding: vi.fn(async () => ({ task_id: "t9", started: true })),
  };
  return { api, drop, client: api as unknown as ApiClient };
}

const page = (h: ReturnType<typeof hub>) => render(<OverviewPage api={h.client} tick={0} />);

describe("the Overview", () => {
  it("says one line when nothing is open, and shows no empty block", async () => {
    page(hub(EMPTY));
    expect(await screen.findByText("Nichts offen.")).toBeTruthy();
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("shows only the blocks that hold something, decisions above results above reports", async () => {
    const finding = { node: "node-amd", text: "x", params: { problem: "/ 91 %" }, times: 2, item: "l1", at: null };
    page(
      hub({
        waiting: [waits({})],
        done: [result("a")],
        reports: [{ topic: "disk", nodes: ["node-amd"], items: ["l1"], findings: [finding] }],
      }),
    );
    await screen.findByText("Result a");
    expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "Wartet auf dich 1",
      "Fertig 1",
      "Meldungen der Rechner 1",
    ]);
    // a report is one line per topic until it is unfolded
    expect(screen.queryByText(/Platte fast voll/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Fast volle Platten/ }));
    expect(screen.getByText(/node-amd: Platte fast voll: \/ 91 % \(2-mal\)/)).toBeTruthy();
  });

  it("opens a waiting thing under its line and says what the click did, also when it was the last", async () => {
    const h = hub({ ...EMPTY, waiting: [waits({})] });
    page(h);
    const line = await screen.findByRole("button", { name: /Zwei Tarife vergleichen/ });
    expect(line.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("The page did not answer")).toBeNull();
    fireEvent.click(line);
    fireEvent.click(screen.getByRole("button", { name: "Gesehen" }));
    expect((await screen.findByRole("status")).textContent).toBe("Als gesehen markiert.");
    expect(h.api.resolveInboxItem).toHaveBeenCalledWith("w1");
    // the hub no longer lists it; the line stays until the person closes it
    await waitFor(() => expect(screen.queryByRole("heading", { name: /Wartet auf dich/ })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: /Zwei Tarife vergleichen/ }));
    expect(screen.queryByRole("button", { name: /Zwei Tarife vergleichen/ })).toBeNull();
  });

  it("answers an employee's question in place", async () => {
    const h = hub({
      ...EMPTY,
      waiting: [
        waits({
          kind: "question",
          ref_id: "n1",
          title: "Which two tools?",
          akte: { id: "p1", title: "Heat pump" },
          open: { module: "page.project", props: { project: "p1", node: "n1" } },
          node: node({ id: "n1", title: "Which two tools?", body: "Which two tools do you mean?" }),
        }),
      ],
    });
    page(h);
    fireEvent.click(await screen.findByRole("button", { name: /Which two tools/ }));
    const send = screen.getByRole("button", { name: "Antwort senden" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox", { name: "Deine Antwort" }), { target: { value: " The first two " } });
    fireEvent.click(send);
    await waitFor(() => expect(h.api.answerProjectQuestion).toHaveBeenCalledWith("n1", "The first two"));
    expect((await screen.findByRole("status")).textContent).toBe("Deine Antwort ist gespeichert.");
  });

  it("keeps the card and says why when a click fails", async () => {
    const h = hub({ ...EMPTY, waiting: [waits({})] });
    h.api.resolveInboxItem.mockRejectedValueOnce(new Error("offline"));
    page(h);
    fireEvent.click(await screen.findByRole("button", { name: /Zwei Tarife/ }));
    fireEvent.click(screen.getByRole("button", { name: "Gesehen" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Gesehen" }));
    await waitFor(() => expect(h.api.resolveInboxItem).toHaveBeenCalledTimes(2));
  });

  it("opens a result, which marks it read, and marks all of them with one click", async () => {
    const h = hub({ ...EMPTY, done: ["a", "b", "c"].map((id) => result(id)) });
    page(h);
    let asked = false;
    window.addEventListener(INTENT_EVENT, () => (asked = true), { once: true });
    fireEvent.click(await screen.findByRole("button", { name: /Result a/ }));
    expect(asked).toBe(true);
    expect(takeIntent()).toEqual({ module: "page.tasks", props: { id: "t-a" } });
    await waitFor(() => expect(screen.queryByText("Result a")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Alle als gelesen markieren" }));
    expect(await screen.findByText("Nichts offen.")).toBeTruthy();
    expect(h.api.openInboxItem.mock.calls.map((c) => c[0])).toEqual(["a", "b", "c"]);
  });
});

describe("Running now", () => {
  it("shows the work with its machine, stops it, and is gone when nothing runs", async () => {
    const research = runs({ kind: "program", ref_id: "r1", title: "Wärmepumpen", stop: { kind: "program", id: "r1" } });
    const h = hub(EMPTY, { ...IDLE, running: [runs({}), research] });
    page(h);
    const block = await screen.findByRole("region", { name: "Läuft gerade 2" });
    expect(within(block).getAllByText("node-amd")).toHaveLength(2);
    expect(screen.queryByText("Nichts offen.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Stoppen: Zwei Tarife vergleichen" }));
    await waitFor(() => expect(screen.queryByText("Zwei Tarife vergleichen")).toBeNull());
    expect(h.api.cancelAgentTask).toHaveBeenCalledWith("t1");
    fireEvent.click(screen.getByRole("button", { name: "Stoppen: Wärmepumpen" }));
    expect(await screen.findByText("Nichts offen.")).toBeTruthy();
    expect(h.api.stopResearch).toHaveBeenCalledWith("r1");
  });

  it("says for what the work waits, and offers no stop where there is none", async () => {
    const waiting = [
      runs({ ref_id: "a", nodes: [], reason: { code: "node", node: "node-amd", ahead: 0 } }),
      runs({ ref_id: "b", nodes: [], reason: { code: "node", node: "node-amd", ahead: 1 } }),
      runs({ ref_id: "c", nodes: [], reason: { code: "pool", nodes: ["node-amd"], ahead: 3 } }),
      runs({ ref_id: "d", kind: "digest", nodes: [], reason: { code: "machine" }, open: {}, stop: null }),
    ];
    page(hub(EMPTY, { ...IDLE, running: waiting }));
    expect(await screen.findByText("wartet auf node-amd")).toBeTruthy();
    expect(screen.getByText("wartet auf node-amd, 1 davor")).toBeTruthy();
    expect(screen.getByText("wartet auf einen freien Rechner, 3 davor")).toBeTruthy();
    expect(screen.getByText("wartet auf einen Rechner")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /^Stoppen/ })).toHaveLength(3);
  });

  it("keeps the line and says so when the work could not be stopped", async () => {
    const h = hub(EMPTY, { ...IDLE, running: [runs({})] });
    h.api.cancelAgentTask.mockRejectedValueOnce(new Error("offline"));
    page(h);
    fireEvent.click(await screen.findByRole("button", { name: /^Stoppen/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("nicht stoppen");
    expect(screen.getByText("Zwei Tarife vergleichen")).toBeTruthy();
  });

  it("has one line per machine, also when nothing is open", async () => {
    const machines: RunningData["machines"] = [
      { name: "node-amd", state: "available", models: ["qwen-30b"], busy: true },
      { name: "node-nvidia", state: "available", models: [], busy: false },
      { name: "node-old", state: "offline", models: [], busy: false },
    ];
    page(hub(EMPTY, { ...IDLE, machines }));
    const lines = within(await screen.findByRole("list", { name: "Rechner" })).getAllByRole("listitem");
    expect(lines.map((l) => l.textContent)).toEqual([
      "node-amd Arbeitet · qwen-30b",
      "node-nvidia Verfügbar · kein Modell geladen",
      "node-old Offline",
    ]);
    expect(screen.getByText("Nichts offen.")).toBeTruthy();
  });
});

describe("Akten, waiting for you", () => {
  it("shows the Overview's list with the fix's files, and rolls out the diff that was shown", async () => {
    const h = hub({
      ...EMPTY,
      done: [result("a")],
      waiting: [
        waits({
          kind: "fix",
          ref_id: "f1",
          title: "Den Fix für 2.65 F841 lint ausrollen",
          fix: {
            id: "f1",
            issue_id: "n1",
            summary: "Names unused locals",
            state: "passed",
            edits: [],
            files: [],
            branch: null,
            base_commit: "17215fe7",
            commit: null,
            diff: "diff --git a/hub/x.py b/hub/x.py\n--- a/hub/x.py\n+++ b/hub/x.py\n@@\n-a\n+b\n+c\n",
            diff_sha256: "d".repeat(64),
            tests: { state: "passed", output: "== 12 passed in 3s ==" },
            rollout: null,
            error: null,
            created_at: null,
            updated_at: null,
            current: true,
            issue: { id: "n1", project_id: "p1", number: "2.65", title: "F841 lint" },
          },
        }),
      ],
    });
    render(<WaitingPage api={h.client} tick={0} />);
    fireEvent.click(await screen.findByRole("button", { name: /F841 lint ausrollen/ }));
    const files = screen.getByRole("list", { name: "Dateien, die er ändert" });
    expect(within(files).getByRole("listitem").textContent).toBe("hub/x.py +2 −1");
    expect(screen.getByText(/12 passed in 3s/)).toBeTruthy();
    expect(screen.queryByText("Result a")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Auf den Hub einspielen" }));
    await waitFor(() => expect(h.api.rolloutFix).toHaveBeenCalledWith("f1", "d".repeat(64)));
    expect((await screen.findByRole("status")).textContent).toContain("2.65 ist eingereiht");
    expect(await screen.findByText("Nichts wartet auf dich.")).toBeTruthy();
  });
});
