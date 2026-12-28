import { act, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type ApiClient } from "../api/client";
import i18n from "../i18n";
import { fakeApi, node, project } from "../test/projectFixtures";
import { ProjectPage } from "./ProjectPage";
import { storeShowDone } from "./done";
import { draftOf, patchOf, rebase, useNodeDraft } from "./nodeDraft";
import type { ProjectNode } from "./types";

const TASK = node({ id: "t1", title: "Plan", number: "1", body: "old text", revision: 1 });

afterEach(() => {
  vi.restoreAllMocks();
});
beforeEach(async () => {
  await i18n.changeLanguage("en");
});

/** A page over a hub that holds `stored`: what a call writes is what the next read gives. */
async function openEntry(first: ProjectNode = TASK) {
  const hub = { stored: first };
  const api = fakeApi({ project: project(), nodes: [first] });
  const read = await api.projectProject();
  const change = (over: Partial<ProjectNode>) => {
    hub.stored = { ...hub.stored, ...over, revision: hub.stored.revision + 1 };
    return hub.stored;
  };
  api.projectProject.mockImplementation(async () => ({ ...read, nodes: [hub.stored] }));
  api.updateProjectNode.mockImplementation(async (_id, { revision, ...body }) => {
    if (revision !== hub.stored.revision) throw new ApiError(409, "conflict", "stale");
    return change(body as Partial<ProjectNode>);
  });
  render(<ProjectPage api={api as unknown as ApiClient} />);
  fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(first.title) }));
  await screen.findByLabelText("Text");
  return { api, change };
}

const text = () => screen.getByLabelText("Text") as HTMLTextAreaElement;
const title = () => screen.getByLabelText("Title", { selector: ".project-side input" }) as HTMLInputElement;
const status = () => screen.getByLabelText("Status") as HTMLSelectElement;
const type = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });
const press = (name: string) => fireEvent.click(within(screen.getByRole("complementary", { name: "Details" })).getByRole("button", { name }));

describe("what is typed in an open entry", () => {
  it("stays when the status changes, and is saved after that with the new revision", async () => {
    const { api } = await openEntry();
    type(text(), "typed text");
    type(status(), "in_progress");
    await waitFor(() => expect(status().value).toBe("in_progress"));
    expect(text().value).toBe("typed text");
    expect(screen.queryByText(/was changed in the meantime/)).toBeNull();
    press("Save");
    await screen.findByText("Saved.");
    expect(api.updateProjectNode).toHaveBeenLastCalledWith("t1", { revision: 2, body: "typed text" });
    await waitFor(() => expect(text().value).toBe("typed text"));
  });

  it("stays when the entry is moved", async () => {
    const { api, change } = await openEntry();
    api.moveProjectNode.mockImplementation(async () => change({ number: "1" }));
    type(text(), "typed text");
    press("Move");
    await screen.findByText("Moved. The number stays.");
    expect(text().value).toBe("typed text");
  });

  it("stays after a save that came too late, and says which field was changed twice", async () => {
    const { api, change } = await openEntry();
    type(text(), "typed text");
    change({ title: "New title", body: "text from elsewhere" });
    press("Save");
    await screen.findByText(/This changed meanwhile/);
    expect((await screen.findByText(/in fields you edited here: Text\./)).getAttribute("role")).toBe("status");
    expect(text().value).toBe("typed text");
    // a field nobody typed in shows the newer version, and is not sent back
    expect(title().value).toBe("New title");
    press("Save");
    await screen.findByText("Saved.");
    expect(api.updateProjectNode).toHaveBeenLastCalledWith("t1", { revision: 2, body: "typed text" });
    await waitFor(() => expect(screen.queryByText(/in fields you edited here/)).toBeNull());
  });

  it("gives way to the newer version only on a click, and only where both changed", async () => {
    const { change } = await openEntry();
    type(text(), "typed text");
    type(title(), "Typed title");
    change({ body: "text from elsewhere" });
    press("Save");
    await screen.findByText(/in fields you edited here: Text\./);
    press("Take the newer version");
    expect(document.activeElement?.textContent).toBe("Save"); // the pressed button is gone
    expect(text().value).toBe("text from elsewhere");
    expect(title().value).toBe("Typed title");
    expect(screen.queryByText(/in fields you edited here/)).toBeNull();
  });
});

