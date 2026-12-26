import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { lineClass, PolicyHistoryPanel } from "./PolicyHistoryPanel";

const changes = [
  {
    id: 7,
    at: "2026-12-17T01:00:00+00:00",
    by: "lu",
    kind: "house",
    reason: "node-a=m1 — keeps its model",
    diff: [
      "@@ -1,2 +1,1 @@",
      ' house.node-a = "m1"',
      '-on_demand = ["node-a"]',
    ],
  },
  {
    id: 3,
    at: "2026-12-10T01:00:00+00:00",
    by: null,
    kind: "start",
    reason: "history begins",
    diff: [
      "@@ -0,0 +1,2 @@",
      '+house.node-a = "m1"',
      '+on_demand = ["node-a"]',
    ],
  },
];

describe("PolicyHistoryPanel", () => {
  it("marks added and removed lines", () => {
    expect(lineClass("+a = 1")).toBe("diff-add");
    expect(lineClass("-a = 1")).toBe("diff-del");
    expect(lineClass(" a = 1")).toBeUndefined();
  });

  it("lists who changed what and why, and restores an older state with a reason", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const mock = mockFetch({
      "GET /api/scheduling/policy-history?pauses=false": () =>
        jsonResponse({ changes }),
      "POST /api/scheduling/policy-history/3/restore?reason=back%20to%20on%20demand":
        () => jsonResponse({ changes }),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const restored = vi.fn();
    window.addEventListener("node-policy-replaced", restored); // the other cards read again
    render(<PolicyHistoryPanel api={api} />);
    const [first, second] = (await screen.findAllByTestId("policy-change")) as [
      HTMLElement,
      HTMLElement,
    ];
    expect(first.textContent).toContain("keeps its model");
    expect(first.querySelector(".diff-del")?.textContent).toBe(
      '-on_demand = ["node-a"]',
    );
    // the newest change is the current state: nothing to restore there
    expect(within(first).queryByRole("button")).toBeNull();
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "back to on demand" },
    });
    fireEvent.click(within(second).getByRole("button"));
    await waitFor(() => expect(restored).toHaveBeenCalled());
    expect(mock.calls.some((c) => c.method === "POST")).toBe(true);
  });
});
