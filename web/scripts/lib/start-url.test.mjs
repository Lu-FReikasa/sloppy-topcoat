import { describe, expect, it } from "vitest";
import { overlayOf } from "../../src/desktop/state";
import { startUrl } from "./start-url.mjs";

const base = "http://127.0.0.1:4000";

describe("the workshop browser's start page", () => {
  it("opens a route after the #", () => {
    expect(startUrl(base, "/")).toBe(`${base}/#/`);
    expect(startUrl(base, "/projects")).toBe(`${base}/#/projects`);
  });

  it("puts the root page's query where the page reads it, so ?overlay=1 draws the overlay", () => {
    const url = new URL(startUrl(base, "/?overlay=1"));
    expect(overlayOf(url.search)).toBe(true);
    expect(url.hash).toBe("#/");
  });
});
