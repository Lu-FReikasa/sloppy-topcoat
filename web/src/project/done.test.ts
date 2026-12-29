import { describe, expect, it } from "vitest";
import { node as fixture } from "../test/projectFixtures";
import { filterNamesDone, withoutDone } from "./done";
import type { ProjectNode } from "./types";

const node = (n: Partial<ProjectNode> & { id: string }) => fixture({ title: n.id, ...n });
const ids = (ns: { id: string }[]) => ns.map((n) => n.id);

describe("withoutDone", () => {
  it("leaves out finished and dropped tasks with their results", () => {
    const nodes = [
      node({ id: "a", status: "done" }),
      node({ id: "r", kind: "report", status: null, parent_id: "a" }),
      node({ id: "b", status: "dropped" }),
      node({ id: "c", status: "todo" }),
    ];
    expect(ids(withoutDone(nodes))).toEqual(["c"]);
  });

  it("keeps a finished task with something unfinished below it", () => {
    const nodes = [
      node({ id: "a", status: "done" }),
      node({ id: "b", status: "done", parent_id: "a" }),
      node({ id: "c", status: "in_review", parent_id: "b" }),
    ];
    expect(ids(withoutDone(nodes))).toEqual(["a", "b", "c"]);
  });

  it("keeps an open question under a finished task", () => {
    const nodes = [
      node({ id: "a", status: "done" }),
      node({ id: "q", kind: "report", report_kind: "question", status: null, parent_id: "a" }),
    ];
    expect(ids(withoutDone(nodes))).toEqual(["a", "q"]);
  });
});

describe("withoutDone with what waits for the person", () => {
  it("keeps a finished task the hub says waits for a click, and what it stands under", () => {
    const nodes = [
      node({ id: "a", status: "done" }),
      node({ id: "b", status: "done", parent_id: "a" }),
      node({ id: "c", status: "done" }),
    ];
    expect(ids(withoutDone(nodes, new Set(["b"])))).toEqual(["a", "b"]);
  });
});

describe("filterNamesDone", () => {
  it("knows a filter that asks about the status", () => {
    expect(filterNamesDone("status = done")).toBe(true);
    expect(filterNamesDone("done = false")).toBe(true);
    expect(filterNamesDone("priority >= 3")).toBe(false);
  });
});
