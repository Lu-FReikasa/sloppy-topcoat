// @vitest-environment node
// The pictures a handbook page names are the ones the command can take, and it says which state of a
// window they show the way the hub does.
import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { fingerprint, labelled, SHOTS } from "./handbook-shots.mjs";

const read = (path) => JSON.parse(readFileSync(resolve(process.cwd(), path), "utf8"));

describe("the pictures of the handbook pages", () => {
  it("are taken as the text files name them", () => {
    const named = {};
    for (const file of readdirSync(resolve(process.cwd(), "../proto/ui/handbook"))) {
      const page = read(`../proto/ui/handbook/${file}`);
      const pictures = [page.picture, ...page.groups.map((g) => g.picture)].filter(Boolean).map((p) => p.name);
      if (pictures.length) named[page.view] = pictures.sort();
    }
    expect(Object.fromEntries(Object.entries(SHOTS).map(([view, shots]) => [view, Object.keys(shots).sort()]))).toEqual(named);
  });

  it("are reached over names both catalogues have", () => {
    const keys = Object.values(SHOTS).flatMap((shots) => Object.values(shots).flatMap((s) => [...(s.press ?? []).map(([, key]) => key), ...(s.choose ? [s.choose] : [])]));
    for (const lang of ["en", "de"]) for (const key of keys) expect(() => labelled(read(`src/i18n/${lang}.json`), key)).not.toThrow();
    expect(labelled({ tab: { history: "History ({{n}})" } }, "tab.history").test("History (3)")).toBe(true);
  });

  it("have the fingerprint the hub makes (hub/tests/test_handbook_pictures.py has the same one)", () => {
    const view = { id: "page.x", en: "X", de: "Ä", controls: [{ key: "a.save", kind: "button", en: "Save", de: "Speichern" }] };
    expect(fingerprint(view, "de")).toBe("8e178a4748bb0a8a11ebb78e14b901bbbec77dd1e17dbee44f8cf4f1c75638ce");
    expect(fingerprint(view, "en")).not.toBe(fingerprint(view, "de"));
  });
});
