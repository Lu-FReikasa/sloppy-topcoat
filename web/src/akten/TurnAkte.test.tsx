import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { createHubEvents } from "../data/hubEvents";
import i18n from "../i18n";
import { mockFetch } from "../test/mockFetch";
import {
  AkteProposal,
  chipsToShow,
  TurnChip,
  useTurnFilings,
} from "./TurnAkte";
import type { AktenBoard as Board, TurnFiling } from "./types";

afterEach(cleanup);
beforeEach(async () => {
  await i18n.changeLanguage("en");
});

const CONV = "c0ffee00-0000-4000-8000-000000000001";
const BACKUP = "b4c0ffee-0000-4000-8000-000000000002";
const MEDIA = "b4c0ffee-0000-4000-8000-000000000003";
const MESSAGE = 7;

function filing(over: Partial<TurnFiling> = {}): TurnFiling {
  return {
    message_id: MESSAGE,
    state: "filed",
    by: "routing",
    project_id: BACKUP,
    title: "Backup",
    ablage: "Homelab",
    change_set_id: null,
    ...over,
  };
}

const HOMELAB = "b4c0ffee-0000-4000-8000-000000000004";

const BOARD: Board = {
  areas: [{ id: HOMELAB, title: "Homelab", ablage: null, change_set_id: null }],
  new: [
    {
      id: null,
      title: "Jellyfin buffering",
      ablage: "Media",
      change_set_id: "cs1",
    },
  ],
  working: [
    { id: BACKUP, title: "Backup", ablage: "Homelab", change_set_id: null },
  ],
  waiting: [
    { id: MEDIA, title: "Jellyfin", ablage: "Media", change_set_id: null },
  ],
  done: [],
};

function client(routes: Record<string, unknown>) {
  const mock = mockFetch({ "GET /api/akten/board": BOARD, ...routes });
  return {
    api: new ApiClient({ token: "t", fetchImpl: mock.fetch }),
    calls: mock.calls,
  };
}

const PUT = `PUT /api/conversations/${CONV}/akten/${MESSAGE}`;

