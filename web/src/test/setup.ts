import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";
import i18n from "../i18n";
import de from "../i18n/de.json";
import { drawTrustedSurfacesInPlace } from "../shell/TrustedSurface";

// the GUI fetches German when it is chosen (#886); the tests have it from the start
i18n.addResourceBundle("de", "translation", de);

// Most component tests assert the German texts; English tests switch explicitly.
void i18n.changeLanguage("de");

// The tests of the desktop expect the window desktop; the web navigation's tests choose it (the
// browser's default since phase 4, webshell/shell.ts).
beforeEach(() => {
  // page-wide queries find an approval card's text; shell/TrustedSurface.test.tsx draws it in its
  // shadow root as the app does
  drawTrustedSurfacesInPlace(true);
  try {
    window.localStorage.setItem("topcoat.shell", "windows");
  } catch {
    // no storage: the test sees the navigation
  }
});

afterEach(() => {
  cleanup();
  void i18n.changeLanguage("de");
});
