import { describe, expect, it } from "vitest";
import type { ChatMessage } from "../types";
import { arrange } from "./layout";

function m(id: number, role: string, kind: string, extra: Partial<ChatMessage> = {}) {
  return { id, role, kind, content: "", status: "complete", ...extra } as ChatMessage;
}

describe("arrange", () => {
  it("hides the looking-now bubble and attaches the card to its answer", () => {
    const rows = arrange([
      m(1, "user", "say"),
      m(2, "assistant", "say"),
      m(3, "assistant", "report", { agent_task_id: "t" }),
      m(4, "assistant", "say", { agent_task_id: "t" }),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 4]);
    expect(rows[1]?.report?.id).toBe(3);
  });

  it("keeps a card out of its answer while the answer is still being written", () => {
    const rows = arrange([
      m(1, "user", "say"),
      m(2, "assistant", "say"),
      m(3, "assistant", "report", { agent_task_id: "t" }),
      m(4, "assistant", "say", { agent_task_id: "t", status: "running" }),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 3, 4]);
    expect(rows.some((r) => r.report)).toBe(false);
  });

  it("attaches the card to a closing line the hub wrote (no task on it)", () => {
    const rows = arrange([
      m(1, "user", "say"),
      m(3, "assistant", "report", { agent_task_id: "t" }),
      m(4, "assistant", "say"),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 4]);
    expect(rows[1]?.report?.id).toBe(3);
  });

  it("never drops an answer the hub wrote into the looking-now bubble", () => {
    // live 2026-12-15: after a reload only the folded card was left of the answer
    const rows = arrange([
      m(1, "user", "say"),
      m(2, "assistant", "say", { content: "Soll ich es als Issue anlegen?" }),
      m(3, "assistant", "report"),
      m(4, "user", "say"),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 2, 3, 4]);
  });

  it("leaves the card of an earlier turn out of the answer to the next question", () => {
    const rows = arrange([
      m(1, "user", "say"),
      m(2, "assistant", "say"),
      m(3, "assistant", "report"),
      m(4, "user", "say"),
      m(5, "assistant", "say"),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 2, 3, 4, 5]);
    expect(rows.some((r) => r.report)).toBe(false);
  });

  it("keeps the hub's offer of an issue when a later line of the hub follows its card", () => {
    // no question in between: an order handed on earlier is done and says so
    const rows = arrange([
      m(1, "user", "say"),
      m(2, "assistant", "say", { content: "Soll ich es als Issue anlegen?" }),
      m(3, "assistant", "report", {
        report: { issue: { filed: false } } as unknown as ChatMessage["report"],
      }),
      m(4, "assistant", "say", { content: "Sheets ist fertig." }),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 2, 3, 4]);
    expect(rows.some((r) => r.report)).toBe(false);
  });

  it("shows the looking-now bubble once at most when two cards follow it", () => {
    const rows = arrange([
      m(1, "user", "say"),
      m(2, "assistant", "say"),
      m(3, "assistant", "report", { agent_task_id: "a" }),
      m(4, "assistant", "report", { agent_task_id: "b" }),
      m(5, "assistant", "say", { agent_task_id: "b" }),
    ]);
    expect(rows.map((r) => r.message.id)).toEqual([1, 3, 5]);
    expect(rows[2]?.report?.id).toBe(4);
  });

  it("leaves plain conversations alone", () => {
    const list = [m(1, "user", "say"), m(2, "assistant", "say")];
    expect(arrange(list).map((r) => r.message.id)).toEqual([1, 2]);
  });
});
