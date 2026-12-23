import { fireEvent, render, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import i18n from "../i18n";
import { AktenScopeCard } from "../project/AktenScopeCard";
import { IssuePanel } from "../project/IssuePanel";
import { MessageBlock } from "../project/MessageBlock";
import { AskAgent, ScopeEditor } from "../project/ProjectForms";
import { SubtaskView } from "../project/SubtaskView";
import type { ProjectNode } from "../project/types";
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

/** Every form whose click gives a scope: how it is drawn, what it says, its click and the call. */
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
      message: { type: "project.order", state: "awaiting_click", payload: { repo: "acme/app", branch: "topcoat/x" } },
    } as unknown as ProjectNode;
    return {
      ui: <MessageBlock api={api as unknown as ApiClient} node={node} onChanged={noop} onError={noop} />,
      words: "Not covered: other branches",
      click: (r) => {
        fireEvent.click(r.querySelector("input[type=checkbox]")!);
        fireEvent.click(button(r, "Release and give the mandate"));
      },
      call: api.releaseProjectOrder,
      with: ["t1", { days: 14, text: "", push: false }],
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
      ui: <SubtaskView api={api as unknown as ApiClient} nodeId="lt" />,
      words: "Not covered: merge",
      click: (r) => fireEvent.click(button(r, "Give the workshop scope")),
      call: api.giveWorkshopScope,
      with: ["lt", "en"],
    };
  }],
  ["tries of an issue", () => {
    const api = issue({ probe_scope: "Tries, never a push" });
    return {
      ui: <IssuePanel api={api as unknown as ApiClient} task={task} onChanged={noop} onError={noop} />,
      words: "Tries, never a push",
      click: (r) => fireEvent.click(button(r, "Allow tries")),
      call: api.allowProbes,
      with: ["t1"],
    };
  }],
  ["self-tests of an issue", () => {
    const api = issue({ selftest: { repo: "acme/app", branch: "topcoat/i", days: 7, mandate: null } });
    return {
      ui: <IssuePanel api={api as unknown as ApiClient} task={task} onChanged={noop} onError={noop} />,
      words: "no push, no merge",
      click: (r) => fireEvent.click(button(r, "Test drafts automatically")),
      call: api.allowSelfTests,
      with: ["t1"],
    };
  }],
];

describe("the forms that give a scope are drawn in the trusted surface (D113)", () => {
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
});
