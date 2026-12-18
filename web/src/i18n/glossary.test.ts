import { describe, expect, it } from "vitest";
import de from "./de.json";
import glossary from "./glossary.de.json";

/** Every German text of the catalogue, without its {{placeholders}} (they are code, not words). */
function texts(node: unknown, out: string[] = []): string[] {
  if (typeof node === "string") out.push(node.replace(/\{\{[^}]*\}\}/g, " "));
  else if (node && typeof node === "object")
    for (const v of Object.values(node)) texts(v, out);
  return out;
}

function count(word: string, all: string[]): number {
  const re = new RegExp(`(^|[^\\p{L}])${word}(?![\\p{L}])`, "u");
  return all.filter((s) => re.test(s)).length;
}

describe("the German glossary", () => {
  const all = texts(de);
  const baseline = glossary.baseline as Record<string, number>;

  it("finds a word only as a whole word and not in a placeholder", () => {
    expect(
      count(
        "Run",
        ["Ein Run läuft", "Rundgang", "{{running}}"].map((s) => texts(s)[0]!),
      ),
    ).toBe(1);
  });

  it("refuses English words where the glossary has a German one", () => {
    const over: string[] = [];
    for (const [german, english] of Object.entries(glossary.terms)) {
      for (const word of english) {
        const n = count(word, all);
        if (n > (baseline[word] ?? 0))
          over.push(`${word} (${n}x): write "${german}"`);
      }
    }
    expect(over).toEqual([]);
  });
});
