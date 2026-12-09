// views/README.md: a view does not know the engine, the window or the theme that shows it. A view that
// imports desktop/, webshell/ or layout/ would tie it to one engine; this test keeps that out.
import { readFileSync, readdirSync } from "node:fs";
import { dirname, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// views/, whatever directory vitest runs from (a string, not a URL: jsdom replaces the URL class).
const VIEWS = dirname(fileURLToPath(import.meta.url));
const SRC = dirname(VIEWS);
const ENGINES = ["desktop", "webshell", "layout"].map((name) => resolve(SRC, name));

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = resolve(dir, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

// The module path of every import and re-export: `from "x"`, `import("x")` and a bare `import "x"`.
// https://regex101.com/?regex=%28%3F%3Afrom%5Cs%2B%7Cimport%5Cs*%5C%28%5Cs*%7Cimport%5Cs%2B%29%5B%22%27%5D%28%5B%5E%22%27%5D%2B%29%5B%22%27%5D&testString=import+%7B+a+%7D+from+%22..%2F..%2Fdesktop%2Fstate%22%3B%0Aconst+m+%3D+await+import%28%27..%2F..%2Flayout%2Fintent%27%29%3B%0Aimport+%22..%2F..%2Fwebshell%2Fshell.css%22%3B
const IMPORT = /(?:from\s+|import\s*\(\s*|import\s+)["']([^"']+)["']/g;

/** The imports of `text` (the source of the file `file`) that land in an engine or window folder
 *  (src/desktop/, src/webshell/, src/layout/), resolved from the file's own folder. */
export function engineImports(file: string, text: string): string[] {
  return [...text.matchAll(IMPORT)]
    .map((m) => m[1]!)
    .filter((path) => {
      if (!path.startsWith(".")) return false;
      const target = resolve(dirname(file), path);
      return ENGINES.some((dir) => target === dir || target.startsWith(dir + sep));
    });
}

describe("views stay headless", () => {
  it("finds an import of an engine folder, and only that", () => {
    const file = resolve(VIEWS, "handovers", "HandoversPage.tsx");
    const text = [
      'import { a } from "../../desktop/state";',
      "const b = await import('../../layout/intent');",
      'import "../../webshell/shell.css";',
      'export { c } from "../../api/client";',
      'import { d } from "./groups";',
      'import { e } from "../desktop/notes";', // views/desktop/, a view's own folder
      'import { f } from "react";',
    ].join("\r\n");
    expect(engineImports(file, text)).toEqual([
      "../../desktop/state",
      "../../layout/intent",
      "../../webshell/shell.css",
    ]);
  });

  it("no view imports desktop/, webshell/ or layout/", () => {
    const files = sources(VIEWS);
    expect(files.length).toBeGreaterThan(0); // an empty folder would pass on nothing
    const found = files.flatMap((file) =>
      engineImports(file, readFileSync(file, "utf8")).map(
        (path) => `${file.slice(VIEWS.length + 1)}: ${path}`,
      ),
    );
    expect(found).toEqual([]);
  });
});
