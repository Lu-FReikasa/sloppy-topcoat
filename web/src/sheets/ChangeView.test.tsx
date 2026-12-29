import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChangeView, mergeChords, mergeWords } from "./ChangeView";
import type { SheetChange, SheetLine, SheetSection } from "./types";

const line = (...pairs: [string | null, string][]): SheetLine => ({ segments: pairs.map(([chord, text]) => ({ chord, text })) });
const part = (index: number, kind: string, label: string, ...lines: SheetLine[]): SheetSection => ({ index, kind, label, repeat_of: null, lines });
const intro = part(0, "intro", "Intro", line(["C", " "]));
const side = { title: "Probe", artist: "", key: "C", capo: 0 };
const change: SheetChange = {
  before: { ...side, sections: [intro, part(1, "verse", "Strophe 1", line(["C", "eins "], ["G", "zwei"]), line([null, "drei"])), part(2, "other", "Rest", line([null, "weg"]))] },
  after: { ...side, sections: [intro, part(1, "verse", "Strophe 1", line(["C", "eins "], ["Em", "zwei"]), line([null, "vier"]))] },
  sounding: false, shift: 0, notes: [], same_fields: [], same_parts: 1, complete: true,
  parts: [
    { state: "same", old: 0, new: 0, lines: [] },
    { state: "changed", old: 1, new: 1, lines: [{ state: "changed", old: 0, new: 0 }, { state: "changed", old: 1, new: 1 }] },
    { state: "removed", old: 2, new: null, lines: [{ state: "removed", old: 0, new: null }] },
  ],
};

describe("a change drawn in the sheet", () => {
  it("marks what goes, what comes and what changed by sign, down to the chord", () => {
    const { container } = render(<ChangeView change={change} />);
    const gone = [...container.querySelectorAll("del")].map((d) => d.textContent);
    expect(gone[0]).toBe("G"); // only the chord, not its line
    expect(container.querySelector("ins")!.textContent).toBe("Em");
    expect(gone.some((g) => g?.includes("drei"))).toBe(true);
    expect(screen.getAllByRole("img", { name: "Geändert" })).toHaveLength(2);
    expect(screen.getAllByRole("img", { name: "Gelöscht" }).length).toBeGreaterThan(0);
  });

  it("folds what stays, and opens it on a click", () => {
    const { container } = render(<ChangeView change={change} />);
    const fold = screen.getByRole("button", { name: "Intro · unverändert" });
    expect(container.querySelectorAll(".sheet-part")).toHaveLength(2);
    fireEvent.click(fold);
    expect(container.querySelectorAll(".sheet-part")).toHaveLength(3);
  });

  it("shows the plain sheet before and after, without a mark", () => {
    const { container } = render(<ChangeView change={change} />);
    const views = within(screen.getByRole("group", { name: "Ansicht" }));
    fireEvent.click(views.getByRole("button", { name: "Vorher" }));
    expect(container.textContent).toContain("weg");
    expect(container.querySelector("del, ins, [role=img]")).toBeNull();
    fireEvent.click(views.getByRole("button", { name: "Nachher" }));
    expect(container.textContent).not.toContain("weg");
    expect(container.textContent).toContain("Em");
  });

  it("starts a column wherever either line has a chord, and keeps chords of one place together", () => {
    expect(mergeChords(line(["C", "eins "], ["G", "zwei"]), line(["C", "eins zw"], ["D", ""], ["F", "ei"]))).toEqual([
      { text: "eins ", old: "C", now: "C" },
      { text: "zw", old: "G", now: "" },
      { text: "ei", old: "", now: "D F" },
    ]);
  });
});

describe("a line whose words changed", () => {
  const winter = line([null, "Wie "], ["G", "oft hat "], ["C", "nicht zur "], ["D7", "Winterszeit"]);
  const marked = (cells: ReturnType<typeof mergeWords>) => cells!.filter((c) => c.was !== undefined).map((c) => [c.was, c.text]);
  const chords = (cells: ReturnType<typeof mergeWords>) => cells!.filter((c) => c.old || c.now).map((c) => [c.old, c.now]);

  it("marks only the changed word and keeps the chords once", () => {
    const cells = mergeWords(winter, line([null, "Wie "], ["G", "oft hat "], ["C", "nicht zur "], ["D7", "Weihnachtszeit"]));
    expect(marked(cells)).toEqual([["Winterszeit", "Weihnachtszeit"]]);
    expect(chords(cells)).toEqual([["G", "G"], ["C", "C"], ["D7", "D7"]]);
  });

  it("takes an added word, a removed word and a changed chord", () => {
    expect(marked(mergeWords(winter, line([null, "Wie "], ["G", "oft hat "], ["C", "nicht zur "], [null, "kalten "], ["D7", "Winterszeit"])))).toEqual([["", "kalten "]]);
    expect(marked(mergeWords(winter, line([null, "Wie "], ["G", "oft "], ["C", "nicht zur "], ["D7", "Winterszeit"])))).toEqual([["hat ", ""]]);
    const cells = mergeWords(winter, line([null, "Wie "], ["G", "oft hat "], ["C", "nicht zur "], ["Em", "Weihnachtszeit"]));
    expect(chords(cells)).toContainEqual(["D7", "Em"]);
  });

  it("keeps a chord inside an unchanged word on its syllable", () => {
    const cells = mergeWords(line([null, "die Blät"], ["G", "ter rot"]), line([null, "die Blät"], ["G", "ter grün"]));
    expect(cells).toContainEqual({ text: "ter ", old: "G", now: "G" });
  });

  it("leaves a rewritten line as old above new", () => {
    expect(mergeWords(winter, line(["D7", "Ein Baum von dir mich hoch erfreut"]))).toBeNull();
  });
});
