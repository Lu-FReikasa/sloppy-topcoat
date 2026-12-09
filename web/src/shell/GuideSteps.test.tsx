import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { mockFetch } from "../test/mockFetch";
import type { AgentProposal, GuidePlan } from "../types";
import { HIDDEN } from "./GuideSteps";
import { Proposals } from "../agent/Proposals";

const SETTINGS = {
  process: "SystemSettings.exe",
  class: "ApplicationFrameWindow",
};

const PLAN: GuidePlan = {
  v: 1,
  steps: [
    {
      open: { kind: "settings", page: "display" },
      target: {
        window: SETTINGS,
        path: [
          {
            control_type: "Button",
            name: "Erweiterte \u00adAnzeige\u202e\u{e0041}",
          },
        ],
      },
      say: "Klicke auf Erweiterte Anzeige.",
      expect: { kind: "gone" },
    },
    {
      target: {
        window: SETTINGS,
        path: [{ control_type: "ToggleSwitch", name: "HDR" }],
      },
      say: "Schalte HDR ein.",
      expect: { kind: "toggled", state: "on" },
    },
  ],
};

function guide(over: Partial<AgentProposal> = {}): AgentProposal {
  return {
    id: "g1",
    task_id: "t1",
    node: "node-amd",
    capability: "desktop.guide",
    input: { plan: PLAN },
    reason: "you asked how to switch HDR on (E1)",
    effect: "frames each step on your screen; changes nothing",
    who_notices: "only you",
    way_back: "Stop on this card or Ctrl+Alt+Esc",
    evidence: ["E1"],
    hash: "a".repeat(64),
    status: "pending",
    expires_at: "2026-12-06T16:00:00Z",
    decided_at: null,
    result: null,
    created_at: "2026-12-06T15:30:00Z",
    ...over,
  };
}

function setup(routes: Record<string, unknown>, p: AgentProposal) {
  const mock = mockFetch(routes);
  const onChanged = vi.fn();
  render(
    <Proposals
      api={new ApiClient({ token: "t", fetchImpl: mock.fetch })}
      question="Wie schalte ich HDR ein?"
      proposals={[p]}
      onChanged={onChanged}
    />,
  );
  return { mock, onChanged };
}

const running = (events: NonNullable<AgentProposal["result"]>["guide"]) =>
  guide({
    status: "executed",
    result: {
      ok: true,
      output: { started: true, guide: "ab-1" },
      guide: events,
    },
  });

describe("a guide on its card", () => {
  it("shows every step in words, not the plan's JSON, and offers Show me", () => {
    setup({}, guide({ guide_sensitive: [] }));
    expect(screen.getByText("Klicke auf Erweiterte Anzeige.")).toBeTruthy();
    expect(screen.getByText("Öffnet die Einstellungen: display")).toBeTruthy();
    // the name copied from the program loses the characters that turn or hide text
    expect(
      screen.getByText("Button „Erweiterte Anzeige“ in SystemSettings.exe"),
    ).toBeTruthy();
    expect(screen.getByText(/es eingeschaltet ist/)).toBeTruthy();
    expect(screen.queryByText(/"steps"/)).toBeNull();
    expect(screen.getByRole("button", { name: "Zeig es mir" })).toBeTruthy();
  });

  it("warns on a page that changes how the PC is secured", () => {
    setup(
      {},
      guide({ guide_sensitive: [{ page: "windowsupdate", why: "updates" }] }),
    );
    expect(screen.getByRole("note").textContent).toContain("windowsupdate");
  });

  it("follows the steps and lets the person stop or skip", async () => {
    const { mock, onChanged } = setup(
      { "POST /api/agent/proposals/g1/guide": { ok: true } },
      running({
        id: "ab-1",
        ended: false,
        events: [
          { n: 1, step: 0, state: "done" },
          { n: 2, step: 1, state: "active", offscreen: true },
        ],
      }),
    );
    expect(screen.getByText("Erledigt")).toBeTruthy();
    expect(screen.getByText("Jetzt")).toBeTruthy();
    expect(screen.getByText(/Scroll, um es zu finden/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Beenden" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    const post = mock.calls.find((c) => c.method === "POST");
    expect(post?.url).toBe("/api/agent/proposals/g1/guide");
    expect(post?.body).toEqual({ do: "stop" });
  });

  it("offers no buttons once the guide is over and says how it went", () => {
    setup(
      {},
      running({
        id: "ab-1",
        ended: true,
        events: [
          { n: 1, step: 0, state: "done" },
          {
            n: 2,
            step: 1,
            state: "stopped",
            reason: "stop_key",
            offscreen: true,
          },
        ],
      }),
    );
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText(/1 von 2 Schritten erledigt/)).toBeTruthy();
    // a step that is over no longer asks the person to scroll to it
    expect(screen.queryByText(/Scroll, um es zu finden/)).toBeNull();
    expect(screen.getByText("Mit Strg+Alt+Esc beendet.")).toBeTruthy();
  });

  it("says why the PC did not start it", () => {
    setup(
      {},
      guide({
        status: "executed",
        result: {
          ok: true,
          output: { started: false, refused: { code: "denied_target" } },
        },
      }),
    );
    expect(screen.getByRole("alert").textContent).toContain("denied_target");
  });
});

describe("the characters a card hides", () => {
  it("are exactly the ones a step's line refuses (guide.schema.json)", () => {
    const schema = JSON.parse(
      readFileSync(
        resolve(process.cwd(), "../proto/desktop/guide.schema.json"),
        "utf8",
      ),
    ) as { $defs: { step: { properties: { say: { pattern: string } } } } };
    const line = new RegExp(schema.$defs.step.properties.say.pattern, "u");
    const hidden = new RegExp(HIDDEN.source, "u");
    const wrong: string[] = [];
    for (let c = 0; c <= 0x10ffff; c++) {
      if (c >= 0xd800 && c <= 0xdfff) continue;
      const ch = String.fromCodePoint(c);
      if (line.test(ch) === hidden.test(ch)) wrong.push(c.toString(16));
    }
    expect(wrong).toEqual([]);
  });
});
