import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { installEscape } from "../desktop/client";
import de from "../i18n/de.json";
import { parseRoute } from "../route";
import { mockFetch } from "../test/mockFetch";
import { artistsOf, groupSheets, SheetsPage } from "./SheetsPage";
import { flowLabel, kindClass } from "./SheetBody";
import type { Setlist, SheetDetail, SheetResearchJob, SheetSummary } from "./types";

const SUMMARY: SheetSummary = {
  id: "s1",
  title: "Example Song",
  artist: "Example Band",
  instrument: "guitar",
  key: "A",
  capo: 2,
  capo_view: true,
  view_transpose: 0,
  version_note: "studio",
  version: 1,
  sources: 2,
  report_id: "r1",
  updated_at: null,
};

/** The sheet moved by `n` semitones (capo shapes shown): `key` is the shape key it shows. */
function transposed(n: number, chords: [string, string], key: string): SheetDetail {
  const d = detail(true, chords);
  return { ...d, view_transpose: n, view: { ...d.view, transpose: n, shown_key: key, original_key: "G" } };
}

function detail(capoView: boolean, chords: [string, string]): SheetDetail {
  return {
    ...SUMMARY,
    capo_view: capoView,
    view: {
      title: "Example Song",
      artist: "Example Band",
      instrument: "guitar",
      key: "A",
      key_estimated: false,
      shown_key: capoView ? "G" : "A",
      capo: 2,
      capo_view: capoView,
      transpose: 0,
      original_key: "G",
      flow: [
        { index: 0, kind: "verse", label: "Verse 1", repeat_of: null },
        { index: 1, kind: "chorus", label: "Chorus", repeat_of: null },
        { index: 2, kind: "chorus", label: "Chorus", repeat_of: 1 },
      ],
      sections: [
        {
          index: 0,
          kind: "verse",
          label: "Verse 1",
          repeat_of: null,
          lines: [{ segments: [{ chord: chords[0], text: "Walking down the " }, { chord: chords[1], text: "road" }] }],
        },
        { index: 1, kind: "chorus", label: "Chorus", repeat_of: null, lines: [{ segments: [{ chord: "C", text: "" }] }] },
        { index: 2, kind: "chorus", label: "Chorus", repeat_of: 1, lines: [] },
      ],
      chordpro: "{title: Example Song}\n",
    },
    checks: [],
    corrections: [],
    verse_choice: null,
    source_list: [
      { url: "https://tabs.ultimate-guitar.com/tab/x/y-chords-1", title: "Example Song", version: "studio", note: null, text: "raw page text", complete: true,
        reference: { title: "Example Song", artist: "Example Band", lyrics: "reference words" } },
      { url: "https://www.guitartabs.cc/tabs/x.html", title: "Example Song chords", version: "", note: null, text: "cleaned", complete: false, reference: null },
    ],
  };
}

const JOB: SheetResearchJob = {
  id: "j1",
  profile: "sheets",
  song: "Other Song",
  artist: "",
  instrument: "piano",
  wish: "",
  status: "done",
  steps: ["chosen: x"],
  sheet_id: "s2",
  report_id: "r2",
  error: "",
  started: "2026-11-20T10:00:00Z",
  finished: "2026-11-20T10:01:00Z",
};

const chordsOf = (el: HTMLElement) =>
  [...el.querySelectorAll(".sheet-chord")].map((c) => c.textContent).filter((c) => c && c.trim());

function client(routes: Record<string, unknown>) {
  const m = mockFetch(routes);
  return { api: new ApiClient({ token: "t", fetchImpl: m.fetch }), calls: m.calls };
}

