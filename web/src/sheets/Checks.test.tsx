import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import { Checks } from "./Checks";

const option = (index: number, keep: boolean) => ({ index, label: `Verse ${index + 1}`, line: `line ${index + 1}`, sung: null, keep });

describe("Checks", () => {
  afterEach(cleanup);

  it("says what is doubtful and nothing when there is nothing", () => {
    const { container, rerender } = render(<Checks checks={[]} choice={null} onKeep={vi.fn()} busy={false} />);
    expect(container.textContent).toBe("");
    rerender(<Checks checks={[{ code: "lyrics_differ", detail: ["silver → golden"] }]} choice={null} onKeep={vi.fn()} busy={false} />);
    expect(screen.getByTestId("sheet-checks").textContent).toContain("silver → golden");
  });

  it("lets the person pick the verses that stay, or keep all", () => {
    const onKeep = vi.fn();
    const choice = { recordings: 0, verses: [option(0, true), option(1, true), option(2, false)] };
    render(<Checks checks={[{ code: "many_verses", detail: ["3"] }]} choice={choice} onKeep={onKeep} busy={false} />);
    fireEvent.click(screen.getByRole("checkbox", { name: /line 2/ }));
    fireEvent.click(screen.getByRole("button", { name: /Keep the ticked|Nur angehakte/ }));
    expect(onKeep).toHaveBeenLastCalledWith([0]);
    fireEvent.click(screen.getByRole("button", { name: /Keep all|Alle behalten/ }));
    expect(onKeep).toHaveBeenLastCalledWith([0, 1, 2]);
  });

  it("says in words why the sources were ruled out", () => {
    render(<Checks checks={[{ code: "unverified", detail: ["other_artist", "version:live"] }]} choice={null} onKeep={vi.fn()} busy={false} />);
    const said = screen.getByTestId("sheet-checks").textContent;
    expect(said).toMatch(/another artist|anderer Interpret/);
    expect(said).not.toContain("other_artist");
    expect(said).not.toContain("version:live");
  });

  it("ticks afresh when the verses moved, and waits for the answer", () => {
    const onKeep = vi.fn();
    const at = (from: number) => ({ recordings: 0, verses: [0, 1, 2].map((n) => ({ ...option(from + n, true), line: `line ${n}` })) });
    const checks = [{ code: "many_verses", detail: ["3"] }];
    const { rerender } = render(<Checks checks={checks} choice={at(0)} onKeep={onKeep} busy={false} />);
    rerender(<Checks checks={checks} choice={at(1)} onKeep={onKeep} busy={false} />);
    fireEvent.click(screen.getByRole("button", { name: /Keep the ticked|Nur angehakte/ }));
    expect(onKeep).toHaveBeenLastCalledWith([1, 2, 3]);
    rerender(<Checks checks={checks} choice={at(1)} onKeep={onKeep} busy />);
    for (const b of screen.getAllByRole("button")) expect((b as HTMLButtonElement).disabled).toBe(true);
  });
});