describe("TurnChip", () => {
  it("files a suggested turn only on the person's click", async () => {
    const { api, calls } = client({ [PUT]: filing({ by: "person" }) });
    const seen: TurnFiling[] = [];
    render(
      <TurnChip
        api={api}
        conversationId={CONV}
        filing={filing({ state: "suggested" })}
        onChanged={(f) => seen.push(f)}
      />,
    );
    expect(screen.getByText("Belongs in Homelab › Backup?")).toBeTruthy();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Continue here" }));
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
      project_id: BACKUP,
    });
  });

  it("refiles a filed turn into an Ablage, another open Akte or none", async () => {
    const { api, calls } = client({
      [PUT]: filing({ project_id: MEDIA, title: "Jellyfin" }),
    });
    render(
      <TurnChip
        api={api}
        conversationId={CONV}
        filing={filing()}
        onChanged={() => undefined}
      />,
    );
    expect(screen.getByText("Continues in Homelab › Backup")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Continue elsewhere" }));
    const select = await screen.findByRole("combobox", {
      name: "Choose a place",
    });
    await waitFor(() =>
      expect((select as HTMLSelectElement).disabled).toBe(false),
    );
    // the Akte it is in is not offered again; "Nowhere" is
    const labels = [...(select as HTMLSelectElement).options].map(
      (o) => o.text,
    );
    expect(labels).toEqual([
      "Choose a place",
      "Homelab",
      "Media › Jellyfin",
      "Nowhere",
    ]);
    fireEvent.change(select, { target: { value: MEDIA } });
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
        project_id: MEDIA,
      }),
    );
  });

  it("takes a filing the hub made back with one click, not one the person made", async () => {
    const { api, calls } = client({
      [PUT]: filing({ state: "none", project_id: null }),
    });
    const { rerender } = render(
      <TurnChip
        api={api}
        conversationId={CONV}
        filing={filing()}
        onChanged={() => undefined}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
        project_id: null,
      }),
    );
    rerender(
      <TurnChip
        api={api}
        conversationId={CONV}
        filing={filing({ by: "person" })}
        onChanged={() => undefined}
      />,
    );
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("says when filing failed", async () => {
    const { api } = client({});
    render(
      <TurnChip
        api={api}
        conversationId={CONV}
        filing={filing({ state: "suggested" })}
        onChanged={() => undefined}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Continue here" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});

describe("chipsToShow", () => {
  const at = (id: number, project: string | null, state = "filed") =>
    [
      id,
      filing({
        message_id: id,
        project_id: project,
        state: state as TurnFiling["state"],
      }),
    ] as const;

  it("shows a place where the conversation moves to it, and always the newest", () => {
    const filings = new Map([
      at(1, BACKUP),
      at(2, BACKUP),
      at(3, null, "none"),
      at(4, BACKUP),
      at(5, MEDIA),
      at(6, MEDIA),
    ]);
    expect([...chipsToShow([1, 2, 3, 4, 5, 6], filings)]).toEqual([1, 5, 6]);
  });

  it("keeps a create card out, which says its place itself", () => {
    const filings = new Map([at(1, BACKUP), at(2, null, "proposed")]);
    expect([...chipsToShow([1, 2], filings)]).toEqual([1]);
    expect(chipsToShow([], new Map()).size).toBe(0);
  });
});

describe("AkteProposal", () => {
  const proposed = filing({
    state: "proposed",
    project_id: null,
    title: "Jellyfin buffering",
    ablage: "Media",
    change_set_id: "cs1",
  });

  it("creates the Akte only through the create card's apply", async () => {
    const { api, calls } = client({
      "POST /api/project/changesets/cs1/apply": {
        id: "cs1",
        status: "applied",
      },
    });
    let decided = 0;
    render(
      <AkteProposal
        api={api}
        filing={proposed}
        onDecided={() => (decided += 1)}
      />,
    );
    expect(screen.getByText("Jellyfin buffering")).toBeTruthy();
    expect(calls).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(decided).toBe(1));
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST /api/project/changesets/cs1/apply",
    ]);
  });

  it("refuses the card on Not now", async () => {
    const { api, calls } = client({
      "POST /api/project/changesets/cs1/refuse": {
        id: "cs1",
        status: "refused",
      },
    });
    let decided = 0;
    render(
      <AkteProposal
        api={api}
        filing={proposed}
        onDecided={() => (decided += 1)}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Not now" }));
    await waitFor(() => expect(decided).toBe(1));
    expect(calls[0]?.url).toBe("/api/project/changesets/cs1/refuse");
  });

  it("shows nothing for a filing without a card", () => {
    const { api } = client({});
    const { container } = render(
      <AkteProposal api={api} filing={filing()} onDecided={() => undefined} />,
    );
    expect(container.innerHTML).toBe("");
  });
});

it("reads the places again when the hub filed a turn of this conversation on its own", async () => {
  const events = createHubEvents();
  let state: TurnFiling["state"] = "suggested";
  const conversationAkten = vi.fn(() =>
    Promise.resolve({
      filings: [filing({ state })],
    }),
  );
  const api = { conversationAkten } as unknown as ApiClient;
  const { result } = renderHook(() => useTurnFilings(api, "c1", "v", events));
  await waitFor(() => expect(result.current.filings.get(7)?.state).toBe("suggested"));
  state = "filed";
  const told = (conversation_id: string) =>
    act(() =>
      events.publish({
        event: "turn_filed",
        data: JSON.stringify({ conversation_id, message_id: 7 }),
      }),
    );
  told("another");
  expect(conversationAkten).toHaveBeenCalledTimes(1);
  told("c1");
  await waitFor(() => expect(result.current.filings.get(7)?.state).toBe("filed"));
});
