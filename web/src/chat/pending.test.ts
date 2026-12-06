import { afterEach, describe, expect, it, vi } from "vitest";
import { setPendingPrompt, takePendingPrompt } from "./pending";

describe("the first message waiting for a new chat (#339)", () => {
  afterEach(() => {
    vi.useRealTimers();
    window.localStorage.removeItem("topcoat.pendingPrompt");
  });

  it("is shared by every window of the client, not only this one", () => {
    setPendingPrompt("c1", "Was steht in »Bericht«?");
    // the chat may open in another web view of the desktop client: only localStorage reaches it
    expect(window.sessionStorage.getItem("topcoat.pendingPrompt")).toBeNull();
    expect(takePendingPrompt("c1")).toBe("Was steht in »Bericht«?");
    expect(takePendingPrompt("c1")).toBeNull();
  });

  it("is dropped once it waited too long", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-05T10:00:00Z"));
    setPendingPrompt("c1", "Was steht in »Bericht«?");
    vi.setSystemTime(new Date("2026-12-05T10:03:00Z"));
    expect(takePendingPrompt("c1")).toBeNull();
    expect(window.localStorage.getItem("topcoat.pendingPrompt")).toBeNull();
  });
});
