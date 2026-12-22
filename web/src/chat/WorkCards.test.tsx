import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { createHubEvents } from "../data/hubEvents";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { ChatMessage, WorkCard } from "../types";
import {
  CARD_EVENT_GAP_MS,
  CARD_REFRESH_MS,
  placeCards,
  useWorkCards,
  WorkCardView,
} from "./WorkCards";

const card = (over: Partial<WorkCard> = {}): WorkCard => ({
  id: "o1",
  employee: "admin",
  employee_title: "Verwaltung",
  topic: "Plattenplatz ansehen",
  status: "queued",
  report_when_done: false,
  created_at: "2026-01-01T10:00:05Z",
  chat_message_id: 2,
  summary: null,
  withheld: [],
  direct_conversation_id: null,
  ...over,
});

const at = (id: number, created_at: string) =>
  ({ id, created_at }) as unknown as ChatMessage;

describe("placeCards", () => {
  const messages = [
    at(1, "2026-01-01T10:00:00Z"),
    at(2, "2026-01-01T10:00:04Z"),
    at(3, "2026-01-01T10:01:00Z"),
    at(4, "2026-01-01T10:02:00Z"),
  ];

  it("puts a card under the message that handed it on", () => {
    const placed = placeCards(messages, [
      card(),
      card({ id: "o2", chat_message_id: 4 }),
    ]);
    expect(placed.get(2)?.map((c) => c.id)).toEqual(["o1"]);
    expect(placed.get(4)?.map((c) => c.id)).toEqual(["o2"]);
  });

  it("without that message, under the last one written before the card", () => {
    const placed = placeCards(messages, [
      card({ chat_message_id: null, created_at: "2026-01-01T10:01:30Z" }),
      card({
        id: "o2",
        chat_message_id: 99,
        created_at: "2025-12-31T00:00:00Z",
      }),
      card({ id: "o3", chat_message_id: null, created_at: null }),
    ]);
    expect(placed.get(3)?.map((c) => c.id)).toEqual(["o1"]);
    expect(placed.get(1)?.map((c) => c.id)).toEqual(["o2"]); // older than all: the first
    expect(placed.get(4)?.map((c) => c.id)).toEqual(["o3"]); // no time: the end
  });

  it("places nothing in an empty conversation", () => {
    expect(placeCards([], [card()]).size).toBe(0);
  });
});

