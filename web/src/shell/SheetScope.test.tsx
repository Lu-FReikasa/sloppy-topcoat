import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import i18n from "../i18n";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import type { AgentProposal } from "../types";
import { ProposalCard } from "./ProposalCard";
import { SheetScopeCard } from "./SheetScopeCard";

afterEach(cleanup);

const t = (key: string, o?: Record<string, unknown>) => i18n.t(`sheetScope.${key}`, o ?? {}) as string;
const SCOPE = {
  id: "c1",
  covers: 2,
  created_at: "2026-12-22T10:00:00Z",
  expires_at: "2027-01-21T10:00:00Z",
  revoked_at: null,
  uses: 0,
  last_used_at: null,
};

function api(routes: Parameters<typeof mockFetch>[0]) {
  const mock = mockFetch(routes);
  return { mock, api: new ApiClient({ token: "t", fetchImpl: mock.fetch }) };
}

function card(over: Partial<AgentProposal> = {}): AgentProposal {
  return {
    id: "p1",
    task_id: "t1",
    kind: "sheet_edit",
    node: "sheets",
    capability: "sheets.edit",
    input: { id: "s1", edits: [] },
    reason: "Kapo 2, wie verlangt",
    effect: "e",
    who_notices: "w",
    way_back: "b",
    evidence: [],
    preview: "-a\n+b",
    hash: "h",
    status: "executed",
    expires_at: null,
    decided_at: null,
    created_at: null,
    result: {
      ok: true,
      output: { sheet: "s1", title: "Probe", title_before: "Probe", version: 4, before: 3 },
      scope: { id: "c1", message: 7 },
    },
    ...over,
  };
}

const show = (p: AgentProposal, client: ApiClient) =>
  render(<ProposalCard api={client} proposal={p} onChanged={() => undefined} />);

describe("SheetScopeCard", () => {
  it("shows what is and is not covered before the click, and takes the scope back", async () => {
    const { mock, api: client } = api({
      "GET /api/sheet-scope": { scope: null, days: 30, covers: 2 },
      "POST /api/sheet-scope": { scope: SCOPE, days: 30, covers: 2 },
      "POST /api/sheet-scope/revoke": { scope: null, days: 30, covers: 2 },
    });
    render(<SheetScopeCard api={client} />);
    const give = await screen.findByRole("button", { name: t("give", { count: 30 }) });
    for (const said of ["notCovered", "cases.named", "cases.goOn", "cases.handed", "cases.spoken"])
      expect(screen.getByText(t(said))).toBeTruthy();
    fireEvent.click(give);
    fireEvent.click(await screen.findByRole("button", { name: t("revoke") }));
    expect(await screen.findByRole("button", { name: t("give", { count: 30 }) })).toBeTruthy();
    expect(mock.calls.map((c) => c.method)).toEqual(["GET", "POST", "POST"]);
    expect(mock.calls[1]?.body).toEqual({ covers: 2 });
  });

  it("says what a permission from before leaves out, and widens it only by a click", async () => {
    const { mock, api: client } = api({
      "GET /api/sheet-scope": { scope: { ...SCOPE, covers: 1 }, days: 30, covers: 2 },
      "POST /api/sheet-scope": { scope: SCOPE, days: 30, covers: 2 },
    });
    render(<SheetScopeCard api={client} />);
    expect(await screen.findByText(t("older"))).toBeTruthy();
    expect(screen.getByRole("button", { name: t("revoke") })).toBeTruthy();
    expect(mock.calls).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: t("widen", { count: 30 }) }));
    await waitFor(() => expect(screen.queryByText(t("older"))).toBeNull());
    expect(mock.calls[1]?.body).toEqual({ covers: 2 });
  });
});

describe("a saved sheet change on its card", () => {
  it("is undone by restoring the version before it, on the version it made", async () => {
    const { mock, api: client } = api({
      "GET /api/sheets/s1/history": { versions: [{ number: 4, restored_from: null }] },
      "POST /api/sheets/s1/history/3/restore": { id: "s1" },
    });
    show(card(), client);
    expect(screen.getByText(t("savedBadge"))).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: t("undo") }));
    expect(await screen.findByText(t("undone"))).toBeTruthy();
    expect(mock.calls.find((c) => c.method === "POST")?.body).toEqual({ base_version: 4 });
    expect(screen.queryByRole("button", { name: t("undo") })).toBeNull();
  });

  it.each([
    ["undone", [{ number: 5, restored_from: 3 }]],
    ["moved", [{ number: 5, restored_from: null }]],
    ["moved", [{ number: 6, restored_from: 3 }]],
  ])("offers no undo when the sheet moved on (%s)", async (said, versions) => {
    const { api: client } = api({ "GET /api/sheets/s1/history": { versions } });
    show(card(), client);
    expect(await screen.findByText(t(said))).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("undo") })).toBeNull();
  });

  it("says so when the sheet changes between the look and the click", async () => {
    const { api: client } = api({
      "GET /api/sheets/s1/history": { versions: [{ number: 4, restored_from: null }] },
      "POST /api/sheets/s1/history/3/restore": () =>
        jsonResponse({ detail: { code: "sheet_changed", message: "m" } }, 409),
    });
    show(card(), client);
    fireEvent.click(await screen.findByRole("button", { name: t("undo") }));
    expect(await screen.findByText(t("moved"))).toBeTruthy();
  });

  it("shows what was heard only for a spoken request", async () => {
    const routes = {
      "GET /api/sheets/s1/history": { versions: [{ number: 4, restored_from: null }] },
    };
    const p = card();
    const heard = "setz bei Probe den Kapo auf 2";
    const spoken = card({
      result: { ...p.result, ok: true, scope: { id: "c1", message: 7, heard } },
    });
    const first = show(spoken, api(routes).api);
    expect(screen.getByText(t("heard", { text: heard }))).toBeTruthy();
    await screen.findByRole("button", { name: t("undo") });
    first.unmount();
    show(p, api(routes).api);
    await screen.findByRole("button", { name: t("undo") });
    expect(screen.queryByText(/setz bei Probe/)).toBeNull();
  });

  it("keeps the ordinary buttons on a change that waits", async () => {
    const { mock, api: client } = api({});
    show(card({ status: "pending", result: null }), client);
    expect(await screen.findByRole("button", { name: i18n.t("sheetChange.apply") as string })).toBeTruthy();
    // it reads what the change does, never the history an undo needs
    await waitFor(() => expect(mock.calls.map((c) => c.url)).toEqual(["/api/sheets/proposed/p1"]));
  });
});

it("names the days on the button of a proposed scope", () => {
  const { api: client } = api({});
  show(card({ kind: "sheet_scope", input: { days: 30 }, preview: "", status: "pending", result: null }), client);
  expect(screen.getByRole("button", { name: t("give", { count: 30 }) })).toBeTruthy();
});
