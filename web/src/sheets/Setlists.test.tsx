import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { Setlists } from "./Setlists";
import type { Setlist, SetlistItem, SheetSummary } from "./types";

const sheet = (id: string, title: string, artist = "Example Band"): SheetSummary => ({
  id,
  title,
  artist,
  instrument: "guitar",
  key: "A",
  capo: 0,
  capo_view: true,
  view_transpose: 0,
  version_note: "",
  version: 1,
  sources: 0,
  report_id: null,
  updated_at: "2026-11-20T09:00:00Z",
  created_at: "2026-11-20T09:00:00Z",
});

describe("Setlists", () => {
  it("sends quick changes one after the other, so the hub ends with the last order", async () => {
    const list = [sheet("a", "Song A"), sheet("b", "Song B"), sheet("c", "Song C")];
    const gig: Setlist = {
      id: "L1",
      name: "Gig",
      items: list.map((s) => ({ sheet_id: s.id, newest: false })),
      updated_at: null,
      created_at: null,
    };
    const answers: (() => void)[] = [];
    const sent: SetlistItem[][] = [];
    const api = {
      setlists: () => Promise.resolve({ setlists: [gig] }),
      setlistUpdate: vi.fn((_id: string, patch: { items?: SetlistItem[] }) => {
        sent.push(patch.items ?? []);
        return new Promise<Setlist>((done) => answers.push(() => done({ ...gig, items: patch.items ?? [] })));
      }),
    } as unknown as ApiClient;
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    render(<Setlists api={api} list={list} onOpen={() => undefined} onPlay={() => undefined} onPrint={() => undefined} onError={() => undefined} />);
    const items = await screen.findByTestId("setlist-items");
    const down = () => within(items).getAllByRole("button", { name: /^(Move down|Nach unten)$/ });
    fireEvent.click(down()[0]!); // a b c -> b a c
    fireEvent.click(down()[1]!); // b a c -> b c a
    // the second change waits until the hub has answered the first
    const orders = () => sent.map((o) => o.map((i) => i.sheet_id).join(""));
    await waitFor(() => expect(orders()).toEqual(["bac"]));
    await new Promise((r) => setTimeout(r, 20));
    expect(orders()).toEqual(["bac"]);
    answers[0]!();
    await waitFor(() => expect(orders()).toEqual(["bac", "bca"]));
    answers[1]!();
  });

  it("after a refused change, reloads only once the changes queued behind it have landed", async () => {
    const list = [sheet("a", "Song A"), sheet("b", "Song B"), sheet("c", "Song C")];
    const gig: Setlist = {
      id: "L1",
      name: "Gig",
      items: list.map((s) => ({ sheet_id: s.id, newest: false })),
      updated_at: null,
      created_at: null,
    };
    const answers: ((ok: boolean) => void)[] = [];
    const loads = vi.fn(() => Promise.resolve({ setlists: [gig] }));
    const onError = vi.fn();
    const api = {
      setlists: loads,
      setlistUpdate: vi.fn(
        (_id: string, patch: { items?: SetlistItem[] }) =>
          new Promise<Setlist>((done, fail) =>
            answers.push((ok) => (ok ? done({ ...gig, items: patch.items ?? [] }) : fail(new Error("refused")))),
          ),
      ),
    } as unknown as ApiClient;
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    render(<Setlists api={api} list={list} onOpen={() => undefined} onPlay={() => undefined} onPrint={() => undefined} onError={onError} />);
    const items = await screen.findByTestId("setlist-items");
    const down = () => within(items).getAllByRole("button", { name: /^(Move down|Nach unten)$/ });
    fireEvent.click(down()[0]!);
    fireEvent.click(down()[1]!);
    await waitFor(() => expect(answers).toHaveLength(1));
    expect(loads).toHaveBeenCalledTimes(1);
    answers[0]!(false); // refused; the second change is sent next
    await waitFor(() => expect(answers).toHaveLength(2));
    expect(onError).toHaveBeenCalledTimes(1);
    expect(loads).toHaveBeenCalledTimes(1); // no reload while a change is still on its way
    answers[1]!(true);
    await waitFor(() => expect(loads).toHaveBeenCalledTimes(2));
  });

  it("reads the setlists again with the sheets: a deleted or restored one moves items on the hub", async () => {
    let items: SetlistItem[] = [{ sheet_id: "gone", newest: false }];
    const gig = (): Setlist => ({ id: "L1", name: "Gig", items, updated_at: null, created_at: null });
    const api = { setlists: () => Promise.resolve({ setlists: [gig()] }) } as unknown as ApiClient;
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    const page = (list: SheetSummary[]) => (
      <Setlists api={api} list={list} onOpen={() => undefined} onPlay={() => undefined} onPrint={() => undefined} onError={() => undefined} />
    );
    const { rerender } = render(page([]));
    expect((await screen.findByTestId("setlist-items")).textContent).toMatch(/Sheet (in the trash|im Papierkorb)/);
    items = [{ sheet_id: "a", newest: false }];
    rerender(page([sheet("a", "Song A")]));
    expect(await screen.findByRole("link", { name: "Song A" })).toBeTruthy();
  });

  it("a sorted or searched view keeps the stored order and plays from the song's own position", async () => {
    // the evening's order: 1 Zebra (Alpha Band), 2 Moon (Beta Band), 3 Apple (Beta Band)
    const list = [sheet("z", "Zebra Song", "Alpha Band"), sheet("m", "Moon Song", "Beta Band"), sheet("p", "Apple Song", "Beta Band")];
    const gig: Setlist = {
      id: "L2",
      name: "Gig",
      items: list.map((s) => ({ sheet_id: s.id, newest: false })),
      updated_at: null,
      created_at: null,
    };
    const setlistUpdate = vi.fn((_id: string, patch: { items?: SetlistItem[] }) => Promise.resolve({ ...gig, ...patch }));
    const api = { setlists: () => Promise.resolve({ setlists: [gig] }), setlistUpdate } as unknown as ApiClient;
    const onPlay = vi.fn();
    window.localStorage.setItem("topcoat.sheets.setlist", "L2");
    window.localStorage.removeItem("topcoat.sheets.setlistView");
    const { unmount } = render(<Setlists api={api} list={list} onOpen={() => undefined} onPlay={onPlay} onPrint={() => undefined} onError={() => undefined} />);
    const items = await screen.findByTestId("setlist-items");
    const rows = () =>
      within(items)
        .getAllByRole("listitem")
        .map((li) => `${li.querySelector(".setlist-n")!.textContent} ${li.getAttribute("aria-label")}`);
    const moves = () => within(items).queryAllByRole("button", { name: /^(Move (up|down)|Nach (oben|unten))$/ });
    expect(moves().length).toBeGreaterThan(0);

    fireEvent.change(screen.getByTestId("setlist-view"), { target: { value: "title" } });
    // an index of the set: sorted by title, each song with its fixed position
    expect(rows()).toEqual(["3 Apple Song", "2 Moon Song", "1 Zebra Song"]);
    expect(moves()).toHaveLength(0);
    expect(within(items).getAllByRole("listitem")[0]!.getAttribute("draggable")).toBe("false");
    // Alt+arrow does nothing here: no PATCH, the stored order stays
    fireEvent.keyDown(within(items).getAllByRole("listitem")[0]!, { key: "ArrowUp", altKey: true });
    // playing from "Apple Song" starts at its place in the setlist, not at the top of the view
    fireEvent.click(within(within(items).getAllByRole("listitem")[0]!).getByRole("button", { name: /^(Play on stage from this song|Ab diesem Lied auf der Bühne spielen)$/ }));
    expect(onPlay).toHaveBeenCalledWith(gig, 2);

    fireEvent.change(screen.getByTestId("setlist-view"), { target: { value: "artist" } });
    expect(rows()).toEqual(["1 Zebra Song", "3 Apple Song", "2 Moon Song"]);
    fireEvent.change(screen.getByTestId("setlist-search"), { target: { value: "beta" } });
    expect(rows()).toEqual(["3 Apple Song", "2 Moon Song"]);
    // setlist order with a search: still no reordering
    fireEvent.change(screen.getByTestId("setlist-view"), { target: { value: "setlist" } });
    expect(rows()).toEqual(["2 Moon Song", "3 Apple Song"]);
    expect(moves()).toHaveLength(0);
    // removing a song from a searched view drops just that song from the stored order
    fireEvent.click(within(within(items).getAllByRole("listitem")[0]!).getByRole("button", { name: /^(Remove from the setlist|Aus der Setliste entfernen)$/ }));
    await waitFor(() => expect(setlistUpdate).toHaveBeenCalledTimes(1));
    expect(setlistUpdate.mock.calls[0]![1].items!.map((i) => i.sheet_id)).toEqual(["z", "p"]);

    // the view is remembered per setlist; the search is not
    fireEvent.change(screen.getByTestId("setlist-view"), { target: { value: "title" } });
    unmount();
    render(<Setlists api={api} list={list} onOpen={() => undefined} onPlay={onPlay} onPrint={() => undefined} onError={() => undefined} />);
    expect(((await screen.findByTestId("setlist-view")) as HTMLSelectElement).value).toBe("title");
    expect((screen.getByTestId("setlist-search") as HTMLInputElement).value).toBe("");
  });
  it("forgets the view chosen for a setlist once it is deleted (#598)", async () => {
    const list = [sheet("a", "Song A")];
    const gig: Setlist = { id: "L1", name: "Gig", items: [{ sheet_id: "a", newest: false }], updated_at: null, created_at: null };
    const other: Setlist = { ...gig, id: "L9", name: "Other" };
    const setlistDelete = vi.fn(() => Promise.resolve());
    const api = { setlists: () => Promise.resolve({ setlists: [gig, other] }), setlistDelete } as unknown as ApiClient;
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    window.localStorage.setItem("topcoat.sheets.setlistView", JSON.stringify({ L1: "title", L9: "artist" }));
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<Setlists api={api} list={list} onOpen={() => undefined} onPlay={() => undefined} onPrint={() => undefined} onError={() => undefined} />);
    await screen.findByTestId("setlist-items");
    fireEvent.click(screen.getByRole("button", { name: /^(Delete setlist|Setliste löschen)$/ }));
    await waitFor(() => expect(setlistDelete).toHaveBeenCalledWith("L1"));
    await waitFor(() =>
      expect(JSON.parse(window.localStorage.getItem("topcoat.sheets.setlistView") ?? "{}")).toEqual({ L9: "artist" }),
    );
    confirm.mockRestore();
  });
});

