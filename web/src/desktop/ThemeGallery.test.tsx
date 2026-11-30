import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import "../i18n";
import { BUILTIN_THEMES, type ThemeManifest } from "./theme";
import { ThemeGallery, sketchColours } from "./ThemeGallery";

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
    const buttons = screen.getAllByRole("button");
    // one card per built-in theme, only the one in use pressed
    const inUse = BUILTIN_THEMES.map((th) => String(th.key === "leitstand"));
    expect(buttons.map((b) => b.getAttribute("aria-pressed"))).toEqual(inUse);
    fireEvent.click(buttons[BUILTIN_THEMES.findIndex((th) => th.key === "schreibtisch")]!);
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
