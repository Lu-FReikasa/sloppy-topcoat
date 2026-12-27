import { fireEvent, render, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { WaitingCard } from "../home/WaitingCard";
import i18n from "../i18n";
import { AskAgent, ScopeEditor } from "../project/AgentScopeForms";
import { AktenScopeCard } from "../project/AktenScopeCard";
import { ChangeSetCard } from "../project/ChangeSetCard";
import { IssuePanel } from "../project/IssuePanel";
import { MessageBlock } from "../project/MessageBlock";
import { SingleChanges } from "../project/SingleChanges";
import { SubtaskView } from "../project/SubtaskView";
import { TrashPage } from "../project/TrashPage";
import type { ProjectChange, ProjectChangeSet, ProjectNode } from "../project/types";
import { drawTrustedSurfacesInPlace } from "./TrustedSurface";

/** The one trusted surface that holds `words`, once it is drawn. */
async function surface(page: HTMLElement, words: string): Promise<ShadowRoot> {
  return waitFor(() => {
    const roots = [...page.querySelectorAll("[data-trusted-surface]")].map((h) => h.shadowRoot);
    const found = roots.filter((r) => r?.querySelector(".trusted")?.textContent?.includes(words));
    expect(found).toHaveLength(1);
    return found[0]!;
  });
}

const button = (root: ShadowRoot, name: string) => [...root.querySelectorAll("button")].find((b) => b.textContent === name)!;
const fill = (root: ShadowRoot, field: string, value: string) => fireEvent.change(root.querySelector(field)!, { target: { value } });
const task = { id: "t1", kind: "task", status: "todo", revision: 1 } as unknown as ProjectNode;
const noop = () => undefined;

const issue = (over: object) => ({
  issueFixes: vi.fn(async () => ({ fixes: [], ...over })),
  issueBrief: vi.fn(async () => ({ brief: null })),
  allowProbes: vi.fn(async () => ({})),
  allowSelfTests: vi.fn(async () => ({})),
});

const fix = {
  id: "f1", issue_id: "t1", summary: "Page the \u202elist", state: "passed", edits: [], files: [], branch: null, base_commit: null, commit: null,
  diff: "+++ b/web/src/list.ts\n+one", diff_sha256: "print-1", tests: null, rollout: null, error: null, created_at: null,
};

/** Every form whose click gives a scope, the roll-out of a fix and the cards of prepared changes: how it is drawn, what it says, its click and the call. */
const FORMS: [string, () => { ui: ReactElement; words: string; click: (r: ShadowRoot) => void; call: ReturnType<typeof vi.fn>; with: unknown[] }][] = [
  ["Akten scope", () => {
    const api = { projectMandates: vi.fn(async () => ({ mandates: [] })), giveAktenScope: vi.fn(async () => ({})) };
    return {
      ui: <AktenScopeCard api={api as unknown as ApiClient} ablageId="a1" ablageTitle="Homelab" onError={noop} />,
      words: "Not covered: deleting",
      click: (r) => {
        fill(r, "input[type=number]", "7");
        fireEvent.click(button(r, "Give the Akten scope"));
      },
      call: api.giveAktenScope,
      with: ["a1", { days: 7, text: "" }],
    };
  }],
  ["mandate of an order", () => {
    const api = { releaseProjectOrder: vi.fn(async () => ({})) };
    const node = {
      ...task,
      message: { type: "project.order", state: "awaiting_click", payload: { repo: "acme/app", branch: "topcoat/x", spec: { goal: "Page the list" } } },
    } as unknown as ProjectNode;
    return {
      ui: <MessageBlock api={api as unknown as ApiClient} node={node} onChanged={noop} onError={noop} />,
      words: "Page the list",
      click: (r) => {
        expect(r.textContent).toContain("Not covered: other branches");
        fireEvent.click(r.querySelector("input[type=checkbox]")!);
        fireEvent.click(button(r, "Release and give the mandate"));
      },
      call: api.releaseProjectOrder,
      with: ["t1", { days: 14, text: "", push: false }],
    };
  }],
  ["request of an application", () => {
    const api = { decideProjectRequest: vi.fn(async () => ({})) };
    const node = {
      ...task,
      message: { type: "project.request", from: "project", to: "research", round: 1, state: "awaiting_click", payload: { topic: "Compare servers" } },
    } as unknown as ProjectNode;
    return {
      ui: <MessageBlock api={api as unknown as ApiClient} node={node} onChanged={noop} onError={noop} />,
      words: "Compare servers",
      click: (r) => fireEvent.click(button(r, "Confirm")),
      call: api.decideProjectRequest,
      with: ["t1", true],
    };
  }],
  ["proposal of an application", () => {
    const api = { decideProjectProposal: vi.fn(async () => ({})) };
    const node = {
      ...task,
      message: { type: "research.proposal", from: "research", to: "project", round: 1, trust: "foreign", state: "awaiting_click", payload: { title: "Check backups" } },
    } as unknown as ProjectNode;
    return {
      ui: <MessageBlock api={api as unknown as ApiClient} node={node} onChanged={noop} onError={noop} />,
      words: "Check backups",
      click: (r) => fireEvent.click(button(r, "Make a task of it")),
      call: api.decideProjectProposal,
      with: ["t1", true],
    };
  }],
  ["run scope", () => {
    const send = vi.fn();
    return {
      ui: <AskAgent project="Homelab" onSend={send} />,
      words: "until this run ends",
      click: (r) => {
        fill(r, "textarea", "Tidy up");
        fireEvent.click(button(r, "Send to the agent"));
      },
      call: send,
      with: ["Tidy up"],
    };
  }],
  ["grants of the project agent", () => {
    const save = vi.fn();
    return {
      ui: <ScopeEditor scope={{ dev: { create_prototype: "free" } }} onSave={save} />,
      words: "Never allowed: pushing",
      click: (r) => {
        const row = [...r.querySelectorAll("select")].filter((s) => s.value === "free");
        expect(row).toHaveLength(1);
        fireEvent.change(row[0]!, { target: { value: "confirm" } });
        fireEvent.click(button(r, "Save grants"));
      },
      call: save,
      with: [{ dev: { create_prototype: "confirm" } }],
    };
  }],
  ["workshop scope", () => {
    const large = { id: "lt", number: "3", title: "T", branch: "topcoat/v-3", state: "blocked", scope: null, scope_text: { en: "Not covered: merge" } };
    const sub = { id: "s1", number: "3.1", title: "S", layer: "web", state: "waiting", next: "", goal: "", files: [], new_files: [], accept: [], result: null, depends_on: [] };
    const api = {
      largeTask: vi.fn(async () => ({ large_task: large, subtasks: [sub], rollout: { ready: false } })),
      giveWorkshopScope: vi.fn(async () => ({})),
    };
    return {
      ui: <SubtaskView api={api as unknown as ApiClient} nodeId="lt" isAdmin />,
      words: "Not covered: merge",
      click: (r) => fireEvent.click(button(r, "Give the workshop scope")),
      call: api.giveWorkshopScope,
      with: ["lt", "en"],
    };
  }],
  ["tries of an issue", () => {
    const api = issue({ probe_scope: { en: "Tries, never a push" } });
    return {
      ui: <IssuePanel api={api as unknown as ApiClient} task={task} isAdmin onChanged={noop} onError={noop} />,
      words: "Tries, never a push",
      click: (r) => fireEvent.click(button(r, "Allow tries")),
      call: api.allowProbes,
      with: ["t1", "en"],
    };
  }],
  ["self-tests of an issue", () => {
    const api = issue({ selftest: { repo: "acme/app", branch: "topcoat/i", days: 7, mandate: null } });
    return {
      ui: <IssuePanel api={api as unknown as ApiClient} task={task} isAdmin onChanged={noop} onError={noop} />,
      words: "no push, no merge",
      click: (r) => fireEvent.click(button(r, "Test drafts automatically")),
      call: api.allowSelfTests,
      with: ["t1"],
    };
  }],
  ["roll-out of a fix in its issue", () => {
    const api = { ...issue({ fixes: [fix] }), rolloutFix: vi.fn(async () => ({})) };
    return {
      ui: <IssuePanel api={api as unknown as ApiClient} task={task} isAdmin onChanged={noop} onError={noop} />,
      words: "Page the [U+202E]list",
      click: (r) => fireEvent.click(button(r, i18n.t("issues.rolloutButton"))),
      call: api.rolloutFix,
      with: ["f1", "print-1"],
    };
  }],
  ["roll-out of a fix on Home", () => {
    const api = { rolloutFix: vi.fn(async () => ({})) };
    return {
      ui: <WaitingCard api={api as unknown as ApiClient} item={{ kind: "fix", fix } as never} onOpen={noop} onDecided={noop} onError={noop} />,
      words: "Page the [U+202E]list",
      click: (r) => fireEvent.click(button(r, i18n.t("home.fix.rollout"))),
      call: api.rolloutFix,
      with: ["f1", "print-1"],
    };
  }],
  ["change set", () => {
    const api = { applyProjectChangeSet: vi.fn(async () => ({})) };
    const line = (index: number) => ({ index, op: "create_node", target: null, lines: [], ref: null });
    const set = {
      id: "c1", status: "pending", title: "Plan", summary: "Two entries", result: null, dependants: {},
      operations: [{ op: "create_node", kind: "task", title: "First" }, { op: "create_node", kind: "task", title: "Second", body: "The whole text" }],
      preview: [line(0), line(1)],
    } as unknown as ProjectChangeSet;
    return {
      ui: <ChangeSetCard api={api as unknown as ApiClient} set={set} onDecided={noop} onError={noop} />,
      words: "The whole text",
      click: (r) => {
        fireEvent.click(r.querySelector("input[type=checkbox]")!);
        fireEvent.click(button(r, i18n.t("project.applySelected")));
      },
      call: api.applyProjectChangeSet,
      with: ["c1", [1]],
    };
  }],
  ["single change", () => {
    const api = { applyProjectChangeSet: vi.fn(async () => ({ id: "c2", operations: [], preview: [], status: "applied" })) };
    const change = {
      id: "c2", capability: "project.node.create", input: {}, status: "pending", result: null,
      preview: { target: "Topcoat", fields: { title: "New entry", body: "What it says" } },
    } as unknown as ProjectChange;
    return {
      ui: <SingleChanges api={api as unknown as ApiClient} changes={[change]} onDecided={noop} onError={noop} />,
      words: "What it says",
      click: (r) => fireEvent.click(button(r, i18n.t("changes.apply"))),
      call: api.applyProjectChangeSet,
      with: ["c2"],
    };
  }],
];

describe("the forms and cards that wait for a click are drawn in the trusted surface (D113)", () => {
  beforeEach(async () => {
    drawTrustedSurfacesInPlace(false);
    await i18n.changeLanguage("en");
  });
  afterEach(() => drawTrustedSurfacesInPlace(true));

  it.each(FORMS)("%s: its words, fields and click", async (_, make) => {
    const form = make();
    const { container } = render(<div className="dt-root">{form.ui}</div>);
    const root = await surface(container, form.words);
    // the whole form is in there: the page's own tree has none of its words
    expect(container.textContent).not.toContain(form.words);
    form.click(root);
    await waitFor(() => expect(form.call).toHaveBeenCalledWith(...form.with));
  });

  it("deletes a project whose title is typed the way the form shows it", async () => {
    const title = "Old\u202e";
    const api = {
      projectTrash: vi.fn(async () => ({ projects: [{ id: "p9", title }], nodes: [] })),
      purgeProject: vi.fn(async () => undefined),
    };
    const { container, findByRole } = render(
      <TrashPage api={api as unknown as ApiClient} projects={[]} tick={0} onChanged={noop} onError={noop} />,
    );
    fireEvent.click(await findByRole("button", { name: /^Delete for good: Old/ }));
    const root = await surface(container, "Old[U+202E]");
    fill(root, "input", "Old[U+202E]");
    fireEvent.click(button(root, i18n.t("project.deleteForGood")));
    await waitFor(() => expect(api.purgeProject).toHaveBeenCalledWith("p9", title, "keep_timeline"));
  });

  it("starts the form anew for another entry of the trash: what was typed or chosen does not count there", async () => {
    const api = {
      projectTrash: vi.fn(async () => ({ projects: [{ id: "p1", title: "Old" }, { id: "p2", title: "Old" }], nodes: [] })),
      purgeProject: vi.fn(async () => undefined),
    };
    const { container, findAllByRole } = render(
      <TrashPage api={api as unknown as ApiClient} projects={[]} tick={0} onChanged={noop} onError={noop} />,
    );
    const [first, second] = await findAllByRole("button", { name: /^Delete for good: Old/ });
    fireEvent.click(first!);
    let root = await surface(container, "Old");
    fill(root, "input", "Old");
    fireEvent.click(within(root as unknown as HTMLElement).getByLabelText(i18n.t("project.purgeAll")));
    fireEvent.click(second!);
    root = await surface(container, "Old");
    expect(button(root, i18n.t("project.deleteForGood")).disabled).toBe(true);
    fill(root, "input", "Old");
    fireEvent.click(button(root, i18n.t("project.deleteForGood")));
    await waitFor(() => expect(api.purgeProject).toHaveBeenCalledWith("p2", "Old", "keep_timeline"));
  });

  it("deletes for good only after the title is typed into the form in the surface", async () => {
    const api = {
      projectTrash: vi.fn(async () => ({ projects: [{ id: "p9", title: "Old" }], nodes: [] })),
      purgeProject: vi.fn(async () => undefined),
    };
    const { container, findByRole } = render(
      <TrashPage api={api as unknown as ApiClient} projects={[]} tick={0} onChanged={noop} onError={noop} />,
    );
    fireEvent.click(await findByRole("button", { name: `${i18n.t("project.deleteForGood")}: Old` }));
    const root = await surface(container, i18n.t("project.purgeConfirm", { title: "Old" }));
    expect(button(root, i18n.t("project.deleteForGood")).disabled).toBe(true);
    fill(root, "input", "Old");
    fireEvent.click(within(root as unknown as HTMLElement).getByLabelText(i18n.t("project.purgeAll")));
    fireEvent.click(button(root, i18n.t("project.deleteForGood")));
    await waitFor(() => expect(api.purgeProject).toHaveBeenCalledWith("p9", "Old", "remove_everything"));
  });
});
