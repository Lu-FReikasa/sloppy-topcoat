import { act, renderHook, waitFor } from "@testing-library/react";
import { StrictMode, useLayoutEffect } from "react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch, type Handler } from "../test/mockFetch";
import { controlledSse } from "../test/sse";
import type { Conversation } from "../types";
import { useChat } from "./useChat";

describe("useChat", () => {
  it("drops a list that arrives after unmount instead of dispatching into a gone page", async () => {
    let answer: (list: Conversation[]) => void = () => undefined;
    const api = {
      listConversations: () => new Promise<Conversation[]>((resolve) => (answer = resolve)),
    } as unknown as ApiClient;
    const { unmount } = renderHook(() => useChat(api));
    unmount();
    // React reads window.event to rank a dispatch; after a test's teardown that window is gone
    // and the late dispatch throws "window is not defined" (#524)
    let reads = 0;
    const before = Object.getOwnPropertyDescriptor(window, "event");
    Object.defineProperty(window, "event", {
      configurable: true,
      get: () => {
        reads += 1;
        return undefined;
      },
    });
    try {
      answer([]);
      await new Promise((r) => setTimeout(r, 0));
    } finally {
      if (before) Object.defineProperty(window, "event", before);
      else delete (window as { event?: unknown }).event;
    }
    expect(reads).toBe(0);
  });

  it("keeps an update made while mounting, before the hook's own effects ran", () => {
    const api = {
      listConversations: () => new Promise<Conversation[]>(() => undefined),
    } as unknown as ApiClient;
    const conversation = { id: "c1", title: "Early" } as Conversation;
    // the host's layout effect runs before the hook's passive effects: an update from there is real
    const { result } = renderHook(() => {
      const chat = useChat(api);
      useLayoutEffect(() => chat.adopt(conversation), []); // eslint-disable-line react-hooks/exhaustive-deps
      return chat;
    });
    expect(result.current.state.details.c1?.title).toBe("Early");
  });

  it("still loads the list under StrictMode's unmount and remount of effects", async () => {
    const list = [{ id: "c1", title: "Kept" } as Conversation];
    const api = { listConversations: () => Promise.resolve(list) } as unknown as ApiClient;
    const { result } = renderHook(() => useChat(api), { wrapper: StrictMode });
    await waitFor(() => expect(result.current.state.listLoaded).toBe(true));
    expect(result.current.state.conversations.map((c) => c.id)).toEqual(["c1"]);
  });
});

describe("stop before the first event", () => {
  const STORED = {
    id: "c1",
    title: "x",
    messages: [{ id: 5, role: "user", content: "hello", status: "complete" }],
  };
  const NOT_RUNNING = { detail: { code: "not_running", message: "no answer is being generated" } };

  function start(stopRoute: Handler, answer: Handler, detail: unknown = STORED) {
    const mock = mockFetch({
      "GET /api/conversations": [],
      "GET /api/conversations/c1": detail,
      "GET /api/conversations/c1/memory": [],
      "POST /api/conversations/c1/messages": answer,
      "POST /api/conversations/c1/stop": stopRoute,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const { result } = renderHook(() => useChat(api));
    act(() => result.current.send("c1", "hello"));
    expect(result.current.state.streams.c1?.running).toBe(true);
    const stops = () => mock.calls.filter((c) => c.url === "/api/conversations/c1/stop").length;
    return { result, stops };
  }

  it("names the conversation, keeps reading and shows what the hub kept", async () => {
    const live = controlledSse();
    let signal: AbortSignal | null | undefined;
    const { result, stops } = start(
      () => {
        live.push("stopped", { message: null, interrupted: false }, 0);
        live.close();
        return jsonResponse({ stopped: true });
      },
      (init) => {
        signal = init?.signal;
        return live.response;
      },
    );
    act(() => {
      result.current.stop("c1");
      result.current.stop("c1"); // an impatient second click
    });
    await waitFor(() => expect(result.current.state.streams.c1).toBeUndefined());
    await waitFor(() =>
      expect(result.current.state.details.c1?.messages.map((m) => m.id)).toEqual([5]),
    );
    expect(stops()).toBe(1);
    expect(signal?.aborted).toBe(false); // closing the connection stops nothing in the hub
  });

  it("asks again while the hub has not registered the answer yet", async () => {
    const live = controlledSse();
    let asked = 0;
    const { result, stops } = start(
      () => {
        asked += 1;
        if (asked < 3) return jsonResponse(NOT_RUNNING, 409);
        live.push("stopped", { message: null, interrupted: false }, 0);
        live.close();
        return jsonResponse({ stopped: true });
      },
      () => live.response,
    );
    act(() => result.current.stop("c1"));
    await waitFor(() => expect(result.current.state.streams.c1).toBeUndefined(), {
      timeout: 4000,
    });
    expect(stops()).toBe(3);
  });

  it("gives the input back when the hub cannot be told", async () => {
    let signal: AbortSignal | null | undefined;
    const { result } = start(
      () => Promise.reject(new TypeError("network error")),
      (init) => {
        signal = init?.signal;
        return new Promise<Response>((_, reject) =>
          signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))),
        );
      },
    );
    act(() => result.current.stop("c1"));
    await waitFor(() => expect(result.current.state.streams.c1).toBeUndefined());
    expect(signal?.aborted).toBe(true);
    await waitFor(() =>
      expect(result.current.state.details.c1?.messages.map((m) => m.id)).toEqual([5]),
    );
  });
});

describe("a regenerate that ends without a word (#1051)", () => {
  const OLD = {
    id: "c1",
    title: "x",
    messages: [
      { id: 5, role: "user", content: "hello", status: "complete" },
      { id: 6, role: "assistant", content: "the old answer", status: "complete" },
    ],
  };

  it.each([
    ["stopped", { message: null, interrupted: false }],
    ["error", { code: "empty_answer", message: "the model finished without any text" }],
  ])("shows the old answer again after `%s`", async (event, data) => {
    const live = controlledSse();
    const mock = mockFetch({
      "GET /api/conversations": [],
      "GET /api/conversations/c1": OLD,
      "GET /api/conversations/c1/memory": [],
      "POST /api/conversations/c1/regenerate": () => live.response,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const { result } = renderHook(() => useChat(api));
    const shown = () => result.current.state.details.c1?.messages.map((m) => m.id);
    act(() => result.current.open("c1"));
    await waitFor(() => expect(shown()).toEqual([5, 6]));
    act(() => result.current.regenerate("c1"));
    expect(shown()).toEqual([5]);
    // the model thinks: the page knows the new message, but no word of it is there yet
    live.push("meta", { message_id: 7, user_message: null, context: { trimmed: 0 } }, 0);
    await waitFor(() => expect(result.current.state.streams.c1?.meta?.message_id).toBe(7));
    live.push(event, data, 1);
    live.close();
    await waitFor(() => expect(shown()).toEqual([5, 6]));
    expect(result.current.state.streams.c1?.running ?? false).toBe(false);
  });
});
