import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { ApiClient, RESEARCH_STATUSES, type ResearchRun } from "../api/client";
import { mockFetch } from "../test/mockFetch";
import { ResearchPage } from "./ResearchPage";

describe("ResearchPage", () => {
  it("starts a research from a question and shows how far it is and where its report is", async () => {
    let runs: ResearchRun[] = [
      { id: "r0", question: "Alt", status: "ok", progress: null, error: null, report_id: "rep1" },
    ];
    const mock = mockFetch({
      "GET /api/research/runs": () => new Response(JSON.stringify({ runs }), { headers: { "Content-Type": "application/json" } }),
      "POST /api/research/runs": () => {
        const run: ResearchRun = { id: "r1", question: "Pixel-Animationen?", status: "running", progress: "Recherche läuft: 0 von 3 Blöcken fertig. Jetzt: agent", error: null, report_id: null };
        runs = [run, ...runs];
        return new Response(JSON.stringify(run), { status: 202, headers: { "Content-Type": "application/json" } });
      },
    });
    render(<ResearchPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    expect(await screen.findByRole("button", { name: "Bericht öffnen" })).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Pixel-Animationen?" } });
    fireEvent.click(screen.getByRole("button", { name: "Recherche starten" }));
    expect(await screen.findByText(/0 von 3 Blöcken/)).toBeTruthy();
    await waitFor(() => expect(screen.getAllByTestId("research-run")).toHaveLength(2));
    expect(mock.calls.find((c) => c.method === "POST")?.body).toEqual({ question: "Pixel-Animationen?" });
  });

  it("words a known failure in the person's language and shows the hub's text for any other", async () => {
    const runs: ResearchRun[] = [
      {
        id: "r1", question: "A", status: "failed", progress: null, report_id: null,
        error: "agent failed: no valid action from the model 3 times in a row",
        error_code: "no_valid_action", error_args: { n: "3" },
      },
      { id: "r2", question: "B", status: "failed", progress: null, report_id: null, error: "node gone" },
    ];
    const mock = mockFetch({
      "GET /api/research/runs": () => new Response(JSON.stringify({ runs }), { headers: { "Content-Type": "application/json" } }),
    });
    render(<ResearchPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    expect(
      await screen.findByText("Nicht fertig geworden: das Modell hat 3-mal hintereinander keine brauchbare Antwort gegeben"),
    ).toBeTruthy();
    expect(screen.getByText("Nicht fertig geworden: node gone")).toBeTruthy();
  });

  it("offers a failed run again with its question in the form, and takes an ended run off the list (#622)", async () => {
    let runs: ResearchRun[] = [
      { id: "r1", question: "Warum ist der Himmel blau?", status: "failed", progress: null, report_id: null, error: "node gone" },
      { id: "r2", question: "Läuft", status: "running", progress: null, report_id: null, error: null },
    ];
    const mock = mockFetch({
      "GET /api/research/runs": () => new Response(JSON.stringify({ runs }), { headers: { "Content-Type": "application/json" } }),
      "DELETE /api/research/runs/r1": () => {
        runs = runs.filter((r) => r.id !== "r1");
        return new Response(JSON.stringify({ removed: true }), { headers: { "Content-Type": "application/json" } });
      },
    });
    render(<ResearchPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Noch einmal versuchen" }));
    const box = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(box.value).toBe("Warum ist der Himmel blau?");
    expect(document.activeElement).toBe(box);
    // only the ended run can be removed; the running one is stopped instead
    expect(screen.getAllByRole("button", { name: "Aus der Liste nehmen" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Aus der Liste nehmen" }));
    await waitFor(() => expect(screen.getAllByTestId("research-run")).toHaveLength(1));
    expect(mock.calls.some((c) => c.method === "DELETE" && c.url.endsWith("/api/research/runs/r1"))).toBe(true);
  });

  it("words a finished run as done and a stopped one as stopped, not as failures (#860)", async () => {
    const runs: ResearchRun[] = [
      { id: "r1", question: "Fertig", status: "ok", progress: null, error: null, report_id: "rep1" },
      { id: "r2", question: "Angehalten", status: "stopped", progress: null, error: null, report_id: null },
    ];
    const mock = mockFetch({
      "GET /api/research/runs": () => new Response(JSON.stringify({ runs }), { headers: { "Content-Type": "application/json" } }),
    });
    render(<ResearchPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
    expect(await screen.findByText("Fertig. Der Bericht liegt in den Ergebnissen.")).toBeTruthy();
    expect(screen.getByText("Abgebrochen.")).toBeTruthy();
    expect(screen.queryByText(/Nicht fertig geworden/)).toBeNull();
  });

  it("checks the status words the hub's contract names for a research run (#860)", () => {
    const contract = JSON.parse(readFileSync(resolve(__dirname, "../../../proto/api/openapi.json"), "utf8")) as {
      components: { schemas: { ResearchRun: { properties: { status: { enum?: string[] } } } } };
    };
    const words = contract.components.schemas.ResearchRun.properties.status.enum;
    expect(words ? [...words].sort() : words).toEqual([...RESEARCH_STATUSES].sort());
  });
});
