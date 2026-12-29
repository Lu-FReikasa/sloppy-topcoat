import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Line } from "./SheetBody";

const words = (c: HTMLElement) => [...c.querySelectorAll(".sheet-word")].map((w) => [...w.querySelectorAll(".sheet-text")].map((t) => t.textContent).join(""));
const chords = (c: HTMLElement) => [...c.querySelectorAll(".sheet-seg")].map((s) => [s.querySelector(".sheet-chord")!.textContent!.trim(), s.querySelector(".sheet-text")!.textContent]);

describe("a line of a sheet", () => {
  it("keeps a word together across its chords, so it only wraps between words", () => {
    const { container } = render(<Line line={{ segments: [{ chord: null, text: "Schnee" }, { chord: "C", text: "flöckchen, Weiß" }, { chord: "G", text: "röckchen" }, { chord: "D", text: "" }] }} />);
    expect(words(container).map((w) => w.trim())).toEqual(["Schneeflöckchen,", expect.stringContaining("Weißröckchen")]);
    expect(chords(container).filter(([c]) => c)).toEqual([["C", "flöckchen, "], ["G", "röckchen"], ["D", "\u00a0"]]);
  });

  it("leaves a line of chords as it is", () => {
    const { container } = render(<Line line={{ segments: [{ chord: "C", text: " " }, { chord: "G", text: "x2" }] }} />);
    expect(container.querySelector(".sheet-word")).toBeNull();
    expect(container.querySelectorAll(".sheet-seg")).toHaveLength(2);
  });

  it("draws no joining rule between a chord without a syllable and the next word", () => {
    const { container } = render(<Line line={{ segments: [{ chord: "C", text: "" }, { chord: "G", text: "Hel" }, { chord: "D", text: "lo" }] }} />);
    expect([...container.querySelectorAll(".is-joined .sheet-text")].map((t) => t.textContent)).toEqual(["Hel"]);
  });
});
