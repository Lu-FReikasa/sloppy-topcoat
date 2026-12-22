import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import i18n from "../i18n";
import { ApprovalsPage } from "./ApprovalsPage";
import type { WaitingFix } from "./types";

const DIFF =
  "diff --git a/hub/x.py b/hub/x.py\n--- a/hub/x.py\n+++ b/hub/x.py\n@@\n-a\n+b\n+c\n";

function fix(over: Partial<WaitingFix>): WaitingFix {
  return {
    id: "f1",
    issue_id: "n1",
    summary: "Names unused locals before the workshop",
    state: "passed",
    edits: [],
    files: [],
    branch: null,
    base_commit: "17215fe7",
    commit: null,
    diff: DIFF,
    diff_sha256: "d".repeat(64),
    tests: { state: "passed", output: "== 12 passed in 3s ==" },
    rollout: null,
    error: null,
    created_at: null,
    updated_at: null,
    current: true,
    issue: { id: "n1", project_id: "p1", number: "2.65", title: "F841 lint" },
    ...over,
  };
}

function setup(fixes: WaitingFix[]) {
  const api = {
    projectApprovals: vi
      .fn()
      .mockResolvedValue({ fixes, change_sets: [], stale_change_sets: 3 }),
    rolloutFix: vi.fn().mockResolvedValue({}),
  };
  const onOpen = vi.fn();
  const onCount = vi.fn();
  render(
    <ApprovalsPage
      api={api as unknown as ApiClient}
      tick={0}
      onError={vi.fn()}
      onDone={vi.fn()}
      onOpen={onOpen}
      onCount={onCount}
    />,
  );
  return { api, onOpen, onCount };
}

describe("ApprovalsPage", () => {
  it("shows what a fix changes and rolls it out with the print of the diff it showed", async () => {
    const { api, onOpen, onCount } = setup([fix({})]);
    expect(await screen.findByText("hub/x.py")).toBeTruthy();
    expect(screen.getByText("+2")).toBeTruthy();
    expect(screen.getByText(/12 passed in 3s/)).toBeTruthy();
    expect(
      screen.getByText(i18n.t("project.approvals.stale", { count: 3 })),
    ).toBeTruthy();
    await waitFor(() => expect(onCount).toHaveBeenCalledWith(1));
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("project.approvals.rollout") }),
    );
    await waitFor(() =>
      expect(api.rolloutFix).toHaveBeenCalledWith("f1", "d".repeat(64)),
    );
    fireEvent.click(screen.getByRole("button", { name: "2.65 F841 lint" }));
    expect(onOpen).toHaveBeenCalledWith("p1", "n1");
  });

  it("offers no roll-out for a fix made on older code, and says why; it is not counted", async () => {
    const { onCount } = setup([fix({ current: false, why: "base_changed" })]);
    expect(
      await screen.findByText(i18n.t("project.approvals.why.base_changed")),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", {
        name: i18n.t("project.approvals.rollout"),
      }),
    ).toBeNull();
    await waitFor(() => expect(onCount).toHaveBeenCalledWith(0));
  });
});
