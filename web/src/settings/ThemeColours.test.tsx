import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { resolveTheme } from "../desktop/theme";
import type { LookControls } from "./lookContext";
import { ThemeColours } from "./ThemeColours";

function look(key: string, tuned: LookControls["tuned"] = {}): LookControls {
  const theme = resolveTheme(key, []);
  return { theme, themes: [theme], hue: tuned.hue ?? 140, tuned, onTheme: vi.fn(), onTune: vi.fn() };
}

describe("the colours of the theme shown (#840)", () => {
  it("shows the controls the theme offers and tunes it at once", () => {
    const l = look("terminal");
    render(<ThemeColours look={l} />);
    expect(screen.getByRole("slider", { name: "Farbton" })).toBeTruthy();
    expect(document.querySelectorAll("input[type=color]")).toHaveLength(7);
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "#eeeeee" } });
    expect(l.onTune).toHaveBeenLastCalledWith({ "--text": "#eeeeee" });
    fireEvent.change(screen.getByRole("slider", { name: "Farbton" }), { target: { value: "20" } });
    expect(l.onTune).toHaveBeenLastCalledWith({ hue: 20 });
    // nothing tuned yet: nothing to reset
    expect(screen.getByRole("button", { name: "Zurück zu den Farben des Themes" }).hasAttribute("disabled")).toBe(true);
  });

  it("offers the desk's inks on the paper, and resets to the theme's own colours", () => {
    const l = look("schreibtisch", { "--accent": "#123456" });
    render(<ThemeColours look={l} />);
    expect(document.querySelectorAll("input[type=color]")).toHaveLength(5);
    expect(screen.queryByLabelText("Hintergrund")).toBeNull(); // the paper's ground is each program's own
    expect((document.querySelector("[data-token='--accent']") as HTMLInputElement).value).toBe("#123456");
    fireEvent.click(screen.getByRole("button", { name: "Zurück zu den Farben des Themes" }));
    expect(l.onTune).toHaveBeenCalledWith(null);
  });
});
