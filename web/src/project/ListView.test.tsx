import { describe, expect, it } from "vitest";
import type { ProjectNode } from "./types";
import { label } from "./ListView";

const t = (key: string) => key;

describe("label", () => {
  it("shows message kind and state for dev.result/accepted", () => {
    const node = {
      message: { type: "dev.result", state: "accepted" },
    } as unknown as ProjectNode;
    expect(label(node, t)).toBe(
      "project.messageKinds.result · project.messageStates.accepted",
    );
  });

  it("shows message kind and state for project.order/awaiting_click", () => {
    const node = {
      message: { type: "project.order", state: "awaiting_click" },
    } as unknown as ProjectNode;
    expect(label(node, t)).toBe(
      "project.messageKinds.order · project.messageStates.awaiting_click",
    );
  });

  it("keeps the report kind for a message type of no known kind (admin.failure)", () => {
    const node = {
      kind: "report",
      report_kind: "message",
      message: { type: "admin.failure", state: "accepted" },
    } as unknown as ProjectNode;
    expect(label(node, t)).toBe("project.reportKinds.message");
  });

  it("falls back to report kind when no message is present", () => {
    const node = {
      kind: "report",
      report_kind: "daily",
    } as unknown as ProjectNode;
    expect(label(node, t)).toBe("project.reportKinds.daily");
  });
});
