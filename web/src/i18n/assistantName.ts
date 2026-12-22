import { useSyncExternalStore } from "react";
import i18n from "i18next";

// What the person calls the assistant (`prefs.assistant_name` on the hub, hub/ui/prefs.py). A text
// of the catalogues names it with `{{assistantName}}`, and no component has to hand it in. Without a
// name of their own it is the word for it in the language shown.

const EVENT = "assistantName";
export const MAX_ASSISTANT_NAME = 40;
// the hub's rule: matches "Ada", "R2-D2", "Frau Müller"; rejects "<b>", "{{x}}", "Ada: hello" and
// the Hangul fillers (letters that show nothing)
const NAME = /^(?!.*[\u115f\u1160\u3164\uffa0])[\p{L}\p{N}][\p{L}\p{N} .'’-]{0,39}$/u;

let chosen = "";

/** Hand the name to every text. i18n/index.ts calls it for each language shown: before any component
 *  listens, so a redraw for the new language finds the new default. */
export function publishAssistantName(): void {
  const interpolation = (i18n.options.interpolation ??= {});
  interpolation.defaultVariables = {
    ...interpolation.defaultVariables,
    assistantName: chosen || i18n.t("assistantName.default"),
  };
}

/** The name as the hub keeps it: spaces tidied. */
export function tidyAssistantName(text: string): string {
  return text.normalize("NFC").replace(/ +/g, " ").trim();
}

/** Empty (the default) or a name the hub takes. */
export function isAssistantName(text: string): boolean {
  const name = tidyAssistantName(text);
  return name === "" || NAME.test(name);
}

/** Show this name from now on; empty or missing = the default. */
export function setAssistantName(name: string | undefined): void {
  if (chosen === (name ?? "")) return;
  chosen = name ?? "";
  publishAssistantName();
  i18n.emit(EVENT);
}

function subscribe(onChange: () => void): () => void {
  i18n.on(EVENT, onChange);
  return () => i18n.off(EVENT, onChange);
}

/** The name the person chose, empty when they chose none. */
export function useChosenAssistantName(): string {
  return useSyncExternalStore(subscribe, () => chosen);
}
