import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { parseRoute, sheetHistoryHref, sheetProposalHref } from "../route";
import { routeToModule } from "../layout/modules/meta";
import { mockFetch } from "../test/mockFetch";
import { SheetsPage } from "./SheetsPage";

const SHEET = "11111111-1111-4111-8111-111111111111";
const PROPOSAL = "22222222-2222-4222-8222-222222222222";

describe("a proposed change in the sheet's window", () => {
  it("has an address of its own, like the history", () => {
    expect(routeToModule(parseRoute(sheetProposalHref(SHEET, PROPOSAL)))).toEqual({
      module: "page.sheets",
      props: { id: SHEET, proposal: PROPOSAL },
    });
    expect(routeToModule(parseRoute(sheetHistoryHref(SHEET)))).toEqual({ module: "page.sheets", props: { id: SHEET, tab: "history" } });
  });

  it("says it is not saved, and is decided on the same card", async () => {
    const side = { title: "Probe", artist: "", key: "C", capo: 0, sections: [] };
    const mock = mockFetch({
      "GET /api/sheets": { sheets: [] },
      "GET /api/sheets/trash": { sheets: [] },
      "GET /api/sheets/research": { jobs: [] },
      [`GET /api/sheets/proposed/${PROPOSAL}`]: {
        sheet_id: SHEET, title: "Probe", state: "open", version: null,
        change: { before: side, after: side, sounding: false, shift: 0, parts: [], notes: [], same_fields: [], same_parts: 0, complete: true },
        proposal: { id: PROPOSAL, kind: "sheet_edit", status: "pending", capability: "sheets.edit", input: {}, reason: "r", evidence: [], result: null },
      },
    });
    render(<SheetsPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} id={SHEET} proposal={PROPOSAL} />);
    expect(await screen.findByText("Vorschlag, noch nicht gespeichert")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: "Übernehmen" })).toHaveProperty("disabled", false));
    expect(screen.queryByRole("link", { name: "Im Sheet ansehen" })).toBeNull(); // it is here already
    expect(mock.calls.some((c) => c.url.startsWith(`/api/sheets/${SHEET}`))).toBe(false);
  });
});