describe("the draft of an entry", () => {
  const open = () =>
    renderHook(({ entry }) => useNodeDraft(entry, "UTC"), { initialProps: { entry: TASK } });

  it("counts no clash when the page read the saved entry before the save's own answer came", () => {
    const { result, rerender } = open();
    act(() => result.current.set("body", "sent"));
    const { markSaved } = result.current;
    act(() => result.current.set("body", "sent and more"));
    rerender({ entry: { ...TASK, body: "sent", revision: 2 } });
    act(() => markSaved());
    expect(result.current.clashes).toEqual([]);
    // a change from elsewhere after that is one
    rerender({ entry: { ...TASK, body: "theirs", revision: 3 } });
    expect(result.current.clashes).toEqual(["body"]);
    expect(result.current.draft.body).toBe("sent and more");
    // and none any more once the field says the same
    act(() => result.current.set("body", "theirs"));
    expect(result.current.clashes).toEqual([]);
  });

  it("ignores an older entry that arrives late", () => {
    const { result, rerender } = open();
    rerender({ entry: { ...TASK, body: "new", revision: 3 } });
    rerender({ entry: { ...TASK, body: "older", revision: 2 } });
    expect(result.current.draft.body).toBe("new");
  });
});

describe('the status "Done" of a repeating task', () => {
  const RULE = { every: 1, unit: "week", mode: "after", tz: "UTC" } as const;

  it('does the same as "Mark done", and keeps what was typed', async () => {
    const { api, change } = await openEntry({ ...TASK, repeat_rule: RULE });
    api.completeProjectNode.mockImplementation(async () => ({
      ...change({ due_at: "2026-11-06T16:00:00Z" }),
      reopened: true,
    }));
    type(text(), "typed text");
    type(status(), "done");
    const said = await screen.findByText(/the next one is due/);
    expect(said.closest(".project-actions")).not.toBeNull(); // beside Save, in the panel
    expect(api.completeProjectNode).toHaveBeenCalledWith("t1", 1);
    expect(api.updateProjectNode).not.toHaveBeenCalled();
    expect(text().value).toBe("typed text");
  });

  it("sets an archived one to done only, which the hub does not bring back", async () => {
    storeShowDone(true); // an archived task is listed only then
    const { api } = await openEntry({ ...TASK, status: "dropped", repeat_rule: RULE });
    type(status(), "done");
    await waitFor(() => expect(api.updateProjectNode).toHaveBeenCalledWith("t1", { revision: 1, status: "done" }));
    expect(api.completeProjectNode).not.toHaveBeenCalled();
  });

  it("does it on the board too", async () => {
    const { api } = await openEntry({ ...TASK, repeat_rule: RULE });
    fireEvent.click(screen.getByRole("button", { name: "Board" }));
    fireEvent.click(await screen.findByRole("button", { name: "Move Topcoat 1 to" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Done" }));
    await waitFor(() => expect(api.completeProjectNode).toHaveBeenCalledWith("t1", 1));
    expect(api.updateProjectNode).not.toHaveBeenCalled();
  });
});

describe("rebase", () => {
  const was = draftOf(TASK, "UTC");

  it("takes what a save sent as stored, also where the hub wrote it differently", () => {
    const typed = { ...was, title: " Plan B ", body: "typed" };
    const now = draftOf({ ...TASK, title: "Plan B", body: "typed" }, "UTC");
    expect(rebase(typed, was, now, typed)).toEqual({ draft: now, clashes: [] });
  });

  it("keeps what was typed while the save was on its way", () => {
    const sent = { ...was, body: "sent" };
    const now = draftOf({ ...TASK, body: "sent" }, "UTC");
    expect(rebase({ ...was, body: "sent and more" }, was, now, sent)).toEqual({
      draft: { ...now, body: "sent and more" },
      clashes: [],
    });
  });

  it("names a field typed in during the save and changed elsewhere in the same moment", () => {
    const sent = { ...was, body: "sent" };
    const now = draftOf({ ...TASK, title: "Theirs", body: "sent" }, "UTC");
    const typed = { ...sent, title: "Mine" };
    expect(rebase(typed, was, now, sent)).toEqual({ draft: typed, clashes: ["title"] });
  });

  it("keeps the chosen place through a save, which does not send it", () => {
    const typed = { ...was, body: "sent", parent: "other" };
    const now = draftOf({ ...TASK, body: "sent" }, "UTC");
    expect(rebase(typed, was, now, typed)).toEqual({ draft: { ...now, parent: "other" }, clashes: [] });
  });

  it("never sends where the entry should move", () => {
    expect(patchOf({ ...was, parent: "other" }, TASK, "UTC")).toEqual({});
  });
});
