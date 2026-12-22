import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import i18n from "../i18n";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { History } from "./History";
import { SheetsPage } from "./SheetsPage";
import { setLastDeleted } from "./Trash";
import type { SheetSummary, SheetVersion, TrashedSheet } from "./types";

const entry = (number: number, more: Partial<SheetVersion> = {}): SheetVersion => ({
  number, title: "Example Song", artist: "Example Band", key: "A", capo: 0, version_note: "", author: "person", reason: "",
  restored_from: null, conversation_id: null, message_id: null, proposal_id: null, at: "2026-12-20T10:00:00Z", ...more,
});
const VERSIONS = [
  entry(3, { author: "restore", restored_from: 1 }),
  entry(2, { author: "agent", reason: "Em instead of Am", conversation_id: "c1" }),
  entry(1, { author: "hub" }),
];
const SONG: SheetSummary = {
  id: "s1", title: "Example Song", artist: "Example Band", instrument: "guitar", key: "A", capo: 0, capo_view: true,
  view_transpose: 0, version_note: "", version: 3, sources: 0, report_id: null, updated_at: null, created_at: "2026-11-20T10:00:00Z",
};

function client(routes: Record<string, unknown>) {
  const m = mockFetch(routes);
  return { api: new ApiClient({ token: "t", fetchImpl: m.fetch }), calls: m.calls };
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

describe("the history of a sheet", () => {
  it("names who changed it and why, and shows a change as a diff", async () => {
    const { api } = client({
      "GET /api/sheets/s1/history": { versions: VERSIONS },
      "GET /api/sheets/s1/history/2": { ...VERSIONS[1], chordpro: "x", against: 1, diff: ["@@ -1 +1 @@", "-[Am]Hallo", "+[Em]Hallo"] },
      "GET /api/sheets/s1/history/2?against=3": { ...VERSIONS[1], chordpro: "x", against: 3, diff: ["@@ -1 +1 @@", "-[Dm]Hallo", "+[Em]Hallo"] },
    });
    render(<History api={api} id="s1" version={3} onRestored={() => undefined} />);
    const [now, agent, first] = await screen.findAllByRole("listitem");
    expect(now!.textContent).toContain("Restored from no. 1");
    expect(within(now!).queryByRole("button", { name: "Restore" })).toBeNull(); // it is the sheet already
    expect(agent!.textContent).toContain("Assistant, confirmed by you");
    expect(agent!.textContent).toContain("Em instead of Am");
    expect(within(agent!).getByRole("link", { name: "Open the chat" })).toHaveProperty("hash", "#/chat/c1");
    expect(first!.textContent).toContain("The text when the history began");

    fireEvent.click(within(agent!).getByRole("button", { name: "Show the change" }));
    const diff = await screen.findByTestId("sheet-history-diff");
    expect(diff.textContent).not.toContain("@@");
    expect(within(diff).getByText("+[Em]Hallo").className).toBe("diff-add");
    // what a restore would do: from the sheet as it is now
    fireEvent.click(within(agent!).getByRole("button", { name: "Against now" }));
    expect((await screen.findByText("-[Dm]Hallo")).className).toBe("diff-del");
  });

  it("restores on the newest entry it showed, and says so when the sheet has moved on", async () => {
    let moved = false;
    const { api, calls } = client({
      "GET /api/sheets/s1/history": { versions: VERSIONS },
      "POST /api/sheets/s1/history/1/restore": () =>
        moved ? jsonResponse({ detail: { code: "sheet_changed", message: "changed" } }, 409) : jsonResponse(SONG),
    });
    const onRestored = vi.fn();
    render(<History api={api} id="s1" version={3} onRestored={onRestored} />);
    const restore = async () => fireEvent.click(within((await screen.findAllByRole("listitem"))[2]!).getByRole("button", { name: "Restore" }));
    await restore();
    await waitFor(() => expect(onRestored).toHaveBeenCalledTimes(1));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ base_version: 3 });
    moved = true;
    await waitFor(() => expect(screen.getAllByRole<HTMLButtonElement>("button", { name: "Restore" })[1]!.disabled).toBe(false));
    await restore();
    expect((await screen.findByRole("alert")).textContent).toContain("changed in the meantime");
    expect(onRestored).toHaveBeenCalledTimes(2); // the page reads the sheet again
  });
});

describe("the trash", () => {
  beforeEach(() => setLastDeleted(null));
  const trashed: TrashedSheet = { ...SONG, deleted_at: "2026-12-21T10:00:00Z" };

  it("offers the undo of the sheet just deleted", async () => {
    let deleted = true;
    const { api, calls } = client({
      "GET /api/sheets": () => jsonResponse({ sheets: deleted ? [] : [SONG] }),
      "GET /api/sheets/trash": () => jsonResponse({ sheets: deleted ? [trashed] : [] }),
      "GET /api/sheets/research": { jobs: [] },
      "POST /api/sheets/trash/s1/restore": () => {
        deleted = false;
        return jsonResponse(SONG);
      },
    });
    setLastDeleted({ id: "s1", title: "Example Song" });
    render(<SheetsPage api={api} />);
    const undo = await screen.findByTestId("sheets-undo");
    expect(undo.textContent).toContain("“Example Song” is in the trash.");
    fireEvent.click(within(undo).getByRole("button", { name: "Undo" }));
    await screen.findByTestId("sheets-list");
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/sheets/trash/s1/restore")).toBe(true);
    expect(screen.queryByTestId("sheets-undo")).toBeNull();
    expect(screen.queryByTestId("sheets-trash-open")).toBeNull();
  });

  it("deletes a sheet for good only after a question", async () => {
    const { api, calls } = client({
      "GET /api/sheets": { sheets: [] },
      "GET /api/sheets/trash": { sheets: [trashed] },
      "GET /api/sheets/research": { jobs: [] },
      "DELETE /api/sheets/trash/s1": new Response(null, { status: 204 }),
    });
    const ask = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(<SheetsPage api={api} />);
    fireEvent.click(await screen.findByTestId("sheets-trash-open"));
    const purge = screen.getByRole("button", { name: "Delete for good" });
    fireEvent.click(purge);
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(purge);
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    ask.mockRestore();
  });
});
