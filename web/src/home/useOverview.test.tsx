import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { hubEvents } from "../data/hubEvents";
import { useRunning } from "./useOverview";

describe("useRunning", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("shows an answer although the machines change faster than the hub answers", async () => {
    // the hub tells a change every 500 ms and takes 700 ms for an answer (a busy hub, a slow line)
    const overviewRunning = vi.fn(
      () => new Promise((done) => setTimeout(() => done({ running: [], machines: [] }), 700)),
    );
    const api = { overviewRunning } as unknown as ApiClient;
    const { result, unmount } = renderHook(() => useRunning(api, 0));
    for (let i = 0; i < 8; i++) {
      await act(() => vi.advanceTimersByTimeAsync(500));
      act(() => hubEvents.publish({ event: "work", data: "{}" }));
    }
    expect(result.current.data).not.toBeNull();
    // one question at a time, and the last change is always asked for
    expect(overviewRunning.mock.calls.length).toBeLessThanOrEqual(7);
    const before = overviewRunning.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(700));
    expect(overviewRunning.mock.calls.length).toBe(before + 1);
    unmount();
  });
});
