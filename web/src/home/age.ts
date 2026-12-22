import type { Translate } from "../i18n/translate";

/** How long ago, in a word or two; the day from the third one on. */
export function age(iso: string | null, t: Translate, language: string, now = Date.now()): string {
  const minutes = iso ? Math.floor((now - Date.parse(iso)) / 60_000) : NaN;
  if (Number.isNaN(minutes)) return "";
  if (minutes < 1) return t("home.age.now");
  if (minutes < 60) return t("home.age.minutes", { count: minutes });
  if (minutes < 48 * 60) return t("home.age.hours", { count: Math.floor(minutes / 60) });
  return new Date(iso ?? "").toLocaleDateString(language, { dateStyle: "medium" });
}
