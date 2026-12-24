// What starts an issue program shows on the Projects page only for an administrator: a task's own
// start and its next iteration, the check of the open issues, and the tasks a batch takes along.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { askConfirm } from "../components/askConfirm";
import i18n from "../i18n";
import { fakeApi, node, project } from "../test/projectFixtures";
import { ProjectPage } from "./ProjectPage";

vi.mock("../components/askConfirm", () => ({ askConfirm: vi.fn() }));

const topic = node({ id: "i", title: "Issues", number: "1", kind: "topic", status: null });
const search = node({
  id: "t1",
  title: "Search",
  number: "2",
  run: { application: "dev", program: "issue_investigate", result: ["Diagnose"] },
});
const survey = node({
  id: "t2",
  title: "Survey",
  number: "3",
  run: { application: "research", result: ["A"] },
});

function open(isAdmin: boolean, nodeId?: string, nodes = [topic, search, survey]) {
  const api = {
    ...fakeApi({ project: project(), nodes }),
    projectIterations: vi.fn().mockResolvedValue({
      iterations: [
        { id: "r1", number: "2.1", iteration: 1, based_on: null, feedback: null, theme: false, created_at: null },
      ],
      requirements: [],
      iterating: false,
    }),
    createProjectBatch: vi.fn().mockResolvedValue({ status: "active" }),
  };
  render(<ProjectPage api={api as unknown as ApiClient} project="p1" node={nodeId} isAdmin={isAdmin} />);
  return api;
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
  vi.mocked(askConfirm).mockReset().mockResolvedValue(true);
});

describe.each([true, false])("issue programs, administrator: %s", (isAdmin) => {
  const shown = (name: string) => screen.queryByRole("button", { name }) !== null;

  it("a task's own start and its next iteration", async () => {
    open(isAdmin, "t1");
    const side = await screen.findByRole("complementary", { name: "Details" });
    await within(side).findByText("v1");
    expect(shown("Start")).toBe(isAdmin);
    expect(shown("Start next iteration")).toBe(isAdmin);
  });

  it("any other task keeps both", async () => {
    open(isAdmin, "t2");
    expect(await screen.findByRole("button", { name: "Start next iteration" })).toBeTruthy();
    expect(shown("Start")).toBe(true);
  });

  it("the check of the open issues", async () => {
    open(isAdmin, "i");
    await screen.findByRole("complementary", { name: "Details" });
    expect(shown("Check open issues")).toBe(isAdmin);
  });

  it("a batch takes the tasks this person can start", async () => {
    const api = open(isAdmin);
    fireEvent.click(await screen.findByRole("button", { name: "Case actions" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Approve batch" }));
    await waitFor(() => expect(api.createProjectBatch).toHaveBeenCalled());
    const ids = isAdmin ? ["t1", "t2"] : ["t2"];
    expect(api.createProjectBatch).toHaveBeenCalledWith("p1", { node_ids: ids, max_runs: ids.length });
  });

  it("a case with nothing but such tasks offers a batch to an administrator only", async () => {
    open(isAdmin, undefined, [search]);
    fireEvent.click(await screen.findByRole("button", { name: "Case actions" }));
    await screen.findByRole("menu");
    expect(screen.queryByRole("menuitem", { name: "Approve batch" }) !== null).toBe(isAdmin);
  });
});
