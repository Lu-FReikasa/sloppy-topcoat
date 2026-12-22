import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type ApiClient } from "../api/client";
import i18n from "../i18n";
import {
  chooseProjectAction,
  fakeApi,
  node,
  project,
  TREE,
} from "../test/projectFixtures";
import { ProjectPage, visibleNodes } from "./ProjectPage";

afterEach(() => {
  vi.restoreAllMocks();
});

async function openProject(api: ReturnType<typeof fakeApi>) {
  render(<ProjectPage api={api as unknown as ApiClient} />);
  fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
  await screen.findByRole("heading", { name: "Topcoat", level: 2 });
}

describe("ProjectPage", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  it("lists the projects and shows the numbered tree of the selected one", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    await openProject(api);
    expect(screen.getByText("1.1")).toBeTruthy();
    expect(screen.getByText("Check")).toBeTruthy();
    expect(screen.getByText("Which node?")).toBeTruthy();
  });

  it("opens the case of a waiting thing again and again, also the one the page was opened with", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    const waits = {
      kind: "notice", ref_id: "w1", title: "Reminder: Check", summary: "Topcoat 1.1", application: "project",
      created_at: null, expires_at: null, akte: null, open: { module: "page.project", props: { project: "p1", node: "n1" } },
    };
    api.overview.mockResolvedValue({ waiting: [], notices: [waits], suggestions: [], done: [], reports: [] } as never);
    render(<ProjectPage api={api as unknown as ApiClient} project="p1" node="n1" />);
    await screen.findByRole("heading", { name: "Topcoat", level: 2 });
    for (let i = 0; i < 2; i++) {
      fireEvent.click(screen.getByRole("button", { name: /^Waiting for you/ }));
      expect(screen.queryByRole("heading", { name: "Topcoat", level: 2 })).toBeNull();
      fireEvent.click(await screen.findByRole("button", { name: /Reminder: Check/ }));
      fireEvent.click(screen.getByRole("button", { name: "Show" }));
      expect(await screen.findByRole("heading", { name: "Topcoat", level: 2 })).toBeTruthy();
    }
  });

  it("counts again when the hub says that something new waits, like the navigation", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    const page = (inboxTick: number) => <ProjectPage api={api as unknown as ApiClient} inboxTick={inboxTick} />;
    const { rerender } = render(page(0));
    await screen.findByRole("button", { name: "Waiting for you" });
    api.overviewCount.mockResolvedValue({ waiting: 2, notices: 0 });
    rerender(page(1));
    expect(await screen.findByRole("button", { name: /^Waiting for you ?2$/ })).toBeTruthy();
  });

  it("says how a save ended beside the Save button, also a refused one", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    await openProject(api);
    fireEvent.click(screen.getByText("Check"));
    const title = (await screen.findByDisplayValue(
      "Check",
    )) as HTMLInputElement;
    api.updateProjectNode.mockRejectedValueOnce(
      new ApiError(422, "invalid", "run.models must map a role to a model"),
    );
    fireEvent.change(title, { target: { value: "Check twice" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const refused = await screen.findByRole("alert");
    expect(refused.textContent).toContain("run.models");
    expect(refused.closest(".project-actions")).not.toBeNull();
    // what was typed stays, to be corrected and saved again
    expect(screen.getByDisplayValue("Check twice")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const saved = await screen.findByText("Saved.");
    expect(saved.closest(".project-actions")).not.toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("hides the contents of a collapsed topic", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    await openProject(api);
    fireEvent.click(screen.getByRole("button", { name: "Hide the contents" }));
    expect(screen.queryByText("Check")).toBeNull();
    expect(screen.getByText("Repo")).toBeTruthy();
  });

  it("shows the new-project form only behind the plus, and no badge for an active project", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    render(<ProjectPage api={api as unknown as ApiClient} />);
    await screen.findByRole("button", { name: /Topcoat/ });
    expect(screen.queryByLabelText("In area")).toBeNull();
    expect(screen.queryByText("Active")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "New case or area" }));
    expect(screen.getByLabelText("In area")).toBeTruthy();
  });

  it("creates a project with a title and a description", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    render(<ProjectPage api={api as unknown as ApiClient} />);
    await screen.findByRole("button", { name: /Topcoat/ });
    fireEvent.click(screen.getByRole("button", { name: "New case or area" }));
    fireEvent.change(screen.getByLabelText("Title"), {
      target: { value: "Home-Lab" },
    });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Operations" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() =>
      expect(api.createProject).toHaveBeenCalledWith({
        title: "Home-Lab",
        description: "Operations",
        parent_id: null,
      }),
    );
  });

  it("creates an Akte inside the Ablage picked in the form", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    render(<ProjectPage api={api as unknown as ApiClient} />);
    await screen.findByRole("button", { name: /Topcoat/ });
    fireEvent.click(screen.getByRole("button", { name: "New case or area" }));
    fireEvent.change(screen.getByLabelText("Title"), {
      target: { value: "NAS" },
    });
    fireEvent.change(screen.getByLabelText("In area"), {
      target: { value: project().id },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() =>
      expect(api.createProject).toHaveBeenCalledWith({
        title: "NAS",
        description: "",
        parent_id: project().id,
      }),
    );
  });

  it("saves the grants of the project through the scope editor", async () => {
    const api = fakeApi({ project: project({ scope: {} }), nodes: [] });
    await openProject(api);
    chooseProjectAction("Grants for the agent");
    fireEvent.change(screen.getByLabelText("Development: request a report"), {
      target: { value: "free" },
    });
    fireEvent.change(screen.getByLabelText("Development: create a branch"), {
      target: { value: "confirm" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save grants" }));
    await waitFor(() =>
      expect(api.setProjectScope).toHaveBeenCalledWith("p1", {
        revision: 1,
        scope: { dev: { request_report: "free", create_branch: "confirm" } },
      }),
    );
  });

  it("switches the reports of an Akte off beside its grants (D138 step 5)", async () => {
    const api = fakeApi({ project: project({ parent_id: "a1" }), nodes: [] });
    await openProject(api);
    chooseProjectAction("Grants for the agent");
    const box = screen.getByRole("checkbox", {
      name: "Report finished orders of this Akte in the chat",
    }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    await waitFor(() =>
      expect(api.setProjectReportOrders).toHaveBeenCalledWith("p1", {
        revision: 1,
        on: false,
      }),
    );
  });

  it("makes an Akte confidential beside its grants (D138)", async () => {
    const api = fakeApi({ project: project({ parent_id: "a1" }), nodes: [] });
    await openProject(api);
    chooseProjectAction("Grants for the agent");
    const box = screen.getByRole("checkbox", {
      name: "Confidential: Assistant and reports only point to this Akte",
    }) as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    await waitFor(() =>
      expect(api.setProjectConfidential).toHaveBeenCalledWith("p1", {
        revision: 1,
        on: true,
      }),
    );
  });

  it("has no report switch on a project that is no Akte", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    await openProject(api);
    chooseProjectAction("Grants for the agent");
    expect(
      screen.queryByRole("checkbox", { name: /Report finished orders/ }),
    ).toBeNull();
  });

  it("shows the grant to split large tasks and saves it as project.decompose", async () => {
    const api = fakeApi({ project: project({ scope: {} }), nodes: [] });
    await openProject(api);
    chooseProjectAction("Grants for the agent");
    // the name a screen reader reads is the translated target and action, not raw keys (#597)
    const select = screen.getByRole("combobox", {
      name: "This case: split large tasks into sub-tasks",
    });
    const row = select.closest("tr") as HTMLElement;
    expect(within(row).getByText("This case")).toBeTruthy();
    expect(
      within(row).getByText("split large tasks into sub-tasks"),
    ).toBeTruthy();
    fireEvent.change(select, { target: { value: "free" } });
    fireEvent.click(screen.getByRole("button", { name: "Save grants" }));
    await waitFor(() =>
      expect(api.setProjectScope).toHaveBeenCalledWith("p1", {
        revision: 1,
        scope: { project: { decompose: "free" } },
      }),
    );
  });

  it("clears the grant to split large tasks", async () => {
    const api = fakeApi({
      project: project({
        scope: {
          project: { decompose: "confirm" },
          research: { request_report: "free" },
        },
      }),
      nodes: [],
    });
    await openProject(api);
    chooseProjectAction("Grants for the agent");
    const select = screen.getByLabelText(
      "This case: split large tasks into sub-tasks",
    ) as HTMLSelectElement;
    expect(select.value).toBe("confirm");
    fireEvent.change(select, { target: { value: "none" } });
    fireEvent.click(screen.getByRole("button", { name: "Save grants" }));
    await waitFor(() =>
      expect(api.setProjectScope).toHaveBeenCalledWith("p1", {
        revision: 1,
        scope: { research: { request_report: "free" } },
      }),
    );
  });

  it("lets the person confirm a request that awaits confirmation", async () => {
    const request = node({
      id: "r1",
      title: "Branch for the trace tool",
      number: "3",
      kind: "report",
      report_kind: "request",
      status: null,
      message: {
        type: "project.request",
        from: "project",
        to: "dev",
        chain_id: "c1",
        in_reply_to: null,
        round: 1,
        state: "awaiting_click",
        task_id: null,
        payload: { topic: "Branch for the trace tool" },
        schema_version: 1,
        trust: "own",
        stats: null,
        verification: null,
      },
    });
    const api = fakeApi({ project: project(), nodes: [request] });
    await openProject(api);
    fireEvent.click(
      screen.getByRole("button", { name: /Branch for the trace tool/ }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(api.decideProjectRequest).toHaveBeenCalledWith("r1", true),
    );
  });

  it("opens a result as it reads, with a theme in it as a card to try", async () => {
    const theme = {
      key: "xp-luna",
      name: "XP Luna",
      base: "schreibtisch",
      layout: { kind: "cascade" },
      bar: { position: "bottom", items: ["start", "programs", "clock"] },
      chrome: { buttons: ["minimise", "maximise", "close"], titlebar: "top" },
      motion: { style: "fade", ms: 150 },
      css: "--accent: #245EDC;",
    };
    const result = node({
      id: "r2",
      title: "Ergebnis: XP Theme",
      number: "1.7.1",
      kind: "report",
      report_kind: "document",
      status: null,
      body: [
        "**Stand:** in Prüfung",
        "",
        "```json",
        JSON.stringify(theme, null, 2),
        "```",
      ].join("\n"),
    });
    const api = fakeApi({ project: project(), nodes: [result] });
    await openProject(api);
    fireEvent.click(screen.getByRole("button", { name: /Ergebnis: XP Theme/ }));
    expect(await screen.findByTestId("theme-card")).toBeTruthy();
  });

  it("answers a question on the page", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    await openProject(api);
    fireEvent.click(screen.getByRole("button", { name: /Which node/ }));
    const detail = screen.getByLabelText("Answer", { selector: "input" });
    fireEvent.change(detail, { target: { value: "node-amd" } });
    fireEvent.click(
      within(detail.closest("form") as HTMLElement).getByRole("button", {
        name: "Answer",
      }),
    );
    await waitFor(() =>
      expect(api.answerProjectQuestion).toHaveBeenCalledWith("q1", "node-amd"),
    );
  });

  it("closes an Akte only with a reason, and offers to reopen a closed one", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    await openProject(api);
    chooseProjectAction("Close…");
    const close = screen.getByRole("button", {
      name: "Close",
    }) as HTMLButtonElement;
    expect(close.disabled).toBe(true); // no reason, no closing
    fireEvent.change(screen.getByLabelText("Why?"), {
      target: { value: "  the job is done " },
    });
    fireEvent.click(close);
    await waitFor(() =>
      expect(api.closeProject).toHaveBeenCalledWith(project().id, {
        revision: project().revision,
        reason: "the job is done",
      }),
    );
    expect(await screen.findByText("Closed.")).toBeTruthy();
  });

  it("says a closed Akte is read-only and reopens it with a reason", async () => {
    const api = fakeApi({
      project: project({ status: "closed" }),
      nodes: TREE,
    });
    await openProject(api);
    expect(screen.getByText(/it can be read, not changed/)).toBeTruthy();
    chooseProjectAction("Reopen…");
    fireEvent.change(screen.getByLabelText("Why?"), {
      target: { value: "it broke again" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Reopen" }));
    await waitFor(() =>
      expect(api.reopenProject).toHaveBeenCalledWith(project().id, {
        revision: project().revision,
        reason: "it broke again",
      }),
    );
  });

  it("shows the conflict message when the revision is stale", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    api.updateProject.mockRejectedValueOnce(
      new ApiError(409, "conflict", "stale"),
    );
    await openProject(api);
    chooseProjectAction("Archive");
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent ?? "").toContain(
      "changed meanwhile",
    );
  });

  it("says the hub's reason for another 409, not 'changed meanwhile'", async () => {
    const api = fakeApi({ project: project(), nodes: TREE });
    api.updateProject.mockRejectedValueOnce(
      new ApiError(409, "base_changed", "base changed: the hub runs abc"),
    );
    await openProject(api);
    chooseProjectAction("Archive");
    const text = (await screen.findByRole("alert")).textContent ?? "";
    expect(text).toContain(i18n.t("errors.base_changed"));
    expect(text).not.toContain("changed meanwhile");
  });
});

describe("visibleNodes", () => {
  it("stops polling a running task once Trash is open instead of the project", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = fakeApi({
        project: project(),
        nodes: [
          node({ id: "t1", title: "Run", number: "1", status: "in_progress" }),
        ],
      });
      await openProject(api);
      fireEvent.click(
        screen.getByRole("button", { name: i18n.t("project.trash") }),
      );
      const before = api.projectProject.mock.calls.length;
      await vi.advanceTimersByTimeAsync(10_000);
      const ids = api.projectProject.mock.calls
        .slice(before)
        .map((c) => (c as unknown[])[0]);
      expect(ids).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("gives each node its depth and leaves out the contents of collapsed nodes", () => {
    const shown = visibleNodes(TREE, new Set(["n1"])).map((v) => v.node.id);
    expect(shown).toEqual(["n1", "q1"]);
    const all = visibleNodes(TREE, new Set());
    expect(all.map((v) => v.depth)).toEqual([0, 1, 0]);
    expect(all[0]?.hasChildren).toBe(true);
  });
});
