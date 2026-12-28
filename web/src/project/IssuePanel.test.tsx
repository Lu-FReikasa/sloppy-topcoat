import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, type ApiClient } from "../api/client";
import { IssuePanel } from "./IssuePanel";
import {
  isIssue,
  type IssueFix,
  type IssuePlan,
  type ProjectNode,
} from "./types";

const task = {
  id: "t1",
  kind: "task",
  number: "2.1",
  status: "in_review",
  revision: 3,
  project_id: "p1",
  body: "Zielanwendung: dev\nProgramm: issue_check\nErgebnisform: Diagnose\nArt: issue\n",
} as unknown as ProjectNode;

function fix(
  state: IssueFix["state"],
  extra: Partial<IssueFix> = {},
): IssueFix {
  return {
    id: `f-${state}`,
    issue_id: "t1",
    summary: "Fenster folgen beim Ziehen",
    state,
    edits: [{ path: "hub/src/topcoat_hub/x.py", old: "a", new: "b" }],
    files: [],
    branch: null,
    base_commit: null,
    commit: null,
    diff: "",
    tests: null,
    rollout: null,
    error: null,
    created_at: null,
    updated_at: null,
    ...extra,
  };
}

function setup(
  fixes: IssueFix[],
  plan: IssuePlan | null = null,
  probe_mandate: unknown = null,
  isAdmin = true,
  over: Partial<ProjectNode> = {},
) {
  const api = {
    issueFixes: vi.fn().mockResolvedValue({
      fixes,
      plan,
      probe_mandate,
      probe_scope: {
        de: "Die Untersuchung darf …",
        en: "The investigation may …",
      },
    }),
    allowProbes: vi.fn().mockResolvedValue({ mandate: {} }),
    revokeProjectMandate: vi.fn().mockResolvedValue({ mandate: {} }),
    iterateProjectNode: vi.fn().mockResolvedValue({ task: "t1", run: "r" }),
    applyFix: vi.fn().mockResolvedValue(fixes[0]),
    rolloutFix: vi.fn().mockResolvedValue(fixes[0]),
    discardFix: vi.fn(),
    withdrawFix: vi.fn().mockResolvedValue(fixes[0]),
    confirmIssue: vi.fn().mockResolvedValue({ task, run: null }),
    giveIssuePlan: vi.fn().mockResolvedValue({ plan }),
  };
  render(
    <IssuePanel
      api={api as unknown as ApiClient}
      task={{ ...task, ...over }}
      isAdmin={isAdmin}
      onChanged={vi.fn()}
      onError={vi.fn()}
    />,
  );
  return api;
}

