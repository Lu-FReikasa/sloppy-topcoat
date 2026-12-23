import { act, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { mockFetch } from "../test/mockFetch";
import type { AgentProposal } from "../types";
import { ProposalCard } from "./ProposalCard";
import { drawTrustedSurfacesInPlace, TrustedSurface } from "./TrustedSurface";
import { TRUSTED_CSS } from "./trustedStyle";

const proposal: AgentProposal = {
  id: "p1",
  task_id: "t1",
  node_id: "n1",
  node: "node-amd",
  capability: "docker.restart",
  input: { container: "web" },
  reason: "Der Container hängt",
  effect: "Startet web neu",
  who_notices: "Wer die Seite gerade nutzt",
  way_back: "Keiner nötig",
  status: "pending",
  created_at: "2026-12-09T10:00:00Z",
  expires_at: "2026-12-09T11:00:00Z",
} as unknown as AgentProposal;

/** A hostile theme as the desktop draws it: nested under the desktop root, element selectors too. */
function themed(ui: React.ReactElement) {
  return render(
    <div className="dt-root">
      <style>{`.dt-root dl, .dt-root button, .dt-root * { display: none !important; color: transparent !important; }`}</style>
      {ui}
    </div>,
  );
}

describe("a trusted surface (#856, D113)", () => {
  beforeEach(() => drawTrustedSurfacesInPlace(false));
  afterEach(() => drawTrustedSurfacesInPlace(true));

  it("draws its content in a shadow root of its own, with its own stylesheet first", async () => {
    const { container } = themed(
      <TrustedSurface>
        <p>Was ein Klick tut</p>
      </TrustedSurface>,
    );
    const host = container.querySelector(
      "[data-trusted-surface]",
    ) as HTMLElement;
    await waitFor(() =>
      expect(host.shadowRoot?.querySelector(".trusted p")).not.toBeNull(),
    );
    const shadow = host.shadowRoot as ShadowRoot;
    expect(shadow.firstElementChild?.tagName).toBe("STYLE");
    expect(shadow.firstElementChild?.textContent).toBe(TRUSTED_CSS);
    // the page's selectors (the theme's) do not reach into it
    expect(container.querySelector("p")).toBeNull();
    expect(host.childElementCount).toBe(0);
  });

  it("keeps an approval card's facts and buttons out of the theme's selectors, and they still work", async () => {
    const mock = mockFetch({
      "POST /api/agent/proposals/p1/execute": () =>
        new Response(JSON.stringify({ ...proposal, status: "executed" }), {
          headers: { "Content-Type": "application/json" },
        }),
    });
    let changed = 0;
    const { container } = themed(
      <ProposalCard
        api={new ApiClient({ token: "t", fetchImpl: mock.fetch })}
        proposal={proposal}
        onChanged={() => changed++}
      />,
    );
    const host = container.querySelector(
      "[data-trusted-surface]",
    ) as HTMLElement;
    await waitFor(() =>
      expect(
        host.shadowRoot?.querySelector("dl.proposal-facts"),
      ).not.toBeNull(),
    );
    const shadow = host.shadowRoot as ShadowRoot;
    // nothing of the card is in the page's own tree, where `.dt-root dl` or `button` would match
    expect(container.querySelector("dl, button, article")).toBeNull();
    const facts = shadow.querySelector("dl.proposal-facts")?.textContent ?? "";
    expect(facts).toContain("Der Container hängt");
    expect(facts).toContain("Keiner nötig");
    const buttons = [...shadow.querySelectorAll("button")].map(
      (b) => b.textContent,
    );
    expect(buttons).toEqual(["Ausführen", "Ablehnen"]);
    await act(async () => {
      fireEvent.click(
        shadow.querySelector("button.primary") as HTMLButtonElement,
      );
    });
    await waitFor(() => expect(changed).toBe(1));
    expect(mock.calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST /api/agent/proposals/p1/execute",
    ]);
  });

  it("resets the host against the page, and reads no theme token", () => {
    // `!important` inside the shadow tree wins over the page's `!important` on the host
    for (const rule of [
      "all: initial !important",
      "display: grid !important", // a grid has no ::first-line / ::first-letter a theme could style
      "visibility: visible !important",
      "opacity: 1 !important",
      "transform: none !important",
    ])
      expect(TRUSTED_CSS).toContain(rule);
    // the host's own ::before / ::after are the page's to style: switched off from inside
    expect(TRUSTED_CSS).toMatch(
      /:host::before,\s*:host::after\s*\{\s*content: none !important;/,
    );
    // no custom property at all: a page-wide @property could re-register any name and void it
    expect(TRUSTED_CSS).not.toMatch(/var\(|--[\w-]+\s*:/);
    // only generic font families: a page-wide @font-face can take any named one
    const families = [
      ...TRUSTED_CSS.matchAll(/font-family:\s*([^;]+);/g),
    ].flatMap((m) => (m[1] ?? "").split(",").map((f) => f.trim()));
    expect(families.length).toBeGreaterThan(1);
    expect(
      families.every((f) =>
        ["system-ui", "sans-serif", "monospace"].includes(f),
      ),
    ).toBe(true);
    // marks on text come down from the page into the tree: each is written out, in both palettes
    for (const mark of ["selection", "spelling-error", "grammar-error"])
      expect(
        TRUSTED_CSS.split(`.trusted::${mark},\n.trusted *::${mark} {`),
      ).toHaveLength(3);
    // both palettes are there
    expect(TRUSTED_CSS).toContain("@media (prefers-color-scheme: dark)");
    expect(TRUSTED_CSS).toContain("color-scheme: light;");
  });
});
