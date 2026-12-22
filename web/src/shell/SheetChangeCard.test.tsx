import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import i18n from "../i18n";
import type { ChangeNote, ProposedSheet, SheetChange, SheetLine } from "../sheets/types";
import { mockFetch } from "../test/mockFetch";
import type { AgentProposal } from "../types";
import { changeWords, partLine } from "./changeWords";
import { ProposalCard } from "./ProposalCard";

const SHEET = "11111111-1111-4111-8111-111111111111";
const proposal = {
  id: "p1", task_id: "t1", kind: "sheet_edit", node: "sheets", capability: "sheets.edit", input: { id: SHEET, edits: [], base: "x" },
  reason: "Du wolltest Em statt G", effect: "e", who_notices: "w", way_back: "b", evidence: [], preview: "--- alt\n+++ neu\n-[G]\n+[Em]",
  hash: "h", status: "pending", expires_at: null, decided_at: null, result: null, created_at: null,
} as AgentProposal;

const NOTES: ChangeNote[] = [
  { op: "removed", what: "part", part: "Hinweis", kind: "other", side: "before", near: "Intro", near_kind: "intro", count: 1, chords: false },
  { op: "changed", what: "chords", part: "Strophe 1", kind: "verse", line: 2, old_chords: "G", new_chords: "Em", count: 1 },
  { op: "added", what: "part", part: "Zwischenspiel", kind: "interlude", side: "after", near: "Refrain", near_kind: "chorus", count: 1, chords: true },
];
const side = { title: "Abendlicht", artist: "x", key: "C", capo: 0, sections: [] };
const change = (over: Partial<SheetChange> = {}): SheetChange => ({
  before: side, after: side, sounding: false, shift: 0, parts: [], notes: NOTES,
  same_fields: ["title", "artist", "key", "capo"], same_parts: 4, complete: true, ...over,
});
const seen = (over: Partial<ProposedSheet> = {}): ProposedSheet => ({
  sheet_id: SHEET, title: "Abendlicht", state: "open", version: null, change: change(), proposal, ...over,
});

function show(answer: unknown, p: AgentProposal = proposal) {
  const mock = mockFetch({
    "GET /api/sheets/proposed/p1": answer,
    "POST /api/agent/proposals/p1/execute": { ...proposal, status: "executed" },
  });
  render(<ProposalCard api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} proposal={p} onChanged={() => undefined} />);
  return mock;
}
const details = () => screen.getByText("Technische Einzelheiten").closest("details")!;

