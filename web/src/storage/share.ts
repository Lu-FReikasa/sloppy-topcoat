// The report a person hands to the assistant (D161 item 4): paths, sizes, ages and duplicates of the
// folder that is shown, no content. It goes into the chat's draft, so the person reads it before
// anything is sent. Names below the folders of the release deny list are only summed up. File names
// are other people's text: they stay on one line and never read as a link.
import deny from "../../../proto/files/release-deny.json";
import type { Duplicates, Entry, Scan } from "./scan";

const MAX_ENTRIES = 40;
const MAX_LARGEST = 40;
const MAX_GROUPS = 20;
const MAX_COPIES = 5;

const folders = new Set(deny.dir_names);
const globs = deny.file_globs.map(
  (g) =>
    new RegExp(
      `^${g
        .split("*")
        .map((p) => p.replace(/[.+?^${}()|[\]\\]/g, "\\$&"))
        .join(".*")}$`,
    ),
);

/** Whether a name on this path is on the deny list (compared without case, like the node does). */
export function isDenied(path: string): boolean {
  return path
    .toLowerCase()
    .split(/[\\/]/)
    .some((s) => folders.has(s) || globs.some((g) => g.test(s)));
}

const clean = (s: string): string =>
  s
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u001f\u007f\u2028\u2029]/g, " ")
    .replace(/(https?|ftp|file):/gi, "$1 :")
    .replace(/www\./gi, "www .");

export interface ReportWords {
  intro: string;
  total: string;
  contents: string;
  largest: string;
  duplicates: string;
  withheld: (n: number, size: string) => string;
}

export function report(
  words: ReportWords,
  scan: Scan,
  found: Duplicates | null,
  bytes: (n: number) => string,
): string {
  let hidden = 0;
  let hiddenSize = 0;
  const line = (e: Entry, name: string) =>
    `- ${bytes(e.size)} | ${e.newest?.slice(0, 7) ?? "?"} | ${clean(name)}`;
  const list = (entries: Entry[], max: number) => {
    const out: string[] = [];
    for (const e of entries) {
      if (isDenied(e.name)) {
        hidden++;
        hiddenSize += e.size;
      } else if (out.length < max) out.push(line(e, e.kind === "dir" ? `${e.name}/` : e.name));
    }
    return out;
  };
  const out = [words.intro, "", `${clean(scan.path)}: ${words.total} ${bytes(scan.size)}`];
  out.push("", words.contents, ...list(scan.entries, MAX_ENTRIES));
  out.push("", words.largest, ...list(scan.largest, MAX_LARGEST));
  if (found && found.groups.length > 0) {
    out.push("", words.duplicates);
    let groups = 0;
    for (const g of found.groups) {
      const open = g.files.filter((f) => !isDenied(f.path));
      if (open.length < 2 || groups === MAX_GROUPS) continue;
      groups++;
      const more = g.more + open.length - Math.min(open.length, MAX_COPIES);
      const names = open.slice(0, MAX_COPIES).map((f) => clean(f.path));
      out.push(`- ${bytes(g.size)}: ${names.join(" = ")}${more > 0 ? ` (+${more})` : ""}`);
    }
  }
  if (hidden > 0) out.push("", words.withheld(hidden, bytes(hiddenSize)));
  return out.join("\n");
}
