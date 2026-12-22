import { describe, expect, it } from "vitest";
import { diffFiles, testSummary } from "./fixDiff";

describe("diffFiles", () => {
  it("names each file with the lines it adds and removes, a new file by its +++ line", () => {
    const diff = [
      "diff --git a/hub/x.py b/hub/x.py",
      "--- a/hub/x.py",
      "+++ b/hub/x.py",
      "@@ -1,2 +1,3 @@",
      " keep",
      "-old",
      "+new",
      "+more",
      "diff --git a/hub/t.py b/hub/t.py",
      "--- /dev/null",
      "+++ b/hub/t.py",
      "+line",
    ].join("\n");
    expect(diffFiles(diff)).toEqual([
      { path: "hub/x.py", added: 2, removed: 1 },
      { path: "hub/t.py", added: 1, removed: 0 },
    ]);
  });
});

describe("testSummary", () => {
  it("keeps the lines that say how the runs ended, without colours and rulers", () => {
    const out =
      "....\n\u001b[32m===== 812 passed in 40.1s =====\u001b[0m\n Tests  2024 passed (2024)\n";
    expect(testSummary(out)).toBe(
      "812 passed in 40.1s · Tests  2024 passed (2024)",
    );
    const again =
      "1 failed, 40 passed in 6s\nFAILED tests/a.py::b\n1 failed, 40 passed in 6s";
    expect(testSummary(again)).toBe("1 failed, 40 passed in 6s");
    expect(testSummary("no numbers")).toBeNull();
    expect(testSummary(undefined)).toBeNull();
  });
});
