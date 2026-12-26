import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import { Checks } from "./Checks";

const option = (index: number, keep: boolean) => ({ index, label: `Verse ${index + 1}`, line: `line ${index + 1}`, sung: null, keep });

describe("Checks", () => {
  afterEach(cleanup);

  it("says what is doubtful and nothing when there is nothing", () => {
    const { container, rerender } = render(<Checks checks={[]} choice={null} onKeep={vi.fn()} />);
    expect(container.textContent).toBe("");
    rerender(<Checks checks={[{ code: "lyrics_differ", detail: ["silver → golden"] }]} choice={null} onKeep={vi.fn()} />);
    expect(screen.getByTestId("sheet-checks").textContent).toContain("silver → golden");
  });

  it("lets the person pick the verses that stay, or keep all", () => {
    const onKeep = vi.fn();
    const choice = { recordings: 0, verses: [option(0, true), option(1, true), option(2, false)] };
    render(<Checks checks={[{ code: "many_verses", detail: ["3"] }]} choice={choice} onKeep={onKeep} />);
    fireEvent.click(screen.getByRole("checkbox", { name: /line 2/ }));
    fireEvent.click(screen.getByRole("button", { name: /Keep the ticked|Nur angehakte/ }));
    expect(onKeep).toHaveBeenLastCalledWith([0]);
    fireEvent.click(screen.getByRole("button", { name: /Keep all|Alle behalten/ }));
    expect(onKeep).toHaveBeenLastCalledWith([0, 1, 2]);
  });
});
