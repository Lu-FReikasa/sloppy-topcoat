import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import "../i18n";
import { Corrections } from "./Corrections";

describe("Corrections", () => {
  afterEach(cleanup);

  it("names each correction with a link to its source, and nothing when there is none", () => {
    const { container, rerender } = render(<Corrections corrections={[]} />);
    expect(container.textContent).toBe("");
    const url = "https://example.org/recording";
    rerender(
      <Corrections
        corrections={[
          { kind: "umlaut", old: "faellt", new: "fällt", sources: [{ title: "Someone - Invented", url }] },
          { kind: "artist", old: "Misc Christmas", new: "Ada Example", sources: [] },
        ]}
      />,
    );
    expect(screen.getByTestId("sheet-corrections").textContent).toContain("faellt → fällt");
    expect(screen.getByRole("link", { name: "Someone - Invented" }).getAttribute("href")).toBe(url);
    expect(screen.getByTestId("sheet-corrections").textContent).toMatch(/as named in your search|wie in deiner Suche/);
  });
});
