// The person's switch for the planning functions of the Akten page, the list as the default view and
// the system's project for what is not assigned yet.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import i18n from "../i18n";
import { fakeApi, node, project } from "../test/projectFixtures";
import { ablagen, nodeRef, projectName } from "./ablagen";
import { searchFilter } from "./FilterBar";
import { ProjectPage } from "./ProjectPage";

const as = (api: ReturnType<typeof fakeApi>) => api as unknown as ApiClient;
const TASK = node({
  id: "t1",
  title: "Write plan",
  start_at: "2026-10-01T08:00:00Z",
  due_at: "2026-10-30T16:00:00Z",
  estimate_minutes: 45,
});
const view = (type: string) => ({
  id: "v1",
  project_id: null,
  title: "Mine",
  type,
  filter: "",
  sort: "",
  config: { wip: { todo: 0.5 } },
  favorite: false,
  position: 1,
});

async function openProject(planning: boolean, type = "board") {
  const api = fakeApi({ project: project(), nodes: [TASK] });
  api.projectViews.mockResolvedValue({ views: [view(type)] } as never);
  render(<ProjectPage api={as(api)} planning={planning} />);
  fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
  await screen.findByRole("heading", { name: "Topcoat", level: 2 });
  return api;
}

/** The title in the open entry's panel (the "new entry" form has one too). */
const titleField = async () =>
  within(
    await screen.findByRole("complementary", { name: "Details" }),
  ).getByRole("textbox", { name: "Title" });

const pickView = () => {
  fireEvent.click(screen.getByRole("button", { name: /^View/ }));
  fireEvent.change(screen.getByLabelText("Saved views"), {
    target: { value: "v1" },
  });
};

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

