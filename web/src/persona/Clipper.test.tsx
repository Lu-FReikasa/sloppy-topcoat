import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import "../i18n";
import de from "../i18n/de.json";
import en from "../i18n/en.json";
import { CLIPPER, CLIPPER_MANIFEST } from "../test/figureFixtures";
import { Figure } from "./Figure";
import { figuresOf, lineOf, MOODS, moodOf, queueLineOf, ticketNumber, type FigureData } from "./figures";

describe("Clipper's mood comes from the chat's state", () => {
  it("work first, then a failure, then a waiting click", () => {
    expect(moodOf({ running: true, checking: false })).toBe("thinking");
    expect(moodOf({ running: true, checking: true, last: "error" })).toBe("working");
    expect(moodOf({ running: false, checking: false, last: "error", waiting: true })).toBe("error");
    expect(moodOf({ running: false, checking: false, last: "complete", waiting: true })).toBe("waiting");
    expect(moodOf({ running: false, checking: false, last: "complete" })).toBe("done");
    expect(moodOf({ running: false, checking: false })).toBe("idle");
  });

  it("the same seed says the same line, and every mood has lines in both languages", () => {
    const n = CLIPPER.lines.idle.de.length;
    expect(lineOf(CLIPPER, "idle", 5, "de")).toBe(lineOf(CLIPPER, "idle", 5 + n, "de"));
    const missing = MOODS.flatMap((mood) =>
      ["en", "de"].filter((lang) => !lineOf(CLIPPER, mood, 0, lang)).map((lang) => `${mood} ${lang}`),
    );
    expect(missing).toEqual([]);
    expect(lineOf(CLIPPER, "done", 0, "de")).not.toBe(lineOf(CLIPPER, "done", 0, "en"));
  });

  it("draws the figure from its data with its mood and says its line", () => {
    const { container } = render(<Figure figure={CLIPPER} mood="error" seed={0} />);
    const fig = screen.getByRole("figure");
    expect(fig.getAttribute("data-mood")).toBe("error");
    expect(fig.getAttribute("data-figure")).toBe("clipper");
    expect(fig.className).toContain("clip-error");
    expect(screen.getByRole("status").textContent).toBe(CLIPPER.lines.error.de[0]);
    // every layer of the data is drawn with its colour, what he holds in one group
    expect(container.querySelectorAll("svg path")).toHaveLength(CLIPPER.layers.length);
    expect(container.querySelector(".clip-ember")?.getAttribute("fill")).toBe("#ff5a14");
    expect(container.querySelector(".clip-cig .clip-ember")).not.toBeNull();
    expect(container.querySelector("svg")?.getAttribute("viewBox")).toBe("0 0 120 160");
  });

  it("draws any figure a plug-in brings, not only Clipper", () => {
    const [other] = figuresOf([
      {
        ...CLIPPER_MANIFEST,
        id: "blob",
        persona: {
          ...(CLIPPER_MANIFEST.persona as object),
          key: "blob",
          name: "Blob",
          figure: { width: 16, height: 16, layers: [{ id: "outline", d: "M0 0h4v4h-4z", fill: "#123456" }] },
        },
      },
    ]) as [FigureData];
    const { container } = render(<Figure figure={other} mood="idle" seed={1} />);
    expect(container.querySelectorAll("svg path")).toHaveLength(1);
    expect(screen.getByRole("figure").getAttribute("data-figure")).toBe("blob");
  });

  it("a manifest without a complete figure brings none", () => {
    expect(figuresOf([{ id: "board", title_key: "x" }])).toEqual([]);
    const lines = { ...(CLIPPER_MANIFEST.persona as { lines: object }).lines, idle: undefined };
    expect(figuresOf([{ ...CLIPPER_MANIFEST, persona: { ...(CLIPPER_MANIFEST.persona as object), lines } }])).toEqual(
      [],
    );
  });
});

describe("Clipper at work (the desktop plan, 6.3/6.3a)", () => {
  it("holds a ticket while he waits, his application's prop, and a cigarette that burns with the work", () => {
    const { container, rerender } = render(
      <Figure figure={CLIPPER} mood="working" seed={0} app="research" queue={{ number: 47, ahead: 2 }} />,
    );
    expect(screen.getByTestId("clipper-ticket").textContent).toContain("Nr. 47");
    expect(screen.getByTestId("clipper-ticket").textContent).toContain("noch 2 vor dir");
    expect(screen.getByRole("status").textContent).toBe("Nr. 47. Natürlich.");
    expect(queueLineOf(CLIPPER, 0, 47, "en")).toBe("No. 47. Of course.");
    const fig = container.querySelector("figure") as HTMLElement;
    expect(fig.className).toContain("clip-app-research");
    expect(fig.textContent).toContain("🔍");
    rerender(<Figure figure={CLIPPER} mood="working" seed={0} app="research" burn={0.5} />);
    expect(fig.style.getPropertyValue("--burn")).toBe("0.5");
    expect(screen.queryByTestId("clipper-ticket")).toBeNull();
  });

  it("gives a task the same two-digit ticket each time", () => {
    const n = ticketNumber("7df190c2-0748-4384-9044-5918a00a525b");
    expect(n).toBe(ticketNumber("7df190c2-0748-4384-9044-5918a00a525b"));
    expect(n).toBeGreaterThanOrEqual(10);
    expect(n).toBeLessThan(100);
  });
});

describe("the plug-ins the hub ships (#20)", () => {
  it("name a title the plug-ins page finds in both languages", () => {
    const dir = join(process.cwd(), "..", "hub", "src", "topcoat_hub", "plugin_data");
    const keys = readdirSync(dir)
      .filter((f) => f.endsWith(".json"))
      .map((f) => (JSON.parse(readFileSync(join(dir, f), "utf8")) as { title_key: string }).title_key);
    expect(keys.length).toBeGreaterThan(0);
    const missing = keys.flatMap((k) =>
      [en, de]
        .filter(
          (cat) =>
            typeof k.split(".").reduce<unknown>((o, p) => (o as Record<string, unknown> | undefined)?.[p], cat) !==
            "string",
        )
        .map((cat) => `${k} ${cat === en ? "en" : "de"}`),
    );
    expect(missing).toEqual([]);
  });
});
