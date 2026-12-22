/** The files a unified diff touches, with the lines it adds and removes in each. Pure. */
export function diffFiles(
  diff: string,
): { path: string; added: number; removed: number }[] {
  const out: { path: string; added: number; removed: number }[] = [];
  let cur: { path: string; added: number; removed: number } | null = null;
  for (const line of diff.split("\n")) {
    if (line.startsWith("diff --git ")) {
      cur = null;
      continue;
    }
    if (line.startsWith("+++ ")) {
      const path = line.slice(4).replace(/^b\//, "").trim();
      cur = { path, added: 0, removed: 0 };
      out.push(cur);
      continue;
    }
    if (line.startsWith("--- ")) {
      // the old side; a new file says /dev/null here and is named by its "+++" line
      continue;
    }
    if (!cur) continue;
    if (line.startsWith("+")) cur.added++;
    else if (line.startsWith("-")) cur.removed++;
  }
  return out;
}

/** The line of a test run's output that says how it ended ("2024 passed in 43s"), or null. */
export function testSummary(output: string | undefined): string | null {
  if (!output) return null;
  // eslint-disable-next-line no-control-regex
  const plain = output.replace(/\u001b\[[0-9;]*m/g, "");
  const lines = plain
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  const hits = lines.filter((l) => /\b\d+ (passed|failed)\b/.test(l));
  return hits.length
    ? // a red run says its counts again at its end
      [...new Set(hits.map((l) => l.replace(/^=+\s*|\s*=+$/g, "")))].join(" · ")
    : null;
}