describe("the planning switch", () => {
  it("is off without a choice: no calendar, Gantt, templates, start, estimate or reminders", async () => {
    await openProject(false);
    for (const name of ["Calendar", "Gantt", "Templates"])
      expect(screen.queryByRole("button", { name })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Case actions" }));
    expect(screen.queryByText("Save as template")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Write plan/ }));
    expect(await screen.findByLabelText("Due")).toBeTruthy();
    for (const label of ["Start", "End", "Estimate (minutes)"])
      expect(screen.queryByLabelText(label)).toBeNull();
    expect(screen.queryByRole("group", { name: "Reminders" })).toBeNull();
  });

  it("leaves the hidden values of a task alone when it is saved", async () => {
    const api = await openProject(false);
    fireEvent.click(screen.getByRole("button", { name: /Write plan/ }));
    fireEvent.change(await titleField(), {
      target: { value: "Write the plan" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.updateProjectNode).toHaveBeenCalledWith("t1", {
        revision: 1,
        title: "Write the plan",
      }),
    );
  });

  it("opens a saved calendar as a list", async () => {
    await openProject(false, "calendar");
    pickView();
    expect(
      screen.getByRole("button", { name: "List" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(screen.getByRole("list", { name: "Tree" })).toBeTruthy();
  });

  it("uses no column limit of a saved board, and keeps it when the view is saved again", async () => {
    const api = await openProject(false);
    pickView();
    expect(screen.getByRole("region", { name: "To do" })).toBeTruthy();
    expect(screen.queryByText("over the limit")).toBeNull();
    expect(screen.queryByLabelText("To do: Column limit")).toBeNull();
    fireEvent.change(screen.getByLabelText("Name of the view"), {
      target: { value: "Again" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save this view" }));
    await waitFor(() =>
      expect(api.createProjectView).toHaveBeenCalledWith(
        expect.objectContaining({ config: { wip: { todo: 0.5 } } }),
      ),
    );
  });

  it("is kept on the hub, shows at once and goes back when the hub refuses it", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    render(<ProjectPage api={as(api)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    const box = screen.getByLabelText<HTMLInputElement>("Planning");
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    expect(api.putUiPrefs).toHaveBeenCalledWith({ planning: true });
    expect(screen.getByRole("button", { name: "Templates" })).toBeTruthy();
    api.putUiPrefs.mockRejectedValueOnce(new Error("no"));
    await act(async () => {
      fireEvent.click(box);
    });
    expect(box.checked).toBe(true);
    expect(screen.getByRole("button", { name: "Templates" })).toBeTruthy();
  });

  it("follows the choice made in another window", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    const { rerender } = render(<ProjectPage api={as(api)} />);
    await screen.findByRole("button", { name: /Topcoat/ });
    rerender(<ProjectPage api={as(api)} planning />);
    expect(screen.getByRole("button", { name: "Templates" })).toBeTruthy();
  });

  it("still offers to switch off a daily list that is on", async () => {
    const api = fakeApi({ project: project(), nodes: [] });
    api.projectNotificationSettings.mockResolvedValue({
      quiet_start: null,
      quiet_end: null,
      digest_hour: 8,
    } as never);
    render(<ProjectPage api={as(api)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    expect(
      await screen.findByLabelText("Daily list of overdue tasks at"),
    ).toBeTruthy();
  });
});

describe("the search box", () => {
  it("looks for plain words and leaves a filter as it is", () => {
    expect(searchFilter(' paging "now" ')).toBe('q like "*paging now*"');
    expect(searchFilter("2.1")).toBe('q = "2.1"');
    for (const filter of ["status = todo", "q like *login*", "labels in (urgent)", ""])
      expect(searchFilter(filter)).toBe(filter);
  });
});

describe("the views of an Akte", () => {
  it("opens every Akte as a list, also after a board", async () => {
    await openProject(false);
    fireEvent.click(screen.getByRole("button", { name: "Board" }));
    expect(screen.getByRole("region", { name: "To do" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /:\s*Topcoat$/ }));
    expect(screen.queryByRole("region", { name: "To do" })).toBeNull();
    expect(screen.getByRole("list", { name: "Tree" })).toBeTruthy();
  });

  it("opens as a list when a link leads to another Akte while a board shows", async () => {
    const api = fakeApi({ project: project(), nodes: [TASK] });
    const { rerender } = render(<ProjectPage api={as(api)} project="p1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Board" }));
    expect(screen.getByRole("region", { name: "To do" })).toBeTruthy();
    rerender(<ProjectPage api={as(api)} project="p1" node="t1" />);
    expect(await screen.findByRole("list", { name: "Tree" })).toBeTruthy();
  });

  it("brings the clicked card into sight and gives it the focus back when its panel closes", async () => {
    await openProject(false);
    const seen = vi.fn();
    Element.prototype.scrollIntoView = seen;
    fireEvent.click(screen.getByRole("button", { name: "Board" }));
    const card = screen.getByRole("button", { name: /Write plan/ });
    fireEvent.click(card);
    await titleField();
    expect(seen.mock.contexts).toContain(card.closest(".project-card"));
    fireEvent.click(screen.getByRole("button", { name: "Close the details" }));
    expect(document.activeElement).toBe(card);
  });
});

describe("the project for what nobody assigned", () => {
  const inbox = project({ id: "p9", title: "Eingang", inbox: true });
  const t = (key: string) => i18n.t(key);

  it("reads Not assigned in the list, the head and the names of its entries", async () => {
    const api = fakeApi({
      project: inbox,
      nodes: [node({ id: "n9", title: "A message", project_id: "p9", ref: "Eingang 1" })],
    });
    render(<ProjectPage api={as(api)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Not assigned" }));
    await screen.findByRole("heading", { name: "Not assigned", level: 2 });
    fireEvent.click(await screen.findByRole("button", { name: /A message/ }));
    const side = await screen.findByRole("complementary", { name: "Details" });
    expect(within(side).getByText("Not assigned 1")).toBeTruthy();
    expect(screen.queryByText(/Eingang/)).toBeNull();
  });

  it("reads Not assigned in a relation and in the trash too", async () => {
    const api = fakeApi({
      project: project(),
      nodes: [node({ id: "n1", title: "Write plan" })],
    });
    const message = node({ id: "n9", title: "A message", project_id: "p9", ref: "Eingang 1" });
    api.projectProjects.mockResolvedValue({ projects: [project(), inbox] });
    api.projectRelations.mockResolvedValue({
      relations: [
        { id: "r1", kind: "blocked_by", direction: "out", other: message, valid_from: null, valid_to: null },
      ],
    } as never);
    api.projectTrash.mockResolvedValue({
      projects: [],
      nodes: [{ ...message, project_title: "Eingang" }],
    } as never);
    render(<ProjectPage api={as(api)} />);
    fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Write plan/ }));
    expect(await screen.findByText("Not assigned 1 A message")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Trash" }));
    expect(await screen.findByText("Not assigned 1 A message")).toBeTruthy();
    expect(screen.queryByText(/Eingang/)).toBeNull();
  });

  it("is no place for a new Akte, and a person's own project keeps its name", () => {
    const own = project({ title: "Haushalt" });
    expect(ablagen([inbox, own])).toEqual([own]);
    expect(projectName(own, t)).toBe("Haushalt");
    expect(nodeRef(node({ id: "a", title: "x" }), [own], t)).toBe("Topcoat 1");
  });
});
