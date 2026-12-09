import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import i18n from "../i18n";
import { AktenMock } from "./AktenMock";
import { aktenMockOn } from "./aktenMockOn";

describe("AktenMock (D138 step 4)", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  it("is shown only when the page asks for it", () => {
    window.history.replaceState(null, "", "/?overlay=1");
    expect(aktenMockOn()).toBe(false);
    window.history.replaceState(null, "", "/?overlay=1&mock=akten");
    expect(aktenMockOn()).toBe(true);
    window.history.replaceState(null, "", "/");
  });

  it("shows the three chips, the proposal card and the four columns, in German too", async () => {
    const { unmount } = render(<AktenMock />);
    expect(screen.getAllByText(/^Filed in Homelab › Backup$/)).toHaveLength(2);
    expect(screen.getByText("Belongs in Media › Jellyfin?")).toBeTruthy();
    expect(screen.getByText("Not filed")).toBeTruthy();
    expect(screen.getByRole("group", { name: "New Akte?" })).toBeTruthy();
    for (const col of ["New", "In progress", "Waiting for you", "Done"])
      expect(
        screen.getByRole("heading", { name: new RegExp(`^${col}`) }),
      ).toBeTruthy();
    unmount();
    await i18n.changeLanguage("de");
    render(<AktenMock />);
    expect(screen.getByText("Gehört zu Medien › Jellyfin?")).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: /^Wartet auf dich/ }),
    ).toBeTruthy();
  });
});
