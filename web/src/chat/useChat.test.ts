import { renderHook } from "@testing-library/react";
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
});
