import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import "../i18n";
import { BUILTIN_THEMES, type ThemeManifest } from "./theme";
import { ThemeGallery, sketchColours, sketchRects } from "./ThemeGallery";

const A = "0123456789abcdef0123456789abcdef";
const WALL: ThemeManifest = {
  key: "wall",
  name: "Wall",
  base: "terminal",
  layout: { kind: "columns" },
  bar: { position: "left", items: ["programs"] },
  chrome: { buttons: ["close"], titlebar: "hidden" },
  motion: { style: "none", ms: 0 },
  css: "--bg: #101010;\n--accent: hotpink;\n.dt-task { color: red; }",
  previews: { wide: `/api/ui/assets/${A}` },
};

describe("the gallery of themes (#42)", () => {
  it("draws a sketch for a theme without previews and loads the previews of one that has them", async () => {
    const themeAsset = vi.fn(async () => "blob:wide");
    const api = { themeAsset };
    render(<ThemeGallery api={api} themes={[BUILTIN_THEMES[0]!, WALL]} current="wall" onPick={() => undefined} />);
    const cards = screen.getAllByRole("listitem");
    expect(within(cards[0]!).getByTestId("theme-sketch")).toBeTruthy();
    const img = await within(cards[1]!).findByRole("img");
    expect(img.getAttribute("src")).toBe("blob:wide");
    expect(themeAsset).toHaveBeenCalledWith(A);
  });

  it("picks a theme by its card and marks the one in use", () => {
    const onPick = vi.fn();
    const api = { themeAsset: vi.fn(async () => "blob:x") };
    render(<ThemeGallery api={api} themes={BUILTIN_THEMES} current="leitstand" onPick={onPick} />);
    // one card per family: the two terminals share one, their variants below it
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    const pressed = screen.getAllByRole("button").filter((b) => b.getAttribute("aria-pressed") === "true");
    expect(pressed.map((b) => b.textContent)).toEqual([expect.stringContaining("Leitstand")]);
    const family = screen.getByRole("group", { name: /Terminal/ });
    fireEvent.click(within(family).getByRole("button", { name: /feine|Fine/i }));
    expect(onPick).toHaveBeenCalledWith("terminal-nest");
    fireEvent.click(screen.getByRole("button", { name: /Schreibtisch/ }));
    expect(onPick).toHaveBeenCalledWith("schreibtisch");
  });

  it("puts actions under a card and no button around it without onPick", async () => {
    const api = { themeAsset: vi.fn(async () => "blob:x") };
    render(<ThemeGallery api={api} themes={[WALL]} actions={(th) => <button type="button">edit {th.key}</button>} />);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["edit wall"]);
    await waitFor(() => expect(api.themeAsset).toHaveBeenCalled());
  });

  it("colours a sketch from the base and the theme's own colour variables, never from a url", () => {
    expect(sketchColours(WALL)).toMatchObject({ bg: "#101010", accent: "hotpink" });
    expect(sketchColours(BUILTIN_THEMES[2]!).bg).toBe("#d9cfbd"); // the paper desk
    const sneaky = { ...WALL, css: "--bg: var(--x);\n--accent: red; color: blue;" };
    expect(sketchColours(sneaky).bg).toBe("#0b0f14");
  });
});

describe("the sketch follows the theme's engine", () => {
  it("draws one program over the stage when the person has one at a time", () => {
    expect(sketchRects(WALL, "single")).toEqual({ rects: [{ x: 0, y: 0, w: 1, h: 1 }], front: 0 });
  });

  it("draws the dashboard's regions where its grid puts them, and stacks them when the grid is refused", () => {
    const board: ThemeManifest = { ...WALL, engine: "dashboard", version: 2, regions: { areas: ["inbox chat", "work machines"] } };
    const { rects, front } = sketchRects({ ...board, regions: { areas: ["inbox chat chat", "work work machines"] } });
    expect(front).toBeNull();
    expect(rects).toEqual([
      { x: 0, y: 0, w: 1 / 3, h: 0.5 },
      { x: 1 / 3, y: 0, w: 2 / 3, h: 0.5 },
      { x: 0, y: 0.5, w: 2 / 3, h: 0.5 },
      { x: 2 / 3, y: 0.5, w: 1 / 3, h: 0.5 },
    ]);
    // "a b" over "b a" is no rectangle: the engine stacks the regions in one column
    expect(sketchRects({ ...board, regions: { areas: ["a b", "b a"] } }).rects).toEqual([
      { x: 0, y: 0, w: 1, h: 0.5 },
      { x: 0, y: 0.5, w: 1, h: 0.5 },
    ]);
  });

  it("keeps the desktop's three windows for a theme of the desktop engine", () => {
    expect(sketchRects(WALL).rects).toHaveLength(3);
  });
});
