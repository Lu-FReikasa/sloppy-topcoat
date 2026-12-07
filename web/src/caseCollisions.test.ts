// Windows and macOS file systems ignore case: `./Dashboard` there may resolve to `dashboard.ts` instead of
// `Dashboard.tsx` (TypeScript tries `.ts` before `.tsx`). Linux CI would not notice, so this test does.
import { readdirSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// The last extension of a path: matches ".tsx" in "a/Dashboard.tsx", nothing in "a/README" or "a.b/c".
// https://regex101.com/?regex=%5C.%5B%5E.%2F%5D%2B%24&testString=a%2FDashboard.tsx%0Aa%2FREADME%0Aa.b%2Fc
const EXTENSION = /\.[^./]+$/;

// A script module or a folder (what an import without an extension can resolve to): matches "a/x.tsx" and
// "a/folder", rejects "a/x.css" (stylesheets are always imported with their extension).
// https://regex101.com/?regex=%28%5C.%28tsx%3F%7Cjsx%3F%7Cmjs%29%7C%2F%5B%5E.%2F%5D%2B%29%24&testString=a%2Fx.tsx%0Aa%2Ffolder%0Aa%2Fx.css
const IMPORTABLE = /(\.(tsx?|jsx?|mjs)|\/[^./]+)$/;

const stem = (path: string): string => path.replace(EXTENSION, "");

/** The groups of importable paths whose names (without the last extension) differ only by case. */
export function caseCollisions(paths: readonly string[]): string[][] {
  const byName = paths
    .filter((path) => IMPORTABLE.test(path))
    .reduce<Map<string, string[]>>(
      (groups, path) => groups.set(stem(path).toLowerCase(), [...(groups.get(stem(path).toLowerCase()) ?? []), path]),
      new Map(),
    );
  return [...byName.values()].filter((group) => new Set(group.map(stem)).size > 1);
}

// The web folder, whatever directory vitest runs from (a string, not a URL: jsdom replaces the URL class).
const WEB = dirname(dirname(fileURLToPath(import.meta.url)));

/** Every file and folder under `rel` (relative to web/), joined with "/" on every platform. */
function files(rel: string): string[] {
  return readdirSync(`${WEB}/${rel}`, { withFileTypes: true }).flatMap((entry) => {
    const path = `${rel}/${entry.name}`;
    return entry.isDirectory() ? [path, ...files(path)] : [path];
  });
}

describe("case collisions", () => {
  it("finds names that differ only by case once the extension is gone", () => {
    expect(caseCollisions(["a/Dashboard.tsx", "a/dashboard.ts", "a/dashboard.test.ts", "a/X.css", "a/x.ts"])).toEqual([
      ["a/Dashboard.tsx", "a/dashboard.ts"],
    ]);
  });

  it("no two importable paths in web/src differ only by case", () => {
    expect(caseCollisions(files("src"))).toEqual([]);
  });
});
