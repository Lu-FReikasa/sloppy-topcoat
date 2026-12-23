import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { KnowledgeBasePage, pageTemplate } from "./KnowledgeBasePage";

const summary = {
  name: "node-a",
  kind: "profile",
  title: "Node A — the storage host",
  aliases: ["alpha"],
  depends_on: ["router-x"],
  verified_on: "2026-12-17",
  verified_how: "live",
  scope: "open",
  version: 2,
  stale: false,
  updated_at: null,
};
const rule = {
  ...summary,
  name: "dns-to-proxy",
  kind: "rule",
  title: "DNS",
  aliases: [],
  depends_on: [],
  verified_how: "doc",
  verified_on: null,
  stale: true,
};
const text =
  "# Node A — the storage host\nname: node-a · kind: profile · verified: 2026-12-17 live\n\nRuns 2.\n";

describe("KnowledgeBasePage", () => {
  it("starts a new page from a header the hub can read", () => {
    const t = pageTemplate("2026-12-17");
    expect(t.split("\n")[1]).toContain("kind: profile");
    expect(t.split("\n")[1]).toContain("verified: 2026-12-17 live");
  });

  it("lists pages by kind, marks unchecked ones, and saves an edit with its reason", async () => {
    const mock = mockFetch({
      "GET /api/kb/pages": () => jsonResponse({ pages: [summary, rule] }),
      "GET /api/kb/pages/node-a": () =>
        jsonResponse({ ...summary, text, dependents: [] }),
      "POST /api/kb/changes": () =>
        jsonResponse({
          change: {
            id: 5,
            at: null,
            author: "lu",
            kind: "edit",
            reason: "checked",
            pages: [
              {
                name: "node-a",
                version: 3,
                deleted: false,
                created: false,
                diff: ["-Runs 2.", "+Runs 3."],
              },
            ],
          },
          warnings: ["node-a: depends on 'router-x', which has no page yet"],
        }),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<KnowledgeBasePage api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "node-a" }));
    expect((await screen.findByTestId("kb-view")).textContent).toContain(
      "Runs 2.",
    );
    // the rule was taken over unchecked
    expect(
      screen.getByRole("button", { name: "dns-to-proxy" }).parentElement
        ?.textContent,
    ).toMatch(/unchecked|ungeprüft/);
    fireEvent.click(screen.getByRole("button", { name: /Edit|Bearbeiten/ }));
    const editor = await screen.findByTestId("kb-editor");
    fireEvent.change(editor.querySelector("textarea")!, {
      target: { value: text.replace("Runs 2.", "Runs 3.") },
    });
    // no reason, no change
    fireEvent.click(
      screen.getByRole("button", { name: /Save change|Änderung speichern/ }),
    );
    expect((await screen.findByRole("alert")).textContent).toBeTruthy();
    expect(mock.calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.change(screen.getByLabelText(/Reason|Grund/), {
      target: { value: "checked" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Save change|Änderung speichern/ }),
    );
    await waitFor(() =>
      expect(mock.calls.some((c) => c.method === "POST")).toBe(true),
    );
    const post = mock.calls.find((c) => c.method === "POST")!;
    expect(post.body).toEqual({
      reason: "checked",
      kind: "edit",
      pages: [{ name: "node-a", text: text.replace("Runs 2.", "Runs 3.") }],
    });
    expect((await screen.findByTestId("kb-warning")).textContent).toContain(
      "router-x",
    );
  });

  it("puts commas between the pages a page depends on and is needed by", async () => {
    const mock = mockFetch({
      "GET /api/kb/pages": () => jsonResponse({ pages: [summary] }),
      "GET /api/kb/pages/node-a": () =>
        jsonResponse({ ...summary, depends_on: ["router-x", "node-b"], text, dependents: ["photos", "mail"] }),
    });
    render(<KnowledgeBasePage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    fireEvent.click(await screen.findByRole("button", { name: "node-a" }));
    const view = await screen.findByTestId("kb-view");
    expect(view.textContent).toContain("router-x, node-b ");
    expect(view.textContent).toContain("photos, mail");
  });
});