describe("the approval card of a sheet's change", () => {
  it("says in words what changes, what stays and how to go back, and folds the technical part", async () => {
    const mock = show(seen());
    expect(await screen.findByRole("heading", { name: "Sheet ändern: Abendlicht" })).toBeTruthy();
    expect(screen.getByText("Das ändert sich (3 Stellen)")).toBeTruthy();
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "− GelöschtHinweis (vor: Intro): 1 Zeile ohne Akkorde",
      "~ GeändertStrophe 1, Zeile 2: Akkord G wird zu Em",
      "+ NeuZwischenspiel (nach: Refrain): 1 Zeile",
    ]);
    expect(screen.getByText("Titel, Interpret, Tonart und Kapo. 4 weitere Teile des Lieds.")).toBeTruthy();
    expect(screen.getByText("Zurück geht es jederzeit unter Sheets › Abendlicht › Verlauf.")).toBeTruthy();
    expect(screen.getByText("Begründung des Assistenten: Du wolltest Em statt G")).toBeTruthy();
    expect(details().open).toBe(false);
    expect(details().textContent).toContain("sheets.edit");
    expect(screen.getByRole("link", { name: "Im Sheet ansehen" }).getAttribute("href")).toBe(`#/sheets/${SHEET}/proposal/p1`);
    fireEvent.click(screen.getByRole("button", { name: "Übernehmen" }));
    await waitFor(() => expect(mock.calls.some((c) => c.method === "POST" && c.url.endsWith("/p1/execute"))).toBe(true));
  });

  it.each([
    ["changed", "Das Sheet hat sich inzwischen geändert."],
    ["gone", "Das Sheet ist gelöscht."],
  ] as const)("offers no click the hub would refuse: %s", async (state, says) => {
    show(seen({ state }));
    expect(await screen.findByText(new RegExp(`^${says.replace(".", "\\.")}`))).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Übernehmen" })).toBeNull();
    expect(screen.getByRole("button", { name: "Ablehnen" })).toBeTruthy();
  });

  it("names the entry of the history after the click, without the answer's raw text", async () => {
    show(seen({ state: "saved", version: 2 }), { ...proposal, status: "executed", result: { ok: true, output: { sheet: SHEET } } });
    expect(await screen.findByText(/Gespeichert als Nr\. 2 im Verlauf/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Verlauf öffnen" }).getAttribute("href")).toBe(`#/sheets/${SHEET}/history`);
    expect(screen.queryByText(/hat der Node geantwortet/)).toBeNull();
  });

  it("shows the exact text when there are no words for it, and leaves no change out silently", async () => {
    show(() => new Response("{}", { status: 500 }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(details().open).toBe(true);
    expect(details().textContent).toContain("+[Em]");
  });

  it("says when the words are not all of it", async () => {
    show(seen({ change: change({ complete: false }) }));
    expect(await screen.findByText(/Nicht alles lässt sich in Worte fassen/)).toBeTruthy();
  });

  it("shows every line of a new or deleted part, folded under its note", async () => {
    const lines: SheetLine[] = Array.from({ length: 300 }, (_, i) => ({ segments: [{ chord: "G", text: `Zeile ${i}` }] }));
    const notes = NOTES.map((n) => (n.what === "part" ? { ...n, count: 300, lines } : n));
    show(seen({ change: change({ notes }) }));
    const folds = await screen.findAllByText("Inhalt zeigen");
    expect(folds).toHaveLength(2); // none for the changed line
    for (const fold of folds) {
      const box = fold.closest("details")!;
      expect(box.open).toBe(false);
      const said = [...box.querySelectorAll("li")].map((li) => li.textContent);
      expect(said).toHaveLength(300);
      expect(said[299]).toBe("„[G]Zeile 299“");
    }
    expect(screen.queryByText(/Nicht alles lässt sich in Worte fassen/)).toBeNull();
  });

  it("does not call the parts of a transposed song the same", async () => {
    show(seen({ change: change({ shift: 2, notes: [{ op: "changed", what: "shift", count: 2 }], same_fields: ["title"] }) }));
    expect(await screen.findByText("Titel. 4 Teile des Lieds, bis auf die Tonlage.")).toBeTruthy();
  });

  it("cannot be applied before it says what it does", () => {
    show(() => new Promise(() => undefined));
    expect(screen.getByRole("button", { name: "Übernehmen" })).toHaveProperty("disabled", true);
  });
});

describe("a line of a new or deleted part", () => {
  it.each<[SheetLine, string]>([
    [{ segments: [{ chord: "Am", text: "eins " }, { chord: null, text: "zwei" }, { chord: "", text: "" }] }, "„[Am]eins zwei[]“"],
    [{ segments: [{ chord: "Am", text: " " }, { chord: "F", text: "" }] }, "„[Am] [F]“"],
    [{ segments: [{ chord: null, text: "  a   b " }] }, "„  a   b “"],
    [{ segments: [{ chord: "C\u200b", text: "a\u202eb" }] }, "„[C[U+200B]]a[U+202E]b“"],
    [{ comment: "lei\u00adse" }, "Hinweis „lei[U+00AD]se“"],
    [{ segments: [] }, "leere Zeile"],
  ])("%o", (line, words) => {
    expect(partLine(line, i18n.t)).toBe(words);
    expect(partLine(line, i18n.getFixedT("en"))).not.toMatch(/sheetChange|\{\{/);
  });
});

describe("a change in words", () => {
  const at = { part: "Strophe 1", kind: "verse", line: 2 };
  const cases: [ChangeNote, string][] = [
    [{ op: "changed", what: "shift", count: 2, old: "C", new: "D" }, "Alle Akkorde 2 Halbtöne höher (Tonart C wird zu D)"],
    [{ op: "changed", what: "shift", count: -1 }, "Alle Akkorde 1 Halbton tiefer"],
    [{ op: "changed", what: "field", field: "capo", old: "", new: "3" }, "Kapo: ohne wird zu Bund 3. Das allein ändert die Griffe, nicht den Klang."],
    [{ op: "changed", what: "field", field: "title", old: "A", new: "B" }, "Titel: A wird zu B"],
    [{ op: "added", what: "field", field: "tempo", old: "", new: "90" }, "tempo: 90"],
    [{ op: "changed", what: "label", part: "Vers 2", kind: "verse", old: "Strophe 2", old_kind: "verse", new: "Vers 2" }, "Der Teil „Strophe 2“ heißt jetzt „Vers 2“"],
    [{ op: "changed", what: "label", part: "A", kind: "chorus", old: "A", old_kind: "verse", new: "A" }, "A: ist jetzt Refrain statt Strophe"],
    [{ op: "changed", what: "label", part: "B", kind: "chorus", old: "A", old_kind: "verse", new: "B" }, "Der Teil „A“ heißt jetzt „B“ und ist Refrain statt Strophe"],
    [{ op: "changed", what: "repeat", part: "Refrain", kind: "chorus" }, "Refrain: wiederholt jetzt einen anderen Teil als bisher"],
    [{ op: "added", what: "repeat", part: "Refrain", kind: "chorus", count: 0, chords: false }, "Refrain: noch einmal"],
    [{ op: "changed", what: "chords", ...at, old_chords: "G", new_chords: "D", count: 1, nth: 3 }, "Strophe 1, Zeile 2: Akkord Nr. 3 (G) wird zu D"],
    [{ op: "changed", what: "chords", ...at, old_chords: "", new_chords: "D" }, "Strophe 1, Zeile 2: dazu Akkorde D"],
    [{ op: "changed", what: "text", ...at, old: "a", new: "b" }, "Strophe 1, Zeile 2: „a“ wird zu „b“"],
    [{ op: "changed", what: "both", ...at, old: "a", new: "b", old_chords: "", new_chords: "C" }, "Strophe 1, Zeile 2: „a“ mit keinen Akkorden wird zu „b“ mit C"],
    [{ op: "changed", what: "place", ...at, new_chords: "C D" }, "Strophe 1, Zeile 2: Akkorde jetzt an anderer Stelle: C D"],
    [{ op: "changed", what: "both", ...at, old: "a", new: "b", old_chords: "C D", new_chords: "C D", moved: "D" }, "Strophe 1, Zeile 2: „a“ wird zu „b“; jetzt an anderer Stelle: D"],
    [{ op: "changed", what: "chords", ...at, old_chords: "C G", new_chords: "C D", moved: "C D" }, "Strophe 1, Zeile 2: Akkorde C G werden zu C D; jetzt an anderer Stelle: C D"],
    [{ op: "changed", what: "text", ...at, old: "a", new: "a\u202e\u200b" }, "Strophe 1, Zeile 2: „a“ wird zu „a[U+202E][U+200B]“"],
    [{ op: "changed", what: "label", part: "Teil", kind: "other", old: "Other", old_kind: "other", new: "Teil" }, "Der Teil „Other“ heißt jetzt „Teil“"],
    [{ op: "changed", what: "spacing", ...at, old: "a b", new: "a  b" }, "Strophe 1, Zeile 2: nur die Abstände im Text"],
    [{ op: "removed", what: "line", ...at, old: "", old_chords: "C D" }, "Strophe 1, Zeile 2: nur Akkorde C D"],
    [{ op: "added", what: "comment", ...at, new: "leise", new_chords: "" }, "Strophe 1, Zeile 2: Hinweis „leise“"],
    [{ op: "added", what: "line", part: "Other", kind: "other", line: 1, new: "a", new_chords: "" }, "Teil, Zeile 1: „a“"],
  ];
  it.each(cases)("%o", (note, words) => {
    expect(changeWords(note, i18n.t)).toBe(words);
    // the English catalogue has a sentence for it too, with every place filled
    const english = changeWords(note, i18n.getFixedT("en"));
    expect(english).not.toMatch(/sheetChange|\{\{/);
  });
});
