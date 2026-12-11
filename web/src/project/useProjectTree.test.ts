import { describe, expect, it } from "vitest";
import type { ProjectNode } from "./types";
import { visibleNodes } from "./useProjectTree";

const node = (
  id: string,
  parent: string | null = null,
  inReplyTo: string | null = null,
): ProjectNode =>
  ({
    id,
    parent_id: parent,
    kind: inReplyTo ? "report" : "task",
    message: inReplyTo ? { in_reply_to: inReplyTo } : null,
  }) as unknown as ProjectNode;

const ids = (nodes: ProjectNode[], collapsed: string[] = []) =>
  visibleNodes(nodes, new Set(collapsed)).map((r) => r.node.id);

describe("visibleNodes with answers (issue 2.28)", () => {
  // as the store keeps them: request, other task, answer side by side under one topic
  const tree = [node("t"), node("a", "t"), node("b", "t"), node("c", "t", "a")];

  it("puts an answer right under its request, one level deeper", () => {
    expect(ids(tree)).toEqual(["t", "a", "c", "b"]);
    const rows = visibleNodes(tree, new Set());
    const row = (id: string) => rows.find((r) => r.node.id === id);
    expect(row("a")?.depth).toBe(1);
    expect(row("c")?.depth).toBe(2);
    expect(row("a")?.hasChildren).toBe(true);
    expect(row("a")?.childCount).toBe(1);
    expect(row("t")?.childCount).toBe(2); // the answer no longer counts under the topic
  });

  it("hides the answer with its collapsed request, and both with the topic", () => {
    expect(ids(tree, ["a"])).toEqual(["t", "a", "b"]);
    expect(ids(tree, ["t"])).toEqual(["t"]);
  });

  it("keeps an answer to an answer under it", () => {
    const deeper = [...tree, node("d", "t", "c")];
    expect(ids(deeper)).toEqual(["t", "a", "c", "d", "b"]);
  });

  it("leaves an answer whose request is not loaded where it stands", () => {
    const lone = [node("t"), node("c", "t", "gone"), node("b", "t")];
    expect(ids(lone)).toEqual(["t", "c", "b"]);
    expect(visibleNodes(lone, new Set())[1]?.depth).toBe(1);
  });

  it("shows answers that answer each other once, without looping", () => {
    const loop = [node("x", null, "y"), node("y", null, "x")];
    expect(ids(loop).sort()).toEqual(["x", "y"]);
  });
});
