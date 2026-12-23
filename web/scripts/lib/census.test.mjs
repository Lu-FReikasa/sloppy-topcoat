// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { fakeAnswer, ITEMS, readPrograms, sample } from "./census-data.mjs";
import { inEnglish, summaryOf, targetsOf, textsIn, translationCheck } from "./census.mjs";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const map = JSON.parse(read("../../../proto/ui/gui-map.json"));

describe("what the census opens", () => {
  it("is every view of the GUI map: by its address, or at an item of the invented data", () => {
    const { targets, closed } = targetsOf(map, ITEMS);
    expect(closed).toEqual([]);
    const views = map.views.map((v) => v.id).filter((id) => !id.startsWith("shell."));
    expect([...new Set(targets.map((t) => t.view))].sort()).toEqual(views.sort());
  });

  it("names a view that needs an item nobody gave, and keeps to the views asked for", () => {
    const small = { views: [{ id: "page.a", link: "#/v/a" }, { id: "page.b", link: null }] };
    expect(targetsOf(small)).toEqual({ targets: [{ view: "page.a", item: "", href: "#/v/a", steps: [] }], closed: ["page.b"] });
    expect(targetsOf(small, {}, ["a"]).closed).toEqual([]);
  });
});

describe("the invented hub", () => {
  it("offers the programs of the hub's own list, with every page in them known", () => {
    const boot = fakeAnswer("/api/ui/bootstrap", { lang: "de", look: "terminal" });
    const known = new Set(boot.modules.map((m) => m.id));
    expect(boot.workspaces.length).toBeGreaterThan(3);
    for (const w of boot.workspaces) {
      // Research is an assistant without an area of its own (D151)
      if (w.key !== "research") expect(w.modules.length, w.key).toBeGreaterThan(0);
      for (const m of w.modules) expect(known.has(m), m).toBe(true);
    }
  });

  it("reads a program over comments and its own title, whatever the line ends", () => {
    const source = 'BUILTIN_TEMPLATES: list = [\n    _program(\n        # "old" name\n        "chat",\n        16,\n        "Start",\n        "tc",\n        10,\n        [\n            "page.home",  # "page.gone"\n        ],\n        _x(),\n        title_key="workspace.start",\n    ),\n    _program("wiki", 1, "Wiki", "W", 27, ["page.wiki"], _NO),\n]\n';
    for (const text of [source, source.replace(/\n/g, "\r\n")])
      expect(readPrograms(text).map((p) => [p.key, p.title_key, p.modules])).toEqual([
        ["chat", "workspace.start", ["page.home"]],
        ["wiki", "workspace.wiki", ["page.wiki"]],
      ]);
  });

  it("answers any path of the contract in its shape, and none it does not have", () => {
    expect(fakeAnswer("/api/keys", { lang: "de" }).length).toBeGreaterThan(0);
    expect(fakeAnswer("/api/no-such-thing", { lang: "de" })).toBeUndefined();
  });

  it("ends a shape that holds itself", () => {
    const schemas = { Tree: { type: "object", required: ["id", "below"], properties: { id: { type: "string" }, below: { type: "array", items: { $ref: "#/x/Tree" } } } } };
    expect(sample({ $ref: "#/x/Tree" }, schemas).below).toEqual([]);
  });
});

describe("texts that are not in the GUI's language", () => {
  const check = translationCheck({
    en: { save: "Save changes", count: "{{n}} of {{all}}", on: "on {{node}}", house: "House model", long: "Read the <1>handbook of the hub</1> first" },
    de: { save: "Änderungen speichern", count: "{{n}} von {{all}}", on: "auf {{node}}", house: "Hausmodell", long: "Lies zuerst das <1>Handbuch des Hubs</1>" },
  });
  const wrong = (lang, text, data = "") => check(lang, [{ text, at: "p" }], data).map((f) => f.what);

  it("finds the other language, a bare key and a text written into the code", () => {
    expect(wrong("de", "Save changes")).toEqual(['"Save changes" is the text for "en"']);
    expect(wrong("en", "reports.status.odd")).toEqual(['"reports.status.odd" is the key of a text, not the text']);
    expect(wrong("en", "Nothing to see")).toEqual(['"Nothing to see" is in no catalogue']);
  });

  it("lets pass what the catalogue, the hub's data or both together give", () => {
    for (const text of ["Änderungen speichern", "3 von 12", "auf node-amd", "node-amd: Hausmodell", "Handbuch des Hubs", "Angebot für die Heizung", "12.12.2026"])
      expect(wrong("de", text, "node-amd\nAngebot für die Heizung")).toEqual([]);
  });

  it("does not take a sentence for a pattern of two places", () => {
    expect(wrong("en", "Nothing of value")).toHaveLength(1);
  });

  it("names a tab in English whatever the language of the variant", () => {
    const name = inEnglish({ en: { a: "Access" }, de: { a: "Zugang" } });
    expect(["Zugang", "Access", "Archiv (1)"].map(name)).toEqual(["Access", "Access", "Archiv (1)"]);
  });

  it("knows the data from every depth of an answer", () => {
    expect(textsIn({ a: ["x", { b: "y  z" }], c: 1, d: null })).toEqual(["x", "y z"]);
  });
});

it("sums a fault up once, with the variants that have it", () => {
  const row = (variant, px) => ({
    key: "models", variant, buttons: 2, fields: 0, selects: 0, disabled: 1, empty: 10, more: {},
    findings: px ? [{ kind: "overflow", at: "div.x", what: `scrolls ${px} px sideways` }] : [],
  });
  const text = summaryOf([row("a", 40), row("b", 90), row("c", 0)], { title: "T", missed: ["page.b: no item"] });
  expect(text.match(/div\.x/g)).toHaveLength(1);
  expect(text).toContain("scrolls 40 px sideways (a, b)");
  expect(text).toContain("| overflow | scrolls sideways, or a scroll area inside another | 1 | 2 |");
  expect(text).toContain("- page.b: no item");
});
