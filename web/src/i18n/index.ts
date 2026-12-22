import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { publishAssistantName } from "./assistantName";
import en from "./en.json";

// English is the default GUI language, German is fully supported. Both catalogues must
// have the same keys (keys.test.ts checks it in CI). English is in the main chunk (the default
// and the fallback); German is a chunk of its own, fetched when it is chosen (#886).
const resources = {
  en: { translation: en },
} as const;

export type Language = "en" | "de";
export const LANGUAGES: readonly Language[] = ["en", "de"];
const DEFAULT_LANGUAGE: Language = "en";

/** Cached choice so the login page already speaks the user's language. */
export const LANGUAGE_KEY = "topcoat.language";

export function isLanguage(value: unknown): value is Language {
  return typeof value === "string" && (LANGUAGES as readonly string[]).includes(value);
}

/** First supported browser language (de-AT → de), else English. */
export function browserLanguage(languages: readonly string[] = navigatorLanguages()): Language {
  for (const tag of languages) {
    const base = tag.toLowerCase().split("-")[0];
    if (isLanguage(base)) return base;
  }
  return DEFAULT_LANGUAGE;
}

function navigatorLanguages(): readonly string[] {
  if (typeof navigator === "undefined") return [];
  return navigator.languages?.length ? navigator.languages : [navigator.language ?? ""];
}

export function cachedLanguage(): Language | null {
  try {
    const v = window.localStorage.getItem(LANGUAGE_KEY);
    return isLanguage(v) ? v : null;
  } catch {
    return null;
  }
}

/** Make sure the catalogue of `lang` is there: German is fetched the first time it is needed. */
export async function loadLanguage(lang: Language): Promise<void> {
  if (i18n.hasResourceBundle(lang, "translation")) return;
  if (lang === "de") i18n.addResourceBundle("de", "translation", (await import("./de.json")).default);
}

// The language asked for last: a fetch that arrives after a newer choice must not switch back.
let wanted: Language | null = null;

/** Switch the GUI language and remember it in this browser. A catalogue still to fetch switches
 *  once it is there (the page keeps the old language for that moment). */
export function applyLanguage(lang: Language): void {
  wanted = lang;
  try {
    window.localStorage.setItem(LANGUAGE_KEY, lang);
  } catch {
    // ignore: the choice then only lives for this page load
  }
  if (typeof document !== "undefined") document.documentElement.lang = lang;
  if (i18n.hasResourceBundle(lang, "translation")) {
    void i18n.changeLanguage(lang);
    return;
  }
  void loadLanguage(lang).then(
    () => (wanted === lang ? i18n.changeLanguage(lang) : undefined),
    () => undefined, // not fetched (offline, an updated hub): the page stays in its language
  );
}

const initial = cachedLanguage() ?? browserLanguage();
if (typeof document !== "undefined") document.documentElement.lang = initial;

void i18n.use(initReactI18next).init({
  resources,
  lng: initial,
  fallbackLng: DEFAULT_LANGUAGE,
  supportedLngs: [...LANGUAGES],
  interpolation: { escapeValue: false },
  // a new name for the assistant redraws the texts that hold it (assistantName.ts)
  react: { bindI18n: "languageChanged assistantName" },
  initAsync: false,
});
publishAssistantName();
i18n.on("languageChanged", publishAssistantName);

/** Resolves once the first language's catalogue is there: main.tsx draws the GUI after it, so a
 *  German page never shows English first. */
export const languageReady: Promise<void> = (async () => {
  try {
    await loadLanguage(initial);
    // a choice made meanwhile wins
    if ((wanted ?? initial) === initial) await i18n.changeLanguage(initial);
  } catch {
    // not fetched: English (the fallback) shows
  }
})();

export default i18n;
