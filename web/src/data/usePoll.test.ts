import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { usePoll } from "./usePoll";

const EVERY_MS = 1000;
const ROUNDS = 3;
const LONG_MS = 10 * EVERY_MS;

let state: DocumentVisibilityState = "visible";

function show(next: DocumentVisibilityState) {
  state = next;
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

describe("usePoll", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    state = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => state);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("repeats while the document is visible, not at once", () => {
    const poll = vi.fn();
    renderHook(() => usePoll(poll, EVERY_MS));
    expect(poll).not.toHaveBeenCalled(); // the first look is the view's own
    vi.advanceTimersByTime(ROUNDS * EVERY_MS);
    expect(poll).toHaveBeenCalledTimes(ROUNDS);
  });

  it("pauses while hidden and looks once when shown again", () => {
    const poll = vi.fn();
    renderHook(() => usePoll(poll, EVERY_MS));
    show("hidden");
    vi.advanceTimersByTime(LONG_MS);
    expect(poll).not.toHaveBeenCalled();
    show("visible");
    expect(poll).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(EVERY_MS);
    expect(poll).toHaveBeenCalledTimes(1 + 1); // the look on showing, then one round
  });

  it("does not start in a hidden document, and not while inactive", () => {
    state = "hidden";
    const poll = vi.fn();
    const { rerender } = renderHook(({ on }) => usePoll(poll, EVERY_MS, on), {
      initialProps: { on: true },
    });
    vi.advanceTimersByTime(LONG_MS);
    expect(poll).not.toHaveBeenCalled();
    rerender({ on: false });
    show("visible");
    vi.advanceTimersByTime(LONG_MS);
    expect(poll).not.toHaveBeenCalled();
  });

  it("calls the newest function and stops on unmount", () => {
    const first = vi.fn();
    const second = vi.fn();
    const { rerender, unmount } = renderHook(({ fn }) => usePoll(fn, EVERY_MS), {
      initialProps: { fn: first },
    });
    rerender({ fn: second });
    vi.advanceTimersByTime(EVERY_MS);
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    unmount();
    vi.advanceTimersByTime(LONG_MS);
    show("hidden");
    show("visible");
    expect(second).toHaveBeenCalledTimes(1);
  });
});
