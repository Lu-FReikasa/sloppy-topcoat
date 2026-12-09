import { describe, expect, it } from "vitest";
import { ablagen, shelve } from "./ablagen";
import type { Project } from "./types";

function p(id: string, parent: string | null = null, tooDeep = false): Project {
  return {
    id,
    title: id,
    description: "",
    status: "active",
    scope: {},
    parent_id: parent,
    too_deep: tooDeep,
    revision: 1,
    created_at: null,
    updated_at: null,
  };
}

describe("shelve", () => {
  it("puts each Akte below its Ablage", () => {
    const rows = shelve([
      p("A"),
      p("B"),
      p("a1", "A"),
      p("b1", "B"),
      p("a2", "A"),
    ]);
    expect(rows.map((r) => `${r.depth}${r.project.id}`)).toEqual([
      "0A", "1a1", "1a2", "0B", "1b1",
    ]); // prettier-ignore
  });

  it("keeps an older deeper project, flagged, below its Akte", () => {
    const rows = shelve([p("A"), p("a1", "A"), p("x", "a1", true)]);
    expect(rows.map((r) => [r.project.id, r.depth, r.tooDeep])).toEqual([
      ["A", 0, false],
      ["a1", 1, false],
      ["x", 2, true],
    ]);
  });

  it("lists a project whose parent is not listed at the top, and drops none", () => {
    const rows = shelve([
      p("orphan", "gone"),
      p("A"),
      p("y", "x", true),
      p("x", "a1", true),
      p("a1", "A"),
    ]);
    expect(rows.map((r) => r.project.id).sort()).toEqual([
      "A",
      "a1",
      "orphan",
      "x",
      "y",
    ]);
    expect(rows.find((r) => r.project.id === "orphan")?.depth).toBe(0);
  });
});

describe("ablagen", () => {
  it("offers only top-level projects outside the trash", () => {
    const trashed = { ...p("T"), trashed_at: "2026-12-01T00:00:00Z" };
    expect(ablagen([p("A"), p("a1", "A"), trashed]).map((x) => x.id)).toEqual([
      "A",
    ]);
  });
});