describe("WorkCardView", () => {
  it("shows the employee, the task and its state in words", () => {
    render(<WorkCardView card={card({ report_when_done: true })} />);
    expect(screen.getByText("Verwaltung")).toBeTruthy();
    expect(screen.getByText("Plattenplatz ansehen")).toBeTruthy();
    expect(screen.getByTestId("work-card-state").textContent).toBe(
      "Wartet in der Warteschlange",
    );
    expect(screen.getByText(/Bescheid, wenn es fertig ist/)).toBeTruthy();
    expect(screen.queryByTestId("work-card-result")).toBeNull();
  });

  it("says what an order at work is doing, and on which machine", () => {
    const { rerender } = render(
      <WorkCardView
        card={card({ step: { code: "waking", node: "node-nvidia" } })}
      />,
    );
    const state = () => screen.getByTestId("work-card-state").textContent;
    expect(state()).toBe("Weckt node-nvidia");
    rerender(
      <WorkCardView
        card={card({ status: "running", step: { code: "writing", node: null } })}
      />,
    );
    expect(state()).toBe("Schreibt die Änderung");
    // waits for a free place, not for a machine: the state says it
    rerender(
      <WorkCardView card={card({ step: { code: "queued", node: null } })} />,
    );
    expect(state()).toBe("Wartet in der Warteschlange");
  });

  it("shows a finished task's summary and no promise to report", () => {
    render(
      <WorkCardView
        card={card({
          status: "done",
          report_when_done: true,
          summary: "Die Platte ist zu **80 %** voll.",
        })}
      />,
    );
    expect(screen.getByTestId("work-card-state").textContent).toBe("Fertig");
    expect(screen.getByText("80 %").tagName).toBe("STRONG");
    expect(screen.queryByText(/Bescheid, wenn es fertig ist/)).toBeNull();
  });

  it("has no button to talk to the employee directly", () => {
    render(<WorkCardView card={card()} api={{} as unknown as ApiClient} />);
    expect(screen.queryByRole("button", { name: /Direkt mit/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Talk to/ })).toBeNull();
  });

  it("offers to try a failed task again and shows the card the hub answers", async () => {
    const mock = mockFetch({
      "POST /api/orders/o1/retry?language=de": jsonResponse(
        card({ status: "queued" }),
      ),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<WorkCardView card={card({ status: "failed" })} api={api} />);
    fireEvent.click(
      screen.getByRole("button", { name: "Noch einmal versuchen" }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("work-card-state").textContent).toBe(
        "Wartet in der Warteschlange",
      ),
    );
    expect(
      screen.queryByRole("button", { name: "Noch einmal versuchen" }),
    ).toBeNull();
  });

  it("asks for the cards again after a retry, and a newer card from the hub wins", async () => {
    const mock = mockFetch({
      "POST /api/orders/o1/retry?language=de": jsonResponse(
        card({ status: "queued" }),
      ),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const onRetried = vi.fn();
    const { rerender } = render(
      <WorkCardView
        card={card({ status: "failed" })}
        api={api}
        onRetried={onRetried}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Noch einmal versuchen" }),
    );
    await waitFor(() => expect(onRetried).toHaveBeenCalledTimes(1));
    // the next look: the new run failed as well, so the card says so and offers it again
    rerender(
      <WorkCardView
        card={card({ status: "failed" })}
        api={api}
        onRetried={onRetried}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Noch einmal versuchen" }),
    ).toBeTruthy();
  });

  it("offers no retry for a task that did not fail", () => {
    render(<WorkCardView card={card({ status: "done" })} />);
    expect(
      screen.queryByRole("button", { name: "Noch einmal versuchen" }),
    ).toBeNull();
  });
});

describe("useWorkCards", () => {
  it("asks again every ten seconds while a task is open, and stops once all are closed", async () => {
    vi.useFakeTimers();
    try {
      let status: WorkCard["status"] = "running";
      const mock = mockFetch({
        "GET /api/conversations/c1/orders?language=de": () =>
          jsonResponse([card({ status })]),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      const { result } = renderHook(() => useWorkCards(api, "c1", true, 0));
      const looks = () =>
        mock.calls.filter((c) => c.url.includes("/orders")).length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(looks()).toBe(1);
      expect(result.current[0]?.status).toBe("running");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CARD_REFRESH_MS * 5);
      });
      expect(looks()).toBe(6); // a long task is asked about as often as a short one
      status = "done";
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CARD_REFRESH_MS);
      });
      expect(result.current[0]?.status).toBe("done");
      const closed = looks();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CARD_REFRESH_MS * 20);
      });
      expect(looks()).toBe(closed); // nothing open: no more looks
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the end at once when the hub says the order changed", async () => {
    vi.useFakeTimers();
    try {
      let status: WorkCard["status"] = "running";
      const mock = mockFetch({
        "GET /api/conversations/c1/orders?language=de": () =>
          jsonResponse([card({ status })]),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      const bus = createHubEvents();
      const { result } = renderHook(() =>
        useWorkCards(api, "c1", true, 0, 0, bus),
      );
      const looks = () =>
        mock.calls.filter((c) => c.url.includes("/orders")).length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      const tell = (conversation_id: string) =>
        act(async () => {
          bus.publish({
            event: "order_changed",
            data: JSON.stringify({ id: "o1", conversation_id }),
          });
          await vi.advanceTimersByTimeAsync(0);
        });
      await tell("another");
      expect(looks()).toBe(1);
      status = "done";
      await tell("c1");
      expect(result.current[0]?.status).toBe("done");
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks again when the order changed while an answer was on its way", async () => {
    vi.useFakeTimers();
    try {
      const answers: ((cards: WorkCard[]) => void)[] = [];
      const api = {
        conversationOrders: () =>
          new Promise<WorkCard[]>((resolve) => answers.push(resolve)),
      } as unknown as ApiClient;
      const bus = createHubEvents();
      const { result } = renderHook(() =>
        useWorkCards(api, "c1", true, 0, 0, bus),
      );
      await act(async () => {
        bus.publish({
          event: "order_changed",
          data: JSON.stringify({ conversation_id: "c1" }),
        });
        answers[0]!([card({ status: "running" })]); // read before the change
        await vi.advanceTimersByTimeAsync(CARD_EVENT_GAP_MS);
      });
      expect(answers).toHaveLength(2);
      await act(async () => {
        answers[1]!([card({ status: "done" })]);
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(result.current[0]?.status).toBe("done");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the card of a proposal that is stored after the order was answered", async () => {
    vi.useFakeTimers();
    try {
      // an employee may answer with its message first and propose in its finish, a turn later
      let release_for: string | null = null;
      const mock = mockFetch({
        "GET /api/conversations/c1/orders?language=de": () =>
          jsonResponse([card({ status: "done", release_for })]),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      const bus = createHubEvents();
      const { result } = renderHook(() =>
        useWorkCards(api, "c1", true, 0, 0, bus),
      );
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(result.current[0]?.release_for).toBeNull();
      release_for = "t1";
      await act(async () => {
        bus.publish({
          event: "agent_proposal",
          data: JSON.stringify({ id: "p1", task_id: "t1", status: "pending" }),
        });
        await vi.advanceTimersByTimeAsync(CARD_EVENT_GAP_MS);
      });
      expect(result.current[0]?.release_for).toBe("t1");
    } finally {
      vi.useRealTimers();
    }
  });

  it("follows the steps of a run, but at most once a second, and only while one is open", async () => {
    vi.useFakeTimers();
    try {
      let status: WorkCard["status"] = "running";
      const mock = mockFetch({
        "GET /api/conversations/c1/orders?language=de": () =>
          jsonResponse([card({ status })]),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      const bus = createHubEvents();
      renderHook(() => useWorkCards(api, "c1", true, 0, 0, bus));
      const looks = () =>
        mock.calls.filter((c) => c.url.includes("/orders")).length;
      const steps = () =>
        act(async () => {
          for (let i = 0; i < 20; i++)
            bus.publish({ event: "agent_step", data: "{}" });
          await vi.advanceTimersByTimeAsync(CARD_EVENT_GAP_MS);
        });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      status = "done";
      await steps();
      expect(looks()).toBe(2);
      await steps();
      expect(looks()).toBe(2); // the task is over
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps asking about an open task when one look fails", async () => {
    vi.useFakeTimers();
    try {
      let down = false;
      const mock = mockFetch({
        "GET /api/conversations/c1/orders?language=de": () =>
          down
            ? jsonResponse({ detail: "down" }, 500)
            : jsonResponse([card({ status: "running" })]),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      renderHook(() => useWorkCards(api, "c1", true, 0));
      const looks = () =>
        mock.calls.filter((c) => c.url.includes("/orders")).length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      down = true;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CARD_REFRESH_MS);
      });
      expect(looks()).toBe(2); // this one failed
      down = false;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CARD_REFRESH_MS);
      });
      expect(looks()).toBe(3); // asked again all the same
    } finally {
      vi.useRealTimers();
    }
  });

  it("looks again when a card was tried again, even with no task open", async () => {
    vi.useFakeTimers();
    try {
      const mock = mockFetch({
        "GET /api/conversations/c1/orders?language=de": () =>
          jsonResponse([card({ status: "failed" })]),
      });
      const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
      const { rerender } = renderHook(
        ({ kick }) => useWorkCards(api, "c1", true, 0, kick),
        {
          initialProps: { kick: 0 },
        },
      );
      const looks = () =>
        mock.calls.filter((c) => c.url.includes("/orders")).length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(CARD_REFRESH_MS * 12);
      });
      expect(looks()).toBe(1); // nothing open: no more looks
      rerender({ kick: 1 });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(looks()).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks nothing when it is off", () => {
    const mock = mockFetch({});
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const { result } = renderHook(() => useWorkCards(api, "c1", false, 0));
    expect(result.current).toEqual([]);
    expect(mock.calls).toHaveLength(0);
  });
});

describe("WorkCardView with a folder release (D137)", () => {
  const TASK = "6b7d5f12-0000-4000-8000-0000000000aa";
  const proposal = (over: Record<string, unknown>) => ({
    id: "p1",
    task_id: TASK,
    origin: "agent",
    node: "node-amd",
    capability: "files.release",
    kind: "folder_release",
    input: { path: "D:\\Games\\Foo\\logs" },
    reason: "the crash log names the module",
    effect: "Topcoat may read the folder D:\\Games\\Foo\\logs on node-amd",
    who_notices: "nobody",
    way_back: "it ends by itself",
    evidence: [],
    preview: "",
    hash: "a".repeat(64),
    status: "pending",
    expires_at: "2026-11-05T16:00:00Z",
    decided_at: null,
    result: null,
    created_at: "2026-11-04T15:30:00Z",
    ...over,
  });

  it("shows the change of a sheet on the work card, where the person asked", async () => {
    const mock = mockFetch({
      [`GET /api/agent/tasks/${TASK}/proposals`]: [
        proposal({
          kind: "sheet_edit",
          capability: "sheets.edit",
          input: { id: "s1", edits: [] },
          expires_at: null,
        }),
      ],
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <WorkCardView
        api={api}
        card={card({ status: "done", release_for: TASK })}
      />,
    );
    expect(await screen.findAllByTestId("proposal")).toHaveLength(1);
  });

  it("shows a place to open as a suggestion, never as a change that was made", async () => {
    const mock = mockFetch({
      [`GET /api/agent/tasks/${TASK}/proposals`]: [
        proposal({
          kind: "open_place",
          capability: "files.show",
          input: {
            place: "file",
            path: "/srv/web/config.yml",
            from: 5,
            to: 5,
            old: "  size: 10",
            new: "  size: 20",
          },
          preview: "-  size: 10\n+  size: 20",
          expires_at: null,
        }),
      ],
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <WorkCardView
        api={api}
        card={card({ status: "done", release_for: TASK })}
      />,
    );
    expect(await screen.findAllByTestId("proposal")).toHaveLength(1);
    const said = screen.getByTestId("task-proposals").textContent ?? "";
    expect(said).toContain("Nur ein Vorschlag: Es wurde nichts geändert.");
    expect(said).toContain("Die vorgeschlagene Änderung: Du machst sie selbst");
    expect(said).not.toContain("Ausführen");
  });

  it("shows the employee's release card on the work card, and only that card", async () => {
    const mock = mockFetch({
      [`GET /api/agent/tasks/${TASK}/proposals`]: [
        proposal({}),
        proposal({
          id: "p2",
          capability: "docker.restart",
          kind: "node_action",
          input: { container: "web" },
        }),
      ],
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <WorkCardView
        api={api}
        card={card({ status: "done", release_for: TASK })}
      />,
    );
    const cards = await screen.findAllByTestId("proposal");
    expect(cards).toHaveLength(1);
    expect(cards[0]!.textContent).toContain("D:\\Games\\Foo\\logs");
    // a release writes nothing: not the intro of file changes ("„Ausführen“ klickst")
    expect(screen.getByTestId("task-proposals").textContent).toContain(
      "Es wird nichts gelesen",
    );
    expect(mock.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  it("says it waits for the person while the change on it is open, and done after the click", () => {
    const open = card({ status: "done", awaits_click: true });
    const { rerender } = render(<WorkCardView card={open} />);
    expect(screen.getByTestId("work-card-state").textContent).toBe(
      "Wartet auf dich",
    );
    rerender(<WorkCardView card={{ ...open, awaits_click: false }} />);
    expect(screen.getByTestId("work-card-state").textContent).toBe("Fertig");
  });

  it("asks for no proposals when the task proposed no release", async () => {
    const mock = mockFetch({});
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<WorkCardView api={api} card={card({ status: "done" })} />);
    await waitFor(() => expect(screen.getByTestId("work-card")).toBeTruthy());
    expect(mock.calls.some((c) => c.url.includes("/proposals"))).toBe(false);
  });
});
