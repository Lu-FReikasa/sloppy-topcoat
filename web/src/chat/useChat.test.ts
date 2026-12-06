import { renderHook, waitFor } from "@testing-library/react";
import { StrictMode, useLayoutEffect } from "react";
import { describe, expect, it } from "vitest";
import type { ApiClient } from "../api/client";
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