describe("Sheets", () => {
  it("names the parts of a song for the flow and colours them by kind", () => {
    expect(flowLabel("verse", "Verse 2")).toBe("V2");
    expect(flowLabel("chorus", "Chorus")).toBe("C");
    expect(flowLabel("pre_chorus", "Pre-Chorus")).toBe("Pre");
    expect(kindClass("bridge")).toBe("sheet-kind-bridge");
    expect(kindClass("whatever")).toBe("sheet-kind-other");
  });

  it("has an address of its own", () => {
    expect(parseRoute("#/sheets/s1")).toEqual({ view: "sheets", id: "s1" });
    expect(parseRoute("#/sheets")).toEqual({ view: "sheets" });
  });

  it("groups the versions of a song and lists the artists once", () => {
    const v = (id: string, title: string, artist: string, created: string): SheetSummary => ({
      ...SUMMARY, id, title, artist, created_at: created,
    });
    const groups = groupSheets([
      v("b", "Let It Be", "The Beatles", "2026-11-20T11:20:00Z"),
      v("w", "Wonderwall", "Oasis", "2026-11-20T11:00:00Z"),
      v("a", "Let it be", "the beatles", "2026-11-20T11:10:00Z"),
    ]);
    expect(groups.map((g) => [g.title, g.versions.map((s) => s.id)])).toEqual([
      ["Let It Be", ["a", "b"]],
      ["Wonderwall", ["w"]],
    ]);
    expect(artistsOf(groups.flatMap((g) => g.versions))).toEqual(["Oasis", "the beatles"]);
  });

  it("shows the library full width: search first, one row per song, unfinished researches", async () => {
    const failed: SheetResearchJob = { ...JOB, id: "j2", song: "Lost Song", status: "failed", error: "no web", sheet_id: null };
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song", artist: "Other Band", key: "E", capo: 0, created_at: "2026-11-19T12:00:00Z" };
    const { api } = client({
      "GET /api/sheets": {
        sheets: [
          { ...SUMMARY, created_at: "2026-11-20T10:00:00Z" },
          { ...SUMMARY, id: "s3", key: "C", capo: 0, created_at: "2026-11-20T12:00:00Z" },
          zebra,
        ],
      },
      "GET /api/sheets/research": { jobs: [JOB, failed] },
    });
    window.sessionStorage.clear();
    window.localStorage.removeItem("topcoat.sheets.sort");
    window.location.hash = "#/sheets";
    render(<SheetsPage api={api} />);
    const table = await screen.findByTestId("sheets-list");
    expect(screen.queryByTestId("sheet")).toBeNull();
    // search comes before sort and artist
    const fields = [...screen.getByTestId("sheets").querySelectorAll(".sheets-filter > *")].map((el) => el.getAttribute("aria-label"));
    expect(fields[0]).toMatch(/Search songs|Songs suchen/);
    // one row per song; the title opens the version in use (the newest), no version links (#159)
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.querySelector(".sheets-col-title a")?.textContent)).toEqual(["Example Song", "Zebra Song"]);
    expect(rows[0]!.querySelector(".sheets-col-title a")?.getAttribute("href")).toBe("#/sheets/s3");
    expect(rows[0]!.querySelector(".sheets-col-key")?.textContent).toBe("C");
    expect(within(table).getAllByRole("columnheader")).toHaveLength(3);
    expect(rows[0]!.querySelectorAll("a")).toHaveLength(1);
    expect(table.textContent).not.toMatch(/\bv[12]\b/);

    // a finished research is its sheet in the list; a failed one stays with its reason
    const jobs = screen.getByTestId("sheets-jobs");
    expect(within(jobs).queryByText("Other Song")).toBeNull();
    expect(within(jobs).getByText("no web")).toBeTruthy();
    // "/" finds the search; Enter opens the first hit
    const search = screen.getByTestId("sheets-search");
    fireEvent.keyDown(document.body, { key: "/" });
    expect(document.activeElement).toBe(search);
    fireEvent.change(search, { target: { value: "zebra" } });
    expect(within(screen.getByTestId("sheets-list")).getAllByRole("row")).toHaveLength(2);
    fireEvent.keyDown(search, { key: "Enter" });
    expect(window.location.hash).toBe("#/sheets/s9");
    // Ctrl+F too, from anywhere on the page
    search.blur();
    fireEvent.keyDown(document.body, { key: "f", ctrlKey: true });
    expect(document.activeElement).toBe(search);
  });

  it("shows a sheet over the whole width with its flow, switches the capo and goes back with Esc", async () => {
    let capoView = true;
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [SUMMARY, { ...SUMMARY, id: "s3", title: "Example Song", created_at: "2026-11-20T12:00:00Z" }] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [] },
      "GET /api/sheets/s1": () =>
        new Response(JSON.stringify(detail(capoView, capoView ? ["G", "D"] : ["A", "E"])), {
          headers: { "Content-Type": "application/json" },
        }),
      "PATCH /api/sheets/s1": () => {
        capoView = !capoView;
        return new Response(JSON.stringify(detail(capoView, ["A", "E"])), {
          headers: { "Content-Type": "application/json" },
        });
      },
    });
    window.sessionStorage.clear();
    window.location.hash = "#/sheets/s1";
    render(<SheetsPage api={api} id="s1" />);
    const sheet = await screen.findByTestId("sheet");
    await waitFor(() => expect(chordsOf(sheet)).toEqual(["G", "D", "C"]));
    // no song list and no setlist beside a sheet opened from the library
    expect(screen.queryByTestId("sheets-list")).toBeNull();
    expect(screen.queryByTestId("setlists")).toBeNull();
    expect(screen.getByTestId("sheets-back").getAttribute("href")).toBe("#/sheets");
    // the sheet view writes everything out until repeats are collapsed
    const toggle = within(sheet).getByRole("button", { name: /Collapse repeats|Wiederholungen kürzen/ });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(sheet.querySelectorAll(".sheet-part")).toHaveLength(3);
    fireEvent.click(toggle);
    expect(sheet.querySelectorAll(".sheet-part")).toHaveLength(2);
    expect(sheet.querySelector("#sheet-part-2")).toBeTruthy(); // the flow still finds the merged part
    fireEvent.click(toggle);
    const flow = screen.getByTestId("sheet-flow");
    expect(within(flow).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["V1", "C", "C"]);
    expect(within(flow).getAllByRole("listitem")[1]?.className).toContain("sheet-kind-chorus");
    // the stored choice: capo shapes off
    fireEvent.click(within(sheet).getByRole("button", { name: /Show sounding chords|Klingende Akkorde zeigen/ }));
    await waitFor(() => expect(chordsOf(sheet)).toEqual(["A", "E", "C"]));
    expect(calls.some((c) => c.method === "PATCH" && (c.body as { capo_view: boolean }).capo_view === false)).toBe(true);
    // Esc while typing does nothing; Esc on the page goes back to the library
    const field = document.createElement("input");
    document.body.appendChild(field);
    fireEvent.keyDown(field, { key: "Escape" });
    expect(window.location.hash).toBe("#/sheets/s1");
    field.remove();
    // a menu of the shell is open (the web shell's drawer, the taskbar menu): that Esc is the menu's
    const menu = document.createElement("button");
    menu.setAttribute("aria-haspopup", "menu");
    menu.setAttribute("aria-expanded", "true");
    document.body.appendChild(menu);
    expect(fireEvent.keyDown(document.body, { key: "Escape" })).toBe(true);
    expect(window.location.hash).toBe("#/sheets/s1");
    menu.remove();
    const burger = document.createElement("button");
    burger.className = "ws-burger";
    burger.setAttribute("aria-expanded", "true");
    document.body.appendChild(burger);
    expect(fireEvent.keyDown(document.body, { key: "Escape" })).toBe(true);
    expect(window.location.hash).toBe("#/sheets/s1");
    burger.remove();
    // the unfolded Clipper dock beside the window is expanded too, but no menu: Esc still leaves
    const dock = document.createElement("button");
    dock.className = "clipper-talk-figure";
    dock.setAttribute("aria-expanded", "true");
    document.body.appendChild(dock);
    // taken by the page (the desktop shell then does not minimise the window)
    expect(fireEvent.keyDown(document.body, { key: "Escape" })).toBe(false);
    expect(window.location.hash).toBe("#/sheets");
    dock.remove();
  });

  it("remembers the transposition for the sheet, goes back to the original key and compares a source", async () => {
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [SUMMARY] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s1?transpose=1": transposed(1, ["G#", "D#"], "G#"),
      "GET /api/sheets/s1?transpose=2": transposed(2, ["A", "E"], "A"),
      "GET /api/sheets/s1?transpose=0": detail(true, ["G", "D"]),
      "PATCH /api/sheets/s1": SUMMARY,
      "GET /api/sheets/s1/compare?source=1": {
        against: { source: 1 },
        key_a: "A",
        key_b: "A",
        shift: 0,
        capo_a: 2,
        capo_b: 0,
        lyrics_similarity: 1,
        chords_similarity: 0.9,
        differences: [{ kind: "chord_detail", where: "Chorus, line 1", a: "C D", b: "C D7", note: "second adds detail" }],
        counts: { chord_detail: 1 },
      },
    });
    render(<SheetsPage api={api} id="s1" />);
    const sheet = await screen.findByTestId("sheet");
    await waitFor(() => expect(chordsOf(sheet)).toEqual(["G", "D", "C"]));
    const reset = within(sheet).getByTestId("sheet-transpose-reset") as HTMLButtonElement;
    expect(reset.disabled).toBe(true);
    // two quick clicks: both count, and the second one is what the sheet opens with next time
    const up = within(sheet).getByRole("button", { name: /semitone up|Halbton höher/i });
    fireEvent.click(up);
    fireEvent.click(up);
    expect(within(sheet).getByTestId("sheet-transpose").textContent).toBe("+2");
    await waitFor(() => expect(chordsOf(sheet)).toEqual(["A", "E", "C"]));
    expect(within(sheet).getByTestId("sheet-transposed").textContent).toMatch(/\+2 (from|von) G/);
    const saves = () => calls.filter((c) => c.method !== "GET").map((c) => [c.method, c.body]);
    await waitFor(() => expect(saves()).toEqual([["PATCH", { view_transpose: 1 }], ["PATCH", { view_transpose: 2 }]]));
    // the way back: the original key, asked for as 0 (not left out, which is the remembered one)
    expect(reset.disabled).toBe(false);
    fireEvent.click(reset);
    await waitFor(() => expect(chordsOf(sheet)).toEqual(["G", "D", "C"]));
    expect(within(sheet).queryByTestId("sheet-transposed")).toBeNull();
    await waitFor(() => expect(saves()).toHaveLength(3));
    expect(saves()[2]).toEqual(["PATCH", { view_transpose: 0 }]);
    // the tab row has a name of its own (#602)
    expect(within(sheet).getByRole("tablist", { name: /^(Views of the sheet|Ansichten des Blatts)$/ })).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("tab", { name: /Sources|Quellen/ }));
    fireEvent.click(within(sheet).getAllByRole("button", { name: /Compare|Vergleichen/ })[1]!);
    const cmp = await screen.findByTestId("sheet-compare");
    expect(within(cmp).getByText("C D7")).toBeTruthy();
    expect(within(cmp).getByText("second adds detail")).toBeTruthy();
    // the whole text of a source, as its page printed it, and the lyrics it was checked against
    fireEvent.click(within(sheet).getAllByRole("button", { name: /Full text|Volltext/ })[0]!);
    expect(within(sheet).getByTestId("sheet-source-text").textContent).toBe("raw page text");
    expect(within(sheet).getByTestId("sheet-reference").textContent).toBe("reference words");
  });

  it("compares the open sheet with the other versions of its song, read-only", async () => {
    // "Example Song" in two versions: s1 older, s3 newer (in use); "Zebra Song" once
    const s1 = { ...SUMMARY, version_note: "live", created_at: "2026-11-20T10:00:00Z" };
    const s3 = { ...SUMMARY, id: "s3", key: "C", capo: 0, version_note: "", created_at: "2026-11-21T10:00:00Z" };
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song", created_at: "2026-11-19T10:00:00Z" };
    const cmp = {
      against: { sheet: "s3" },
      key_a: "A",
      key_b: "C",
      shift: 3,
      capo_a: 2,
      capo_b: 0,
      lyrics_similarity: 1,
      chords_similarity: 0.8,
      differences: [{ kind: "chords", where: "Verse 1, line 1", a: "G D", b: "G Dsus4", note: "" }],
      counts: { chords: 1 },
    };
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [s3, zebra, s1] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/s3": { ...detail(true, ["G", "D"]), id: "s3" },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9" },
      "GET /api/sheets/s1/compare?other=s3": cmp,
    });
    const { unmount } = render(<SheetsPage api={api} id="s3" />);
    let sheet = await screen.findByTestId("sheet");
    // the version in use: no note about an older one; the tab counts the song's versions
    expect(within(sheet).queryByTestId("sheet-older")).toBeNull();
    fireEvent.click(await within(sheet).findByRole("tab", { name: /^(Versions|Versionen) \(2\)$/ }));
    const tab = within(sheet).getByTestId("sheet-versions");
    const rows = within(tab).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    // the open one is marked and not offered; the older one is offered for comparison
    expect(within(rows[1]!).queryByRole("button")).toBeNull();
    expect(rows[1]!.textContent).toMatch(/in use|verwendet/);
    expect(rows[0]!.textContent).toMatch(/live/);
    fireEvent.click(within(rows[0]!).getByRole("button", { name: /Compare|Vergleichen/ }));
    const diff = await within(tab).findByTestId("sheet-compare");
    expect(within(diff).getByText("G Dsus4")).toBeTruthy();
    // the older version first, the open one second; nothing is changed
    expect(calls.some((c) => c.url.endsWith("/api/sheets/s1/compare?other=s3"))).toBe(true);
    expect(calls.filter((c) => c.method !== "GET")).toEqual([]);
    // there is no "use this version": the newest is always the one in use
    expect(within(tab).queryByRole("button", { name: /use|verwenden/i })).toBeNull();
    unmount();

    // an old link opens an older version: it says so and links to the version in use
    const second = render(<SheetsPage api={api} id="s1" />);
    sheet = await screen.findByTestId("sheet");
    const older = await within(sheet).findByTestId("sheet-older");
    expect(within(older).getByRole("link").getAttribute("href")).toBe("#/sheets/s3");
    second.unmount();

    // a song with one version has no Versions tab (once the list is there: the Setlist button)
    render(<SheetsPage api={api} id="s9" />);
    sheet = await screen.findByTestId("sheet");
    await screen.findByRole("button", { name: /^Setlist$/ });
    expect(within(sheet).getAllByRole("tab")).toHaveLength(4);
    expect(within(sheet).queryByRole("tab", { name: /Versions|Versionen/ })).toBeNull();
  });

  it("starts a research", async () => {
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [] },
      "GET /api/sheets/research": { jobs: [] },
      "POST /api/sheets/research": { ...JOB, status: "running", sheet_id: null },
    });
    render(<SheetsPage api={api} />);
    // research and paste wait behind one button
    expect(screen.queryByRole("form", { name: /Research a song|Song recherchieren/ })).toBeNull();
    fireEvent.click(await screen.findByTestId("sheets-new"));
    const dialog = screen.getByRole("dialog", { name: /New sheet|Neues Sheet/ });
    expect(within(dialog).getByRole("button", { name: /Paste a sheet|Sheet einfügen/ })).toBeTruthy();
    const form = within(dialog).getByRole("form", { name: /Research a song|Song recherchieren/ });
    fireEvent.change(within(form).getByLabelText(/^Song$/), { target: { value: "Wonderwall" } });
    fireEvent.change(within(form).getByLabelText(/Artist|Interpret/), { target: { value: "Oasis" } });
    fireEvent.change(within(form).getByLabelText(/Instrument/), { target: { value: "piano" } });
    fireEvent.click(within(form).getByRole("button", { name: /Research|Recherchieren/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      song: "Wonderwall",
      artist: "Oasis",
      instrument: "piano",
      wish: "",
    });
    // a started research closes the dialog; its progress shows in the library
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows a refused research inside the dialog, not behind it", async () => {
    const { api } = client({
      "GET /api/sheets": { sheets: [SUMMARY] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [] },
      "POST /api/sheets/research": () =>
        new Response(JSON.stringify({ detail: "no node can research" }), { status: 409, headers: { "Content-Type": "application/json" } }),
    });
    render(<SheetsPage api={api} />);
    fireEvent.click(await screen.findByTestId("sheets-new"));
    const dialog = screen.getByRole("dialog", { name: /New sheet|Neues Sheet/ });
    const form = within(dialog).getByRole("form", { name: /Research a song|Song recherchieren/ });
    fireEvent.change(within(form).getByLabelText(/^Song$/), { target: { value: "Example Song" } });
    fireEvent.click(within(form).getByRole("button", { name: /Research|Recherchieren/ }));
    expect(await within(dialog).findByRole("alert")).toBeTruthy();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    // closed, the message stays in the library; opened again, the dialog starts clean
    fireEvent.click(within(dialog).getByRole("button", { name: /^Close$|^Schließen$/ }));
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    fireEvent.click(screen.getByTestId("sheets-new"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("opens the stage mode, pages with the keys of a foot pedal and leaves with Esc", async () => {
    const other = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const { api } = client({
      "GET /api/sheets": { sheets: [SUMMARY, other] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9", view: { ...detail(true, ["G", "D"]).view, title: "Zebra Song" } },
    });
    window.location.hash = "#/sheets/s1";
    render(<SheetsPage api={api} id="s1" />);
    fireEvent.click(await screen.findByTestId("sheet-stage-open"));
    const stage = await screen.findByTestId("sheet-stage");
    await waitFor(() => expect(chordsOf(stage)).toEqual(["G", "D", "C"]));
    expect(screen.queryByTestId("sheets-list")).toBeNull();
    // repeats collapse by default on stage: the chorus and its {chorus} reference are one block
    const labels = () => [...stage.querySelectorAll(".sheet-part-label")].map((h) => h.textContent);
    expect(labels()).toEqual(["Verse 1", "Chorus ×2"]);
    // the hidden measuring copy carries no anchors: every id on the page stays unique
    const ids = [...document.querySelectorAll("[id^='sheet-part-']")].map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
    fireEvent.click(within(stage).getByRole("button", { name: /Collapse repeats|Wiederholungen kürzen/ }));
    expect(labels()).toEqual(["Verse 1", "Chorus", expect.stringMatching(/^Chorus · /)]);
    fireEvent.keyDown(window, { key: "PageDown" });
    // paging stays on stage and does not touch the address (the desktop shell would take it over)
    await waitFor(() => expect(within(screen.getByTestId("sheet-stage")).queryByText("Zebra Song")).not.toBeNull());
    expect(window.location.hash).toBe("#/sheets/s1");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("sheet-stage")).toBeNull();
    // leaving opens the song paged to in the normal view
    expect(window.location.hash).toBe("#/sheets/s9");
  });

  it("in the desktop client, Esc leaves the stage before it hides the overlay (#599)", async () => {
    const win = window as unknown as { topcoatClient?: { config: object; escape?: () => void } };
    win.topcoatClient = { config: { key: "ctrl+alt+Space" } };
    const assign = vi.fn();
    const where = vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const stop = installEscape();
    try {
      const { api } = client({
        "GET /api/sheets": { sheets: [SUMMARY] },
        "GET /api/sheets/research": { jobs: [] },
        "GET /api/sheets/s1": detail(true, ["G", "D"]),
      });
      render(<SheetsPage api={api} id="s1" />);
      fireEvent.click(await screen.findByTestId("sheet-stage-open"));
      await screen.findByTestId("sheet-stage");
      win.topcoatClient.escape?.(); // the client's global Esc
      await waitFor(() => expect(screen.queryByTestId("sheet-stage")).toBeNull());
      expect(assign).not.toHaveBeenCalled(); // the overlay stays up
    } finally {
      stop();
      where.mockRestore();
      delete win.topcoatClient;
    }
  });

  it("opens a song on the stage in its remembered key, transposes it there and remembers that", async () => {
    const other = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [SUMMARY, other] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/s1": transposed(2, ["A", "E"], "A"),
      "GET /api/sheets/s1?transpose=3": transposed(3, ["A#", "F"], "A#"),
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9", view: { ...detail(true, ["G", "D"]).view, title: "Zebra Song" } },
      "PATCH /api/sheets/s1": SUMMARY,
    });
    window.location.hash = "#/sheets/s1";
    render(<SheetsPage api={api} id="s1" />);
    fireEvent.click(await screen.findByTestId("sheet-stage-open"));
    const stage = await screen.findByTestId("sheet-stage");
    await waitFor(() => expect(chordsOf(stage)).toEqual(["A", "E", "C"]));
    // the key next to the title says how far the song is moved, and from where
    expect(within(stage).getByTestId("sheet-stage-key").textContent).toMatch(/A \(\+2 (from|von) G\)/);
    fireEvent.click(within(stage).getByRole("button", { name: /semitone up|Halbton höher/i }));
    await waitFor(() => expect(chordsOf(stage)).toEqual(["A#", "F", "C"]));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH").map((c) => [c.url, c.body])).toEqual([["/api/sheets/s1", { view_transpose: 3 }]]));
    // the next song opens in its own remembered key, not in this one's
    fireEvent.keyDown(window, { key: "PageDown" });
    await waitFor(() => expect(within(screen.getByTestId("sheet-stage")).queryByText("Zebra Song")).not.toBeNull());
    expect(calls.some((c) => c.url === "/api/sheets/s9")).toBe(true);
    expect(calls.some((c) => c.url.startsWith("/api/sheets/s9?"))).toBe(false);
    expect(within(screen.getByTestId("sheet-stage")).getByTestId("sheet-transpose").textContent).toBe("0");
    fireEvent.keyDown(window, { key: "Escape" });
  });

  it("opens the sheet after leaving the stage in the key just set there, also while the save is on its way", async () => {
    let saved: () => void = () => undefined;
    let stored = 2;
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [SUMMARY] },
      "GET /api/sheets/research": { jobs: [] },
      // the hub answers with what is stored at the moment of the read
      "GET /api/sheets/s1": () =>
        Promise.resolve(new Response(JSON.stringify(stored === 3 ? transposed(3, ["A#", "F"], "A#") : transposed(2, ["A", "E"], "A")))),
      "GET /api/sheets/s1?transpose=3": transposed(3, ["A#", "F"], "A#"),
      // a slow save: it lands only when the test says so
      "PATCH /api/sheets/s1": () =>
        new Promise<Response>((done) => {
          saved = () => {
            stored = 3;
            done(new Response(JSON.stringify(SUMMARY)));
          };
        }),
    });
    window.location.hash = "#/sheets/s1";
    render(<SheetsPage api={api} id="s1" />);
    fireEvent.click(await screen.findByTestId("sheet-stage-open"));
    const stage = await screen.findByTestId("sheet-stage");
    await waitFor(() => expect(chordsOf(stage)).toEqual(["A", "E", "C"]));
    fireEvent.click(within(stage).getByRole("button", { name: /semitone up|Halbton höher/i }));
    await waitFor(() => expect(chordsOf(stage)).toEqual(["A#", "F", "C"]));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const reads = calls.filter((c) => c.url === "/api/sheets/s1").length;
    fireEvent.click(within(stage).getByRole("button", { name: /^(Leave|Verlassen)/ }));
    // the editor's read of the remembered key waits for the save
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.filter((c) => c.url === "/api/sheets/s1").length).toBe(reads);
    saved();
    const sheet = await screen.findByTestId("sheet");
    await waitFor(() => expect(chordsOf(sheet)).toEqual(["A#", "F", "C"]));
    expect(within(sheet).getByTestId("sheet-transpose").textContent).toBe("+3");
  });

  it("plays a setlist on the stage: the pedal pages in setlist order, the version in use, a song twice", async () => {
    // "Example Song" in two versions (s1 older, s2 newer), "Zebra Song" once
    const s2 = { ...SUMMARY, id: "s2", created_at: "2026-11-21T10:00:00Z" };
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song", created_at: "2026-11-20T10:00:00Z" };
    const s1 = { ...SUMMARY, created_at: "2026-11-20T09:00:00Z" };
    const gig: Setlist = {
      id: "L1",
      name: "Gig",
      items: [
        { sheet_id: "s9", newest: false },
        // an item from the time a setlist could pin a version: it still plays the version in use
        { sheet_id: "s1", newest: false },
        { sheet_id: "s9", newest: false },
      ],
      updated_at: null,
      created_at: null,
    };
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [s1, s2, zebra] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [gig] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s2": { ...detail(true, ["G", "D"]), id: "s2" },
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9" },
    });
    window.sessionStorage.clear();
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    window.location.hash = "#/sheets";
    render(<SheetsPage api={api} />);
    const panel = await screen.findByTestId("setlists");
    const items = await within(panel).findByTestId("setlist-items");
    expect(within(items).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual([
      "Zebra Song",
      "Example Song",
      "Zebra Song",
    ]);
    // no version is named: each item plays the version in use of its song (#159)
    expect(items.textContent).not.toMatch(/\bv\d\b|newest|neueste/);
    expect(within(items).getByRole("link", { name: "Example Song" }).getAttribute("href")).toBe("#/sheets/s2");
    fireEvent.click(within(panel).getByTestId("setlist-play"));
    // paging happens inside the stage: the address stays until the stage is left
    const at = async (n: number) =>
      waitFor(() => expect(screen.getByTestId("sheet-stage-set").textContent).toMatch(new RegExp(`Gig · ${n} (of|von) 3`)));
    const asked = () => calls.filter((c) => c.method === "GET" && /\/api\/sheets\/s\d$/.test(c.url)).map((c) => c.url.slice(-2));
    await at(1);
    fireEvent.keyDown(window, { key: "PageDown" });
    await at(2);
    fireEvent.keyDown(window, { key: "ArrowRight" });
    await at(3);
    // the end of the setlist: the pedal does nothing, back goes to the song before
    fireEvent.keyDown(window, { key: "PageDown" });
    await at(3);
    fireEvent.keyDown(window, { key: "PageUp" });
    await at(2);
    await waitFor(() => expect(asked()).toEqual(["s9", "s2", "s9", "s2"]));
    expect(window.location.hash).toBe("#/sheets");
    // keys typed in a field beside the stage (the Clipper dock) move its caret, not the song
    const field = document.createElement("textarea");
    document.body.appendChild(field);
    expect(fireEvent.keyDown(field, { key: "ArrowRight" })).toBe(true);
    expect(fireEvent.keyDown(field, { key: "Escape" })).toBe(true);
    await at(2);
    expect(screen.getByTestId("sheet-stage")).toBeTruthy();
    field.remove();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("sheet-stage")).toBeNull();
    // leaving opens the song the setlist was at (the newest version of Example Song)
    expect(window.location.hash).toBe("#/sheets/s2");
  });

  it("keeps the stage's Esc from the desktop shell, and a played setlist's stage ends with the page", async () => {
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const gig: Setlist = { id: "L1", name: "Gig", items: [{ sheet_id: "s9", newest: false }, { sheet_id: "s1", newest: false }], updated_at: null, created_at: null };
    const { api } = client({
      "GET /api/sheets": { sheets: [SUMMARY, zebra] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [gig] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9" },
    });
    // the desktop shell minimises the window in front on an Esc nobody took (registered first,
    // as the shell mounts before its pages)
    const minimised: string[] = [];
    const shell = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) minimised.push("sheets");
    };
    window.addEventListener("keydown", shell);
    try {
      window.sessionStorage.clear();
      window.localStorage.setItem("topcoat.sheets.setlist", "L1");
      window.location.hash = "#/sheets/s1";
      const first = render(<SheetsPage api={api} id="s1" />);
      fireEvent.click(await screen.findByTestId("sheet-stage-open"));
      await screen.findByTestId("sheet-stage");
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByTestId("sheet-stage")).toBeNull();
      expect(minimised).toEqual([]);
      expect(window.sessionStorage.getItem("topcoat.sheets.stage")).toBeNull();

      // a setlist on the stage from the library: the window is minimised (the page unmounts)
      first.unmount();
      window.location.hash = "#/sheets";
      const library = render(<SheetsPage api={api} />);
      fireEvent.click(await within(await screen.findByTestId("setlists")).findByTestId("setlist-play"));
      await screen.findByTestId("sheet-stage-set");
      library.unmount();
      // restored, the page shows the song, and the next song opened is not on the stage
      window.location.hash = "#/sheets/s9";
      render(<SheetsPage api={api} id="s9" />);
      expect(await screen.findByTestId("sheet-stage-open")).toBeTruthy();
      expect(screen.queryByTestId("sheet-stage")).toBeNull();
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(minimised).toEqual([]);
    } finally {
      window.removeEventListener("keydown", shell);
    }
  });

  it("leaves the keys to another window in front of the stage's window", async () => {
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const { api } = client({
      "GET /api/sheets": { sheets: [SUMMARY, zebra] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
    });
    // the desktop's windows: the Sheets window and another one in front of it
    const sheetsWin = document.body.appendChild(document.createElement("div"));
    sheetsWin.className = "dt-program dt-focused";
    const other = document.body.appendChild(document.createElement("textarea"));
    try {
      window.sessionStorage.clear();
      window.location.hash = "#/sheets/s1";
      render(<SheetsPage api={api} id="s1" />, { container: sheetsWin.appendChild(document.createElement("div")) });
      fireEvent.click(await screen.findByTestId("sheet-stage-open"));
      await screen.findByTestId("sheet-stage");
      sheetsWin.classList.remove("dt-focused");
      const arrow = fireEvent.keyDown(other, { key: "ArrowRight" });
      fireEvent.keyDown(other, { key: "Escape" });
      expect(arrow).toBe(true); // not prevented: the caret in the other window's field moves
      expect(screen.queryByTestId("sheet-stage")).not.toBeNull();
      sheetsWin.classList.add("dt-focused");
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByTestId("sheet-stage")).toBeNull();
    } finally {
      sheetsWin.remove();
      other.remove();
    }
  });

  it("plays in setlist order on the stage, from a song picked in the title view", async () => {
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const gig: Setlist = { id: "L1", name: "Gig", items: [{ sheet_id: "s9", newest: false }, { sheet_id: "s1", newest: false }], updated_at: null, created_at: null };
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [SUMMARY, zebra] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [gig] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9" },
    });
    window.sessionStorage.clear();
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    window.localStorage.setItem("topcoat.sheets.setlistView", JSON.stringify({ L1: "title" }));
    window.location.hash = "#/sheets";
    render(<SheetsPage api={api} />);
    const panel = await screen.findByTestId("setlists");
    const items = await within(panel).findByTestId("setlist-items");
    const rows = within(items).getAllByRole("listitem");
    expect(rows.map((li) => li.getAttribute("aria-label"))).toEqual(["Example Song", "Zebra Song"]);
    fireEvent.click(within(rows[0]!).getByRole("button", { name: /^(Play on stage from this song|Ab diesem Lied auf der Bühne spielen)$/ }));
    const at = async (n: number) =>
      waitFor(() => expect(screen.getByTestId("sheet-stage-set").textContent).toMatch(new RegExp(`Gig · ${n} (of|von) 2`)));
    // "Example Song" is second in the setlist: the stage starts there and pages in setlist order
    await at(2);
    fireEvent.keyDown(window, { key: "PageDown" });
    await at(2);
    fireEvent.keyDown(window, { key: "PageUp" });
    await at(1);
    const asked = () => calls.filter((c) => c.method === "GET" && /\/api\/sheets\/s\d$/.test(c.url)).map((c) => c.url.slice(-2));
    await waitFor(() => expect(asked()).toEqual(["s1", "s9"]));
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(0);
    window.localStorage.removeItem("topcoat.sheets.setlistView");
  });

  it("adds the open sheet to a setlist and reorders with Alt+arrow keys", async () => {
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const gig: Setlist = { id: "L1", name: "Gig", items: [{ sheet_id: "s9", newest: false }], updated_at: null, created_at: null };
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [SUMMARY, zebra] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [gig] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "PATCH /api/sheets/setlists/L1": gig,
    });
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    window.sessionStorage.clear();
    render(<SheetsPage api={api} id="s1" />);
    // opened from the library: the setlist comes beside the sheet when asked for
    await screen.findByTestId("sheet");
    expect(screen.queryByTestId("setlists")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Setlist$/ }));
    const panel = await screen.findByTestId("setlists");
    await within(panel).findByTestId("setlist-items");
    // no choice of version when adding: the item plays the song's version in use
    expect(within(panel).queryByLabelText(/^(Version)$/)).toBeNull();
    fireEvent.click(within(panel).getByTestId("setlist-add"));
    const patches = () => calls.filter((c) => c.method === "PATCH").map((c) => c.body);
    await waitFor(() =>
      expect(patches().at(-1)).toEqual({
        items: [
          { sheet_id: "s9", newest: false },
          { sheet_id: "s1", newest: true },
        ],
      }),
    );
    const rows = within(within(panel).getByTestId("setlist-items")).getAllByRole("listitem");
    fireEvent.keyDown(rows[1]!, { key: "ArrowUp", altKey: true });
    await waitFor(() =>
      expect(patches().at(-1)).toEqual({
        items: [
          { sheet_id: "s1", newest: true },
          { sheet_id: "s9", newest: false },
        ],
      }),
    );
    // the moved song keeps the focus, so it can be moved on
    await waitFor(() => expect(document.activeElement?.getAttribute("aria-label")).toBe("Example Song"));
  });

  it("keeps the setlist beside a song opened from it, and not beside one opened from the library", async () => {
    const zebra = { ...SUMMARY, id: "s9", title: "Zebra Song" };
    const gig: Setlist = { id: "L1", name: "Gig", items: [{ sheet_id: "s9", newest: false }, { sheet_id: "s1", newest: false }], updated_at: null, created_at: null };
    const { api } = client({
      "GET /api/sheets": { sheets: [SUMMARY, zebra] },
      "GET /api/sheets/research": { jobs: [] },
      "GET /api/sheets/setlists": { setlists: [gig] },
      "GET /api/sheets/s1": detail(true, ["G", "D"]),
      "GET /api/sheets/s9": { ...detail(true, ["G", "D"]), id: "s9" },
    });
    window.localStorage.setItem("topcoat.sheets.setlist", "L1");
    window.sessionStorage.clear();
    window.location.hash = "#/sheets";
    // both shells mount the page afresh for a new address, as the key does here
    const { rerender } = render(<SheetsPage key="list" api={api} />);
    const items = await screen.findByTestId("setlist-items");
    const link = within(items).getByRole("link", { name: "Zebra Song" });
    expect(link.getAttribute("href")).toBe("#/sheets/s9");
    fireEvent.click(link);
    rerender(<SheetsPage key="s9" api={api} id="s9" />);
    const side = await screen.findByTestId("setlists");
    expect(side.closest(".sheets-side")).toBeTruthy();
    const open = await within(side).findByRole("link", { name: "Zebra Song" });
    expect(open.getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("button", { name: /^Setlist$/ }).getAttribute("aria-pressed")).toBe("true");
    // the next song of the setlist opens with the setlist still beside it
    fireEvent.click(within(side).getByRole("link", { name: "Example Song" }));
    rerender(<SheetsPage key="s1" api={api} id="s1" />);
    expect(await screen.findByTestId("setlists")).toBeTruthy();
    // back in the library, a song opened from the table stands alone
    rerender(<SheetsPage key="list2" api={api} />);
    // the chosen setlist still stands where the songs were: back to all of them
    await screen.findByTestId("setlist-items");
    expect(screen.queryByTestId("sheets-list")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^(All songs|Alle Lieder)/ }));
    const table = await screen.findByTestId("sheets-list");
    fireEvent.click(within(table).getByRole("link", { name: "Zebra Song" }));
    rerender(<SheetsPage key="s9b" api={api} id="s9" />);
    await screen.findByTestId("sheet");
    expect(screen.queryByTestId("setlists")).toBeNull();
  });
});

describe("Sheets German wording", () => {
  // the library had "Künstler" (column), "Interpret" (filter) and "Nach Artist" (sort) side by side (#168)
  it("calls an artist \"Interpret\" everywhere", () => {
    const texts = (o: unknown): string[] => (typeof o === "string" ? [o] : o && typeof o === "object" ? Object.values(o).flatMap(texts) : []);
    const all = texts(de.sheets);
    expect(all.filter((s) => /Künstler|\bArtist/.test(s))).toEqual([]);
    expect(all.filter((s) => /Interpret/.test(s)).length).toBeGreaterThan(2);
  });
});
