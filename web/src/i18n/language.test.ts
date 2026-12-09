import { waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import de from "./de.json";
import i18n, { applyLanguage, browserLanguage, cachedLanguage, LANGUAGE_KEY } from ".";

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_KEY);
});

describe("language selection", () => {
  it("falls back from the browser language to English", () => {
    expect(browserLanguage(["de-AT", "en"])).toBe("de");
    expect(browserLanguage(["fr-FR", "en-US"])).toBe("en");
    expect(browserLanguage(["fr"])).toBe("en");
    expect(browserLanguage([])).toBe("en");
  });

  it("applies and remembers a choice", () => {
    applyLanguage("en");
    expect(i18n.language).toBe("en");
    expect(cachedLanguage()).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    expect(i18n.t("header.addNode")).toBe("Add node");
    applyLanguage("de");
    expect(i18n.t("header.addNode")).toBe("Node hinzufügen");
  });

  it("fetches German the first time it is chosen and switches once it is there (#886)", async () => {
    applyLanguage("en");
    i18n.removeResourceBundle("de", "translation");
    try {
      applyLanguage("de");
      expect(document.documentElement.lang).toBe("de");
      await waitFor(() => expect(i18n.t("header.addNode")).toBe("Node hinzufügen"));
      expect(i18n.language).toBe("de");
    } finally {
      if (!i18n.hasResourceBundle("de", "translation")) i18n.addResourceBundle("de", "translation", de);
    }
  });

  it("keeps a newer choice when German arrives after it (#886)", async () => {
    applyLanguage("en");
    i18n.removeResourceBundle("de", "translation");
    try {
      applyLanguage("de");
      applyLanguage("en");
      await waitFor(() => expect(i18n.hasResourceBundle("de", "translation")).toBe(true));
      await new Promise((r) => setTimeout(r, 0));
      expect(i18n.language).toBe("en");
      expect(document.documentElement.lang).toBe("en");
    } finally {
      if (!i18n.hasResourceBundle("de", "translation")) i18n.addResourceBundle("de", "translation", de);
    }
  });
});
