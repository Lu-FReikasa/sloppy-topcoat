import { afterEach, describe, expect, it, vi } from "vitest";
import { glideTo } from "./motion";

afterEach(() => vi.unstubAllGlobals());

describe("glideTo", () => {
  it.each([
    [false, "smooth"],
    [true, "auto"],
  ])("less motion asked for: %s, so it scrolls %s", (matches, behavior) => {
    vi.stubGlobal("matchMedia", () => ({ matches }));
    const scrollIntoView = vi.fn();
    glideTo({ scrollIntoView } as unknown as Element, "nearest");
    expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest", behavior });
  });

  it("is nothing without an element", () => {
    expect(() => glideTo(null)).not.toThrow();
  });
});
