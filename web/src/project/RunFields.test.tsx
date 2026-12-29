import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { NodeDetail } from "./NodeDetail";
import { RunFields, fromDraft, runChanged, toDraft } from "./RunFields";
import type { ProjectNode, TaskRun } from "./types";

afterEach(cleanup);

// an API whose every call stays pending: the panels around the form load nothing
const idleApi = new Proxy(
  {},
  { get: () => () => new Promise(() => undefined) },
) as ApiClient;

const RUN: TaskRun = {
  application: "dev",
  mode: "write",
  result: ["Datei", "Befund"],
  program: "free",
  models: { judge: "small@node-amd" },
  area: "hub/src",
  files: ["a.py", "b/"],
  page: "Hub~x.md",
};

describe("the run form", () => {
  it("turns a run into texts and back without losing a key", () => {
    const draft = toDraft(RUN);
    expect(draft.result).toBe("Datei | Befund");
    expect(draft.models).toBe("judge=small@node-amd");
    expect(fromDraft(draft)).toEqual(RUN);
    expect(fromDraft(toDraft(null))).toBeNull();
    expect(runChanged(draft, RUN)).toBe(false);
  });

  it("sends a model entry the hub will refuse instead of dropping it", () => {
    const draft = {
      ...toDraft(null),
      models: "judge: small, author=big@node-amd",
    };
    expect(fromDraft(draft)?.models).toEqual({
      "judge: small": "",
      author: "big@node-amd",
    });
    expect(runChanged(draft, null)).toBe(true);
  });

  it("sends write only where a task may propose changes", () => {
    const draft = { ...toDraft(RUN), application: "research" };
    expect(fromDraft(draft)?.mode).toBeUndefined();
    expect(runChanged(draft, RUN)).toBe(true);
  });

  it("offers the write switch only for Development and the administration", () => {
    function Form() {
      const [draft, setDraft] = useState(toDraft({ application: "research" }));
      return <RunFields draft={draft} onChange={setDraft} />;
    }
    render(<Form />);
    const write = screen.getByRole("checkbox") as HTMLInputElement;
    expect(write.disabled).toBe(true);
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "dev" },
    });
    expect(write.disabled).toBe(false);
  });

  it("saves the changed run of a task with its other fields", () => {
    const onSave = vi.fn();
    const node = {
      id: "n1",
      project_id: "p1",
      number: "1",
      ref: "P 1",
      parent_id: null,
      kind: "task",
      report_kind: null,
      title: "Prüfen",
      body: "",
      status: "todo",
      depends_on: [],
      revision: 1,
      run: { application: "research", result: ["A"] },
    } as unknown as ProjectNode;
    render(
      <NodeDetail
        api={idleApi}
        node={node}
        nodes={[node]}
        projects={null}
        planning={true}
        isAdmin
        zone="UTC"
        onSave={onSave}
        onStatus={vi.fn()}
        onMove={vi.fn()}
        onAnswer={vi.fn()}
        onComplete={vi.fn()}
        onTrash={vi.fn()}
        onChanged={vi.fn()}
        onRestored={vi.fn()}
        onTyped={vi.fn()}
        onError={vi.fn()}
      />,
    );
    const form = screen.getByTestId("run-fields");
    const result = form.querySelectorAll("input")[1] as HTMLInputElement;
    expect(result.value).toBe("A");
    fireEvent.change(result, { target: { value: "A | Beleg" } });
    const save = screen
      .getAllByRole("button")
      .find((b) => ["Speichern", "Save"].includes(b.textContent ?? ""));
    fireEvent.click(save!);
    expect(onSave.mock.calls[0]?.[0]).toEqual({
      run: { application: "research", result: ["A", "Beleg"] },
    });
  });
});
