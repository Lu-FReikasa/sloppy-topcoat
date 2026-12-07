import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import "../i18n";
import { CLIPPER_MANIFEST } from "../test/figureFixtures";
import { Figure } from "./Figure";
import { assistantFigure, figureOfPersona, figuresOf, MOODS, withSprites, type FigureData } from "./figures";

// a persona plug-in with a sprite sheet (#38): one row per mood, frames of 16 x 16
const SHEET = "0123456789abcdef0123456789abcdef";
const SIZE = 16;
const FPS = 4;
const FRAMES = 2;
const owlManifest = (asset = SHEET) => ({
  id: "owl",
  version: "1.0.0",
  title_key: "x",
  persona: {
    key: "owl",
    name: "Eule",
    figure: {
      width: SIZE,
      height: SIZE,
      sprite: { asset, fps: FPS, moods: Object.fromEntries(MOODS.map((m, i) => [m, { row: i, count: FRAMES }])) },
    },
    lines: Object.fromEntries(MOODS.map((m) => [m, { en: [`Hoo (${m}).`], de: [`Hu (${m}).`] }])),
  },
});

describe("persona figures as data (#38)", () => {
  it("reads a sprite sheet figure and draws the row of its mood", () => {
    const [owl] = figuresOf([owlManifest()]) as [FigureData];
    expect(owl.sprite?.asset).toBe(SHEET);
    const { container, rerender } = render(
      <Figure figure={{ ...owl, sprite: { ...owl.sprite!, url: "blob:sheet" } }} mood="error" seed={0} />,
    );
    const frames = container.querySelector(".clip-sprite") as HTMLElement;
    expect(frames.getAttribute("data-row")).toBe("4");
    expect(frames.style.backgroundImage).toContain("blob:sheet");
    expect(frames.style.getPropertyValue("--sprite-y")).toBe("-64px");
    expect(frames.style.getPropertyValue("--sprite-ms")).toBe("500ms");
    expect(screen.getByRole("status").textContent).toBe("Hu (error).");
    rerender(<Figure figure={owl} mood="idle" seed={0} />);
    // not loaded yet: the place stays empty
    expect((container.querySelector(".clip-sprite") as HTMLElement).style.backgroundImage).toBe("none");
    expect(container.querySelector("svg")).toBeNull();
  });

  it("takes no sprite that names anything but an image id", () => {
    expect(figuresOf([owlManifest("../../api/me")])).toEqual([]);
  });

  it("loads each sheet once with the token, and a sheet that fails leaves it out", async () => {
    const [owl] = figuresOf([owlManifest()]) as [FigureData];
    const themeAsset = vi.fn().mockResolvedValue("blob:one");
    const first = await withSprites({ themeAsset }, [owl]);
    const again = await withSprites({ themeAsset }, [owl]);
    expect(first[0]?.sprite?.url).toBe("blob:one");
    expect(again[0]?.sprite?.url).toBe("blob:one");
    expect(themeAsset).toHaveBeenCalledTimes(1);
    const [other] = figuresOf([owlManifest("fedcba9876543210fedcba9876543210")]) as [FigureData];
    const failing = await withSprites({ themeAsset: vi.fn().mockRejectedValue(new Error("gone")) }, [other]);
    expect(failing[0]?.sprite?.url).toBeUndefined();
  });

  it("the person's persona brings its own figure; the assistant is it, else the first one", () => {
    const figures = figuresOf([CLIPPER_MANIFEST, owlManifest()]);
    expect(figureOfPersona(figures, "owl")?.name).toBe("Eule");
    expect(figureOfPersona(figures, "butler")).toBeNull(); // a persona without a figure
    expect(assistantFigure(figures, "owl")?.plugin).toBe("owl");
    expect(assistantFigure(figures, "butler")?.plugin).toBe("clipper");
    expect(assistantFigure([], "butler")).toBeNull();
    expect(assistantFigure(undefined, "owl")).toBeNull();
  });
});
