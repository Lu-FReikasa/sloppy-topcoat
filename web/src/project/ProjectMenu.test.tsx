import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import i18n from "../i18n";
import { installEscape } from "../desktop/client";
import { fakeApi, node, project } from "../test/projectFixtures";
import { menuFocus, ProjectMenu } from "./ProjectMenu";
import { ProjectPage } from "./ProjectPage";

describe("menuFocus", () => {
  it("moves with the arrows, wraps around and jumps to the ends", () => {
    const count = 3;
    const last = count - 1;
    expect(menuFocus(0, "ArrowDown", count)).toBe(1);
    expect(menuFocus(last, "ArrowDown", count)).toBe(0);
    expect(menuFocus(0, "ArrowUp", count)).toBe(last);
    expect(menuFocus(-1, "ArrowUp", count)).toBe(last);
    expect(menuFocus(1, "Home", count)).toBe(0);
    expect(menuFocus(0, "End", count)).toBe(last);
    expect(menuFocus(0, "a", count)).toBeNull();
    expect(menuFocus(0, "ArrowDown", 0)).toBeNull();
  });
});

describe("ProjectMenu", () => {
  const items = () => [
    { key: "a", label: "First", onSelect: vi.fn() },
    { key: "b", label: "Second", onSelect: vi.fn(), checked: true },
    { key: "c", label: "Third", onSelect: vi.fn() },
  ];

  it("opens on the first entry, walks with the keys and runs the picked one", () => {
    const list = items();
    render(<ProjectMenu label="Actions" items={list} />);
    const button = screen.getByRole("button", { name: "Actions" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const menu = screen.getByRole("menu", { name: "Actions" });
    expect(document.activeElement).toBe(within(menu).getByText("First"));
    expect(
      within(menu)
        .getByRole("menuitemcheckbox", { name: "Second" })
        .getAttribute("aria-checked"),
    ).toBe("true");
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(within(menu).getByText("Third"));
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    fireEvent.click(document.activeElement!);
    expect(list[0]!.onSelect).toHaveBeenCalledOnce();
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("closes on Escape, gives the focus back and keeps Escape from the desktop", () => {
    render(<ProjectMenu label="Actions" items={items()} />);
    const seen: boolean[] = [];
    const desktop = (e: KeyboardEvent) => seen.push(e.defaultPrevented);
    window.addEventListener("keydown", desktop);
    const button = screen.getByRole("button", { name: "Actions" });
    fireEvent.click(button);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    window.removeEventListener("keydown", desktop);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
    // the desktop minimises a window on an Escape nobody took (Desktop.tsx); this one was taken
    expect(seen.every((prevented) => prevented)).toBe(true);
  });

  it("closes on the overlay's Esc instead of hiding the overlay", () => {
    // the desktop client takes Esc while its overlay is up and hands it to the page (client.ts)
    const client = window as unknown as {
      topcoatClient?: {
        config?: object;
        escape?: () => void;
        leave?: () => void;
      };
    };
    const leave = vi.fn();
    client.topcoatClient = { config: { key: "ctrl+alt+Space" }, leave };
    const stop = installEscape();
    render(<ProjectMenu label="Actions" items={items()} />);
    const button = screen.getByRole("button", { name: "Actions" });
    fireEvent.click(button);
    act(() => client.topcoatClient!.escape!());
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
    expect(leave).not.toHaveBeenCalled();
    // with the menu closed, the next Esc is the overlay's again
    act(() => client.topcoatClient!.escape!());
    expect(leave).toHaveBeenCalledOnce();
    stop();
    delete client.topcoatClient;
  });

  it("closes on a click outside", () => {
    render(
      <div>
        <p>elsewhere</p>
        <ProjectMenu label="Actions" items={items()} />
      </div>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Actions" }));
    fireEvent.mouseDown(screen.getByText("elsewhere"));
    expect(screen.queryByRole("menu")).toBeNull();
  });
});

describe("the open node as a side panel (#179)", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("opens the node in place of the list, and Back or Escape bring the list again", async () => {
    const task = node({ id: "t1", title: "Plan", number: "1" });
    const next = node({ id: "t2", title: "Check", number: "2" });
    const api = fakeApi({ project: project(), nodes: [task, next] });
    render(<ProjectPage api={api as unknown as ApiClient} />);
    // the name patterns match a row's accessible name, which holds more than the title
    // ("1 ▸ Plan Task" matches /Plan/, "Topcoat Active" matches /Topcoat/)
    fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Plan/ }));
    const side = await screen.findByRole("complementary", { name: "Details" });
    const tree = screen.getByRole("region", { name: "Tree" });
    expect(within(side).getByRole("heading", { name: /Plan/ })).toBeTruthy();
    expect(tree.contains(side)).toBe(false);
    // the style sheet hides the tree and the Akten by this class
    expect(side.closest(".project")?.classList.contains("has-side")).toBe(true);
    fireEvent.click(within(side).getByRole("button", { name: "Next entry" }));
    expect(within(side).getByRole("heading", { name: /Check/ })).toBeTruthy();
    fireEvent.click(within(side).getByRole("button", { name: "Previous entry" }));
    // Escape in a field stays with the field
    fireEvent.keyDown(within(side).getByLabelText("Title"), { key: "Escape" });
    expect(screen.getByRole("complementary", { name: "Details" })).toBeTruthy();
    fireEvent.keyDown(side, { key: "Escape" });
    expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
    // the focus goes back to the node's row, not to the page
    expect((document.activeElement as HTMLElement).dataset.nodeId).toBe("t1");
    fireEvent.click(screen.getByRole("button", { name: /Plan/ }));
    fireEvent.click(await screen.findByRole("button", { name: "‹ Topcoat" }));
    expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
  });

  const openPlan = async (nodes = [node({ id: "t1", title: "Plan", number: "1" }), node({ id: "t2", title: "Check", number: "2" })]) => {
    const api = fakeApi({ project: project(), nodes });
    const page = render(<ProjectPage api={api as unknown as ApiClient} />);
    fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Plan/ }));
    return { api, page, side: await screen.findByRole("complementary", { name: "Details" }) };
  };

  it("asks before it drops what was typed, whichever way the entry is left", async () => {
    const { side } = await openPlan();
    const title = () => within(side).getByLabelText("Title") as HTMLInputElement;
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.change(title(), { target: { value: "Plan the move" } });
    const ways = [
      () => fireEvent.click(within(side).getByRole("button", { name: "‹ Topcoat" })),
      () => fireEvent.click(within(side).getByRole("button", { name: "Next entry" })),
      () => fireEvent.keyDown(side, { key: "Escape" }),
    ];
    for (const [i, go] of ways.entries()) {
      go();
      await waitFor(() => expect(ask).toHaveBeenCalledTimes(i + 1));
      expect(title().value).toBe("Plan the move");
    }
    ask.mockReturnValue(true);
    fireEvent.click(within(side).getByRole("button", { name: "Next entry" }));
    await waitFor(() => expect(title().value).toBe("Check"));
    // nothing typed there: no question
    ask.mockClear();
    fireEvent.click(within(side).getByRole("button", { name: "‹ Topcoat" }));
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull());
    expect(ask).not.toHaveBeenCalled();
  });

  it("takes Escape in a field to the entry first, and before the desktop overlay does", async () => {
    const { side } = await openPlan();
    const title = within(side).getByLabelText("Title");
    title.focus();
    fireEvent.keyDown(title, { key: "Escape" });
    expect(document.activeElement).toBe(side);
    expect(side.getAttribute("data-esc-first")).toBe("focus");
  });

  it("drops the second click of the double click that opened the entry", async () => {
    const { api, side } = await openPlan();
    fireEvent.click(within(side).getByRole("button", { name: "‹ Topcoat" }));
    const at = { detail: 1, clientX: 300, clientY: 200 };
    fireEvent.click(await screen.findByRole("button", { name: /Plan/ }), at);
    const again = await screen.findByRole("complementary", { name: "Details" });
    const done = within(again).getByRole("button", { name: "Mark done" });
    fireEvent.click(done, at);
    expect(api.completeProjectNode).not.toHaveBeenCalled();
    // a click somewhere else is meant
    fireEvent.click(done, { ...at, clientX: 40 });
    expect(api.completeProjectNode).toHaveBeenCalledTimes(1);
  });

  it("keeps the way to the next entry when this one is marked done", async () => {
    const plan = node({ id: "t1", title: "Plan", number: "1" });
    const check = node({ id: "t2", title: "Check", number: "2" });
    const { api, side } = await openPlan([plan, check]);
    api.projectProject.mockResolvedValue({
      project: project(), nodes: [{ ...plan, status: "done", revision: 2 }, check],
    });
    const done = within(side).getByRole("button", { name: "Mark done" });
    done.focus();
    fireEvent.click(done);
    await waitFor(() => expect((within(side).getByLabelText("Status") as HTMLSelectElement).value).toBe("done"));
    // the button is gone, and Escape still goes back (the focus moves in an effect after the paint)
    await waitFor(() => expect(document.activeElement).toBe(side));
    fireEvent.click(within(side).getByRole("button", { name: "Next entry" }));
    expect(await within(side).findByRole("heading", { name: /Check/ })).toBeTruthy();
  });

  it("gives the focus to the tree when the open node goes to the trash", async () => {
    const task = node({ id: "t1", title: "Plan", number: "1" });
    const api = fakeApi({ project: project(), nodes: [task] });
    render(<ProjectPage api={api as unknown as ApiClient} />);
    fireEvent.click(await screen.findByRole("button", { name: /Topcoat/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Plan/ }));
    const side = await screen.findByRole("complementary", { name: "Details" });
    fireEvent.click(
      within(side).getByRole("button", { name: "Move to trash" }),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("complementary", { name: "Details" }),
      ).toBeNull(),
    );
    // the button that had the focus is gone; the focus must not fall back to the page's body
    // (the fake hub still lists the node, so its row takes it; on the hub the tree does)
    // the focus moves in an effect after the panel is gone: under load that can be a tick later
    const tree = screen.getByRole("region", { name: "Tree" });
    await waitFor(() =>
      expect(tree.contains(document.activeElement)).toBe(true),
    );
  });
});