describe("the person gives the plan (Plan vorgeben)", () => {
  it("follows a newer plan while nobody typed in the open form, and keeps what was typed", async () => {
    const plan = (summary: string): IssuePlan => ({
      summary,
      steps: [{ path: "web/src/a.ts", symbol: "a", do: "x" }],
      test: { path: "web/src/a.test.ts", do: "y" },
    });
    const answer = (summary: string) => ({ fixes: [], plan: plan(summary) });
    const api = { issueFixes: vi.fn().mockResolvedValue(answer("one")) };
    const panel = (revision: number) => (
      <IssuePanel
        api={api as unknown as ApiClient}
        task={{ ...task, revision }}
        isAdmin
        onChanged={vi.fn()}
        onError={vi.fn()}
      />
    );
    const { rerender } = render(panel(3));
    await screen.findByText("one");
    fireEvent.click(screen.getByRole("button", { name: "Plan vorgeben" }));
    const box = () =>
      screen.getByRole("textbox", {
        name: /Der Plan als JSON/,
      }) as HTMLTextAreaElement;
    api.issueFixes.mockResolvedValue(answer("two"));
    rerender(panel(4));
    await waitFor(() => expect(JSON.parse(box().value).summary).toBe("two"));
    fireEvent.change(box(), { target: { value: "typed" } });
    api.issueFixes.mockResolvedValue(answer("three"));
    rerender(panel(5));
    await screen.findByText("three");
    expect(box().value).toBe("typed");
  });

  it("starts from the issue's plan, sends the edited JSON, and closes the form", async () => {
    const plan: IssuePlan = {
      summary: "Einklappen",
      steps: [
        {
          path: "web/src/project/ListView.tsx",
          symbol: "ListView",
          do: "childCount",
        },
      ],
      test: { path: "web/src/project/collapse.test.tsx", do: "visibleNodes" },
    };
    // a plan the person filed comes back with the hub's mark, which its form would refuse
    const api = setup([], { ...plan, given: true } as IssuePlan);
    fireEvent.click(
      await screen.findByRole("button", { name: "Plan vorgeben" }),
    );
    const box = await screen.findByRole("textbox", {
      name: /Der Plan als JSON/,
    });
    expect(JSON.parse((box as HTMLTextAreaElement).value)).toEqual(plan);
    const edited = { ...plan, summary: "Einklappen pro Projekt" };
    fireEvent.change(box, { target: { value: JSON.stringify(edited) } });
    fireEvent.click(
      screen.getByRole("button", { name: "Plan prüfen und ablegen" }),
    );
    await waitFor(() =>
      expect(api.giveIssuePlan).toHaveBeenCalledWith("t1", edited),
    );
    await waitFor(() =>
      expect(screen.queryByTestId("issue-own-plan")).toBeNull(),
    );
  });

  it("does not send a plan that is no JSON", async () => {
    const api = setup([]);
    fireEvent.click(
      await screen.findByRole("button", { name: "Plan vorgeben" }),
    );
    fireEvent.change(
      await screen.findByRole("textbox", { name: /Der Plan als JSON/ }),
      {
        target: { value: "{ kein json" },
      },
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Plan prüfen und ablegen" }),
    );
    expect(api.giveIssuePlan).not.toHaveBeenCalled();
    expect(
      within(screen.getByTestId("issue-own-plan")).getByRole("alert")
        .textContent,
    ).toBe("Der Plan ist kein gültiges JSON.");
  });

  it("says beside the button why the hub refuses the plan, and keeps what was written", async () => {
    const api = setup([]);
    api.giveIssuePlan.mockRejectedValueOnce(
      new ApiError(422, "http_422", "steps 1: name its place in symbol"),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Plan vorgeben" }),
    );
    const form = within(screen.getByTestId("issue-own-plan"));
    const written = '{"steps": [{"path": "x", "anchor": "def x"}]}';
    fireEvent.change(form.getByRole("textbox"), { target: { value: written } });
    const save = form.getByRole("button", { name: "Plan prüfen und ablegen" });
    fireEvent.click(save);
    expect((await form.findByRole("alert")).textContent).toContain(
      "steps 1: name its place in symbol",
    );
    expect((form.getByRole("textbox") as HTMLTextAreaElement).value).toBe(
      written,
    );
    // the next try starts without the old reason
    fireEvent.click(save);
    await waitFor(() =>
      expect(screen.queryByTestId("issue-own-plan")).toBeNull(),
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("an issue's way to the fix", () => {
  it("is recognised by its line Art: issue", () => {
    expect(isIssue(task)).toBe(true);
    expect(isIssue({ kind: "task", body: "Zielanwendung: dev" })).toBe(false);
  });

  it("drafting a fix is an investigation, with the person's hint; no plan, no button to carry it out", async () => {
    const api = setup([]);
    expect(screen.queryByRole("button", { name: "Ursache suchen" })).toBeNull();
    fireEvent.change(
      await screen.findByRole("textbox", {
        name: "Hinweis für die Untersuchung (optional)",
      }),
      {
        target: { value: "nur beim Ziehen" },
      },
    );
    fireEvent.click(screen.getByRole("button", { name: "Fix entwerfen" }));
    await waitFor(() =>
      expect(api.iterateProjectNode).toHaveBeenCalledWith("t1", {
        feedback: "nur beim Ziehen",
        keep: false,
        program: "issue_investigate",
      }),
    );
    expect(screen.queryByRole("button", { name: "Plan umsetzen" })).toBeNull();
  });

  it("tries need the person's click on a card that shows their whole scope, and can be revoked", async () => {
    const api = setup([]);
    expect(await screen.findByText("Die Untersuchung darf …")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Versuche erlauben" }));
    await waitFor(() => expect(api.allowProbes).toHaveBeenCalledWith("t1", "de"));
  });

  it("an active probe mandate is shown with its uses and revoked on a click", async () => {
    const api = setup([], null, {
      id: "m1",
      expires_at: "2026-11-20T12:00:00Z",
      uses: 2,
      state: "active",
    });
    expect(await screen.findByText(/bisher 2 Versuche/)).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Versuche widerrufen" }),
    );
    await waitFor(() =>
      expect(api.revokeProjectMandate).toHaveBeenCalledWith("m1"),
    );
    expect(api.allowProbes).not.toHaveBeenCalled();
  });

  it("a settled plan is shown and carried out on the person's click", async () => {
    const plan = {
      summary: "Fenster folgen beim Ziehen",
      steps: [
        {
          path: "hub/src/topcoat_hub/x.py",
          anchor: "def drag(",
          do: "follow the pointer",
        },
      ],
      test: { path: "hub/tests/test_drag.py", do: "a drag moves the window" },
    };
    const api = setup([], plan);
    expect(
      await screen.findByText("follow the pointer", { exact: false }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Plan umsetzen" }));
    await waitFor(() =>
      expect(api.iterateProjectNode).toHaveBeenCalledWith("t1", {
        feedback: "",
        keep: false,
        program: "issue_plan",
      }),
    );
  });

  it("a draft is applied, a passed fix rolled out, each on its own click", async () => {
    const passed = {
      id: "f-2",
      diff: "diff --git a/x b/x",
      diff_sha256: "d".repeat(64),
      core_paths: [],
    };
    const api = setup([
      fix("draft"),
      fix("passed", {
        ...passed,
        tests: { state: "passed", output: "12 passed" },
      }),
    ]);
    fireEvent.click(
      await screen.findByRole("button", { name: "Übernehmen und testen" }),
    );
    await waitFor(() => expect(api.applyFix).toHaveBeenCalledWith("f-draft"));
    expect(api.rolloutFix).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: "Auf den Hub einspielen" }),
    );
    // the click names the diff the card showed
    await waitFor(() =>
      expect(api.rolloutFix).toHaveBeenCalledWith("f-2", "d".repeat(64)),
    );
    expect(screen.getByText("Tests: bestanden")).toBeTruthy();
  });

  it("a passed fix into the security core offers no roll-out and says where it goes", async () => {
    const core = {
      diff: "diff --git a/x b/x",
      diff_sha256: "d".repeat(64),
      core_paths: ["hub/src/topcoat_hub/auth.py"],
    };
    setup([fix("passed", core)]);
    expect((await screen.findByTestId("fix-core")).textContent).toContain(
      "hub/src/topcoat_hub/auth.py",
    );
    expect(
      screen.queryByRole("button", { name: "Auf den Hub einspielen" }),
    ).toBeNull();
  });

  it("a passed fix of the node offers no roll-out and names the pull request", async () => {
    const node = {
      diff: "diff --git a/x b/x",
      diff_sha256: "d".repeat(64),
      pr_only: true,
    };
    setup([fix("passed", node)]);
    expect((await screen.findByTestId("fix-pr-only")).textContent).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Auf den Hub einspielen" }),
    ).toBeNull();
  });

  it("a test run opens with its counts and first failure, the whole log one click away", async () => {
    const output = [
      "E       assert 3 == 2",
      "FAILED hub/tests/test_x.py::test_x - assert 3 == 2",
      "===== 1 failed, 1204 passed, 2 skipped in 61.20s =====",
    ].join("\n");
    setup([fix("failed", { id: "f-1", tests: { state: "failed", output } })]);
    const run = await screen.findByTestId("test-run");
    expect(run.textContent).toContain(
      "Tests: fehlgeschlagen · 1.204 bestanden, 1 fehlgeschlagen, 2 übersprungen",
    );
    expect(run.textContent).toContain(
      "Erster Fehler: hub/tests/test_x.py::test_x – assert 3 == 2",
    );
    expect(run.textContent).not.toContain("Kein fehlgeschlagener Test");
    const log = run.querySelector("details") as HTMLDetailsElement;
    expect(log.open).toBe(false);
    expect(log.querySelector("summary")?.textContent).toBe(
      "Vollständige Testausgabe",
    );
    expect(log.querySelector("pre")?.textContent).toBe(output);
  });

  it("a passed fix names the tests that are red without it too", async () => {
    const output =
      "FAILED tests/test_x.py::test_x - assert 3 == 2\n1 failed, 40 passed in 6s";
    const known_red = ["tests/test_x.py::test_x"];
    setup([
      fix("passed", {
        id: "f-1",
        tests: { state: "failed", output, known_red },
      }),
    ]);
    const note = await screen.findByTestId("known-red");
    expect(note.textContent).toBe(
      "Auch ohne diesen Fix rot, also nicht seine Schuld: tests/test_x.py::test_x",
    );
  });

  it("a red run without a failing test in its log says the failure is elsewhere", async () => {
    // the hub's tests passed, the web part failed at lint: no test line says what broke
    const output = [
      "===== 3545 passed in 121.30s =====",
      "=== web: lint, typecheck, tests",
      "Cannot find module 'mermaid'",
    ].join("\n");
    setup([fix("failed", { id: "f-1", tests: { state: "failed", output } })]);
    const run = await screen.findByTestId("test-run");
    expect(run.textContent).toContain("3.545 bestanden, 0 fehlgeschlagen");
    expect(run.textContent).toContain("Kein fehlgeschlagener Test im Log");
  });

  it("fixes that failed the same way in a row are one row that says how often", async () => {
    const same = {
      failure_print: "AssertionError | test_x.py::test_x | assert # == #",
    };
    const key = { failure_print: "KeyError | test_x.py::test_x | 'family'" };
    const api = setup([
      fix("failed", { id: "f-1", summary: "erster", ...same }),
      fix("failed", { id: "f-2", summary: "zweiter", ...same }),
      fix("failed", { id: "f-3", summary: "dritter", ...key }),
      fix("failed", { id: "f-4", summary: "vierter", ...key }),
      fix("failed", {
        id: "f-5",
        summary: "fünfter",
        ...key,
        error: "Tests rot. Der Rest des Logs.\nTraceback",
      }),
    ]);
    expect(await screen.findByText("3× derselbe Fehler")).toBeTruthy();
    expect(screen.getByText("2× derselbe Fehler")).toBeTruthy();
    expect(screen.getAllByTestId("fix-failed")).toHaveLength(2);
    // the row shows the newest attempt, its fingerprint and the reason in one sentence
    const row = screen.getAllByTestId("fix-failed")[1]!;
    expect(row.textContent).toContain("fünfter");
    expect(within(row).getByTestId("fix-why").textContent).toBe(
      "KeyError | test_x.py::test_x | 'family' Tests rot.",
    );
    // the older attempts are folded in the row and can still be discarded one by one
    const earlier = within(row).getByTestId("fix-earlier");
    expect(earlier.textContent).toContain(
      "Frühere Versuche mit demselben Ende: 2",
    );
    fireEvent.click(
      within(earlier).getAllByRole("button", { name: "Verwerfen" })[0]!,
    );
    await waitFor(() => expect(api.discardFix).toHaveBeenCalledWith("f-3"));
  });

  it("a shortened fingerprint is whole in the fold, not only in a hover title", async () => {
    const long = `AssertionError | tests/${"deep/".repeat(12)}test_x.py::test_x | assert # == #`;
    setup([
      fix("failed", { id: "f-1", failure_print: long }),
      fix("failed", { id: "f-2", failure_print: "KeyError | x" }),
    ]);
    const rows = await screen.findAllByTestId("fix-failed");
    expect(within(rows[0]!).getByTestId("fix-why").textContent).not.toContain(
      long,
    );
    expect(within(rows[0]!).getByTestId("fix-print").textContent).toBe(long);
    // a fingerprint that fits the row is not repeated in the fold
    expect(within(rows[1]!).queryByTestId("fix-print")).toBeNull();
  });

  it("after a fix runs: 'does not work' starts the next fix with what still fails", async () => {
    const api = setup([
      fix("live", {
        rollout: { message: "the hub runs x", build: "abc+fix-2.1" },
      }),
    ]);
    // a live fix's reason in view is the roll-out's message; the build is in the fold
    expect((await screen.findByTestId("fix-why")).textContent).toBe(
      "the hub runs x",
    );
    expect(screen.getByText(/abc\+fix-2\.1/)).toBeTruthy();
    fireEvent.change(
      screen.getByRole("textbox", { name: "Was geht noch nicht?" }),
      { target: { value: "springt noch" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Geht nicht: nächster Fix" }),
    );
    await waitFor(() =>
      expect(api.confirmIssue).toHaveBeenCalledWith("t1", {
        works: false,
        feedback: "springt noch",
      }),
    );
    // sent: the question after the next roll-out starts with an empty field
    await waitFor(() =>
      expect(screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Was geht noch nicht?" }).value).toBe(""),
    );
  });

  it("asks also on the issue the roll-out closed, once per roll-out", async () => {
    const answered = fix("live", { id: "old", rollout: { answer: "fails" } });
    const api = setup([answered, fix("live", { rollout: {} })], null, null, true, { status: "done" });
    fireEvent.click(await screen.findByRole("button", { name: "Geht" }));
    await waitFor(() => expect(api.confirmIssue).toHaveBeenCalledWith("t1", { works: true }));
  });

  it("asks no more once it was answered, nor on an archived issue", async () => {
    setup([fix("live", { rollout: { answer: "works" } })], null, null, true, { status: "done" });
    await screen.findByTestId("fix-live");
    expect(screen.queryByRole("button", { name: "Geht" })).toBeNull();
    cleanup();
    setup([fix("live", { rollout: {} })], null, null, true, { status: "dropped" });
    await screen.findByTestId("fix-live");
    expect(screen.queryByRole("button", { name: "Geht" })).toBeNull();
  });
});

describe("the local review (B3)", () => {
  it("is offered once a fix has a diff and starts the read-only issue_review program", async () => {
    const api = setup([
      fix("passed", { diff: "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b" }),
    ]);
    fireEvent.click(
      await screen.findByRole("button", { name: "Lokal prüfen" }),
    );
    await waitFor(() =>
      expect(api.iterateProjectNode).toHaveBeenCalledWith("t1", {
        feedback: "",
        keep: false,
        program: "issue_review",
      }),
    );
  });

  it("is not offered without a diff", async () => {
    setup([fix("draft")]);
    await screen.findAllByRole("button");
    expect(screen.queryByTestId("issue-review")).toBeNull();
  });
});

describe("the issue programs are an administrator's", () => {
  const plan: IssuePlan = {
    summary: "Einklappen",
    steps: [{ path: "web/src/x.tsx", symbol: "X", do: "klappen" }],
    test: { path: "web/src/x.test.tsx", do: "klappt" },
  };
  const STARTS = [
    "Fix entwerfen",
    "Plan vorgeben",
    "Brief öffnen",
    "Mit dem lokalen Modell entwerfen",
    "Mockup entwerfen",
    "Plan umsetzen",
    "Lokal prüfen",
    "Versuche erlauben",
    "Übernehmen und testen",
    "Geht nicht: nächster Fix",
  ];
  const fixes = [fix("live"), fix("draft", { diff: "+a" })];

  it("shows an administrator every start", async () => {
    setup(fixes, plan);
    await screen.findByText("Einklappen");
    for (const name of STARTS)
      expect(screen.getByRole("button", { name })).toBeTruthy();
    expect(screen.queryByText(/nur Admins/)).toBeNull();
  });

  it("shows anybody else the plan and the fixes, no start, and says why", async () => {
    setup(fixes, plan, null, false);
    await screen.findByText("Einklappen");
    for (const name of STARTS)
      expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.getByText(/nur Admins/)).toBeTruthy();
    expect(screen.getByTestId("fix-draft")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Geht" })).toBeTruthy();
  });
});

describe("a click that waits for the workshop", () => {
  it("shows its place in line and is taken back with one click, not applied or discarded", async () => {
    const api = setup([fix("waiting", { place: 2 })]);
    const row = await screen.findByTestId("fix-waiting");
    expect(within(row).getByTestId("fix-place").textContent).toContain("2");
    expect(within(row).getAllByRole("button")).toHaveLength(1);
    fireEvent.click(within(row).getByRole("button", { name: "Zurückziehen" }));
    await waitFor(() => expect(api.withdrawFix).toHaveBeenCalledWith("f-waiting"));
  });
});