describe("Setlists in the library", () => {
  const list = [sheet("a", "Song A"), sheet("b", "Song B")];
  const gig: Setlist = { id: "L9", name: "Gig", items: [{ sheet_id: "b", newest: true }], updated_at: null, created_at: null };

  function open(start: Setlist = gig) {
    const sent: string[] = [];
    const api = {
      setlists: () => Promise.resolve({ setlists: [start] }),
      setlistUpdate: (_id: string, patch: { items?: SetlistItem[]; name?: string }) => {
        sent.push(patch.name ?? (patch.items ?? []).map((i) => i.sheet_id).join(""));
        return Promise.resolve({ ...gig, ...patch });
      },
    } as unknown as ApiClient;
    window.localStorage.removeItem("topcoat.sheets.setlist");
    render(
      <Setlists api={api} list={list} library={<p>all the songs</p>} onOpen={() => undefined} onPlay={() => undefined} onPrint={() => undefined} onError={() => undefined} />,
    );
    return sent;
  }
  const choose = async () => fireEvent.click(await screen.findByRole("button", { name: /^Gig/ }));

  it("shows the chosen setlist in place of the song list; All songs and Esc lead back", async () => {
    open();
    expect(screen.getByText("all the songs")).toBeTruthy();
    await choose();
    expect(screen.queryByText("all the songs")).toBeNull();
    expect(screen.getByRole("heading", { name: "Gig" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Song B" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^(All songs|Alle Lieder)/ }));
    expect(screen.getByText("all the songs")).toBeTruthy();
    await choose();
    expect(fireEvent.keyDown(document.body, { key: "Escape" })).toBe(false); // taken from the shell
    expect(screen.getByText("all the songs")).toBeTruthy();
  });

  it("adds songs from the setlist, one after the other, narrowed by the search", async () => {
    const sent = open();
    await choose();
    fireEvent.click(screen.getByTestId("setlist-add-songs"));
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.change(dialog.getByRole("searchbox"), { target: { value: "song a" } });
    expect(dialog.getAllByRole("listitem")).toHaveLength(1);
    const add = dialog.getByRole("button", { name: /Song A/ });
    fireEvent.click(add);
    fireEvent.click(add);
    await waitFor(() => expect(sent).toEqual(["ba", "baa"]));
    // a field's and the dialog's Esc close the dialog only, the setlist stays
    fireEvent.keyDown(dialog.getByRole("searchbox"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("heading", { name: "Gig" })).toBeTruthy();
  });

  it("renames by button, and Esc takes the typing back", async () => {
    const sent = open();
    await choose();
    const rename = () => fireEvent.click(screen.getByRole("button", { name: /^(Rename|Umbenennen)$/ }));
    rename();
    const field = () => screen.getByRole("textbox", { name: /Name/ });
    fireEvent.change(field(), { target: { value: "Other" } });
    fireEvent.keyDown(field(), { key: "Escape" });
    expect(screen.getByRole("heading", { name: "Gig" })).toBeTruthy();
    rename();
    fireEvent.change(field(), { target: { value: "Xmas" } });
    fireEvent.keyDown(field(), { key: "Enter" });
    await waitFor(() => expect(sent).toEqual(["Xmas"]));
    expect(screen.getByRole("heading", { name: "Xmas" })).toBeTruthy();
  });

  // the desktop client gives the overlay's Esc to the page only inside data-esc-first
  it("takes the overlay's Esc in the setlist, and leaves it alone among all songs", async () => {
    open();
    const first = () => document.activeElement!.closest('[data-esc-first="focus"]');
    await choose();
    screen.getByRole("listitem", { name: "Song B" }).focus();
    expect(first()).toBeTruthy();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.getByText("all the songs")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^(All songs|Alle Lieder)/ }));
    expect(first()).toBeNull();
  });

  it("empties the search with the first Esc and leads back with the second", async () => {
    open();
    await choose();
    const search = screen.getByTestId<HTMLInputElement>("setlist-search");
    fireEvent.change(search, { target: { value: "song" } });
    fireEvent.keyDown(search, { key: "Escape" });
    expect(search.value).toBe("");
    fireEvent.keyDown(search, { key: "Escape" });
    expect(screen.getByText("all the songs")).toBeTruthy();
  });

  it("keeps the focus in the setlist when a row moves or goes, so Esc still leads back", async () => {
    window.localStorage.removeItem("topcoat.sheets.setlistView");
    open({ ...gig, items: list.map((s) => ({ sheet_id: s.id, newest: true })) });
    await choose();
    const press = (row: string, name: RegExp) => {
      const button = within(screen.getByRole("listitem", { name: row })).getByRole("button", { name });
      button.focus();
      fireEvent.click(button);
    };
    press("Song A", /^(Move down|Nach unten)$/);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("listitem", { name: "Song A" })));
    while (screen.queryAllByRole("listitem").some((li) => li.matches(".setlist-item"))) {
      const row = screen.getAllByRole("listitem").find((li) => li.matches(".setlist-item"))!;
      press(row.getAttribute("aria-label")!, /^(Remove from the setlist|Aus der Setliste entfernen)$/);
      expect(document.activeElement!.closest('[data-esc-first="focus"]')).toBeTruthy();
    }
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.getByText("all the songs")).toBeTruthy();
  });

  it("offers a refused name again, and returns the focus to the button", async () => {
    window.localStorage.removeItem("topcoat.sheets.setlist");
    const onError = vi.fn();
    const api = { setlists: () => Promise.resolve({ setlists: [gig] }), setlistUpdate: () => Promise.reject(new Error("no")) } as unknown as ApiClient;
    render(<Setlists api={api} list={list} library={<p>all the songs</p>} onOpen={() => undefined} onPlay={() => undefined} onPrint={() => undefined} onError={onError} />);
    await choose();
    const rename = () => screen.getByRole("button", { name: /^(Rename|Umbenennen)$/ });
    fireEvent.click(rename());
    const field = () => screen.getByRole<HTMLInputElement>("textbox", { name: /Name/ });
    fireEvent.change(field(), { target: { value: "Xmas" } });
    expect(fireEvent.keyDown(field(), { key: "Enter" })).toBe(false); // or the browser clicks the button next
    expect(document.activeElement).toBe(rename());
    await waitFor(() => expect(onError).toHaveBeenCalled());
    await screen.findByRole("heading", { name: "Gig" });
    fireEvent.click(rename());
    expect(field().value).toBe("Xmas");
    // Esc takes it back for good
    fireEvent.keyDown(field(), { key: "Escape" });
    fireEvent.click(rename());
    expect(field().value).toBe("Gig");
  });
});
