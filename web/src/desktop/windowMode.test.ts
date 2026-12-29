import { afterEach, describe, expect, it } from "vitest";

import { resolveTheme } from "./theme";
import { drawnWindowMode, formerWindowMode, setWindowMode, storedWindowMode } from "./windowMode";

afterEach(() => window.localStorage.clear());

describe("the window arrangement (D152)", () => {
  it("is what the person had before: the theme, else the overlay's tile switch", () => {
    expect(formerWindowMode("terminal-single", resolveTheme("terminal-single"))).toBe("single");
    expect(formerWindowMode("terminal-nest", resolveTheme("terminal-nest"))).toBe("nest");
    expect(formerWindowMode("my-own", { layout: { kind: "nest" } })).toBe("nest");
    expect(formerWindowMode("terminal", resolveTheme("terminal"))).toBe("free");
    window.localStorage.setItem("topcoat.overlay.tileNew", "1");
    expect(formerWindowMode("terminal", resolveTheme("terminal"))).toBe("tiles");
  });

  it("is kept per device, and a browser draws tiles for free windows", () => {
    expect(storedWindowMode()).toBeNull();
    setWindowMode("free");
    expect(storedWindowMode()).toBe("free");
    expect(drawnWindowMode("free", false)).toBe("tiles");
    expect(drawnWindowMode("free", true)).toBe("free");
    window.localStorage.setItem("topcoat.windows.mode", "nonsense");
    expect(storedWindowMode()).toBeNull();
  });
});
