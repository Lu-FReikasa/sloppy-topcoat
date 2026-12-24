import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { BriefPanel } from "./BriefPanel";
import type { ProjectNode } from "./types";

const task = {
  id: "t1",
  kind: "task",
  status: "in_review",
  revision: 1,
} as unknown as ProjectNode;
const TEXT =
  "# Brief for Claude: Scroll\n\n## Open questions\n\n- which store?\n";

function setup(ready: boolean, isAdmin = true) {
  const api = {
    issueBrief: vi.fn().mockResolvedValue({ text: TEXT }),
    checkIssueBrief: vi.fn().mockResolvedValue({
      ready,
      problems: ready ? [] : ["open questions are left"],
      places: [],
    }),
    fileIssueBrief: vi
      .fn()
      .mockResolvedValue({
        ready: true,
        problems: [],
        places: [],
        report: "r1",
      }),
    iterateProjectNode: vi.fn().mockResolvedValue({ task: "t1", run: "r" }),
  };
  const act = async (run: () => Promise<unknown>) => {
    await run();
  };
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.assign(navigator, { clipboard: { writeText } });
  render(
    <BriefPanel
      api={api as unknown as ApiClient}
      task={task}
      isAdmin={isAdmin}
      busy={false}
      act={act}
      onError={vi.fn()}
    />,
  );
  return { api, writeText };
}

describe("the brief for Claude (B1)", () => {
  it("drafts with the local model through the issue_brief program", async () => {
    const { api } = setup(false);
    fireEvent.click(screen.getByRole("button", { name: "Brief öffnen" }));
    await screen.findByRole("textbox", { name: "Brief für Claude" });
    fireEvent.click(
      screen.getByRole("button", { name: "Mit dem lokalen Modell entwerfen" }),
    );
    // the open text would be the old brief: the panel closes, "Open" reads the new draft
    expect(
      screen.queryByRole("textbox", { name: "Brief für Claude" }),
    ).toBeNull();
    await waitFor(() =>
      expect(api.iterateProjectNode).toHaveBeenCalledWith("t1", {
        feedback: "",
        keep: false,
        program: "issue_brief",
      }),
    );
  });

  it("drafts a mockup through the issue_mockup program", async () => {
    const { api } = setup(false);
    fireEvent.click(screen.getByRole("button", { name: "Mockup entwerfen" }));
    await waitFor(() =>
      expect(api.iterateProjectNode).toHaveBeenCalledWith("t1", {
        feedback: "",
        keep: false,
        program: "issue_mockup",
      }),
    );
  });

  it("copies only a brief the hub found ready, and files it first", async () => {
    const { api, writeText } = setup(false);
    fireEvent.click(screen.getByRole("button", { name: "Brief öffnen" }));
    const box = await screen.findByRole("textbox", {
      name: "Brief für Claude",
    });
    expect((box as HTMLTextAreaElement).value).toBe(TEXT);
    const copy = screen.getByRole("button", { name: "Kopieren" });
    expect(copy).toHaveProperty("disabled", true); // not checked yet
    fireEvent.click(screen.getByRole("button", { name: "Prüfen" }));
    expect(await screen.findByText("open questions are left")).toBeTruthy();
    expect(copy).toHaveProperty("disabled", true);
    expect(api.fileIssueBrief).not.toHaveBeenCalled();
    expect(writeText).not.toHaveBeenCalled();
  });

  it("a ready brief is filed and put on the clipboard; an edit needs a new check", async () => {
    const { api, writeText } = setup(true);
    fireEvent.click(screen.getByRole("button", { name: "Brief öffnen" }));
    const box = await screen.findByRole("textbox", {
      name: "Brief für Claude",
    });
    fireEvent.click(screen.getByRole("button", { name: "Prüfen" }));
    await screen.findByText(/Fertig: jede Stelle/);
    fireEvent.click(screen.getByRole("button", { name: "Kopieren" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(TEXT));
    expect(api.fileIssueBrief).toHaveBeenCalledWith("t1", TEXT);
    fireEvent.change(box, { target: { value: TEXT + "more" } });
    expect(screen.getByRole("button", { name: "Kopieren" })).toHaveProperty(
      "disabled",
      true,
    );
  });
});
