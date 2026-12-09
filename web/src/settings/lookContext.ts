import { createContext, useContext } from "react";
import type { Language } from "../i18n";
import type { ThemeManifest } from "../desktop/theme";
import type { TunedValues } from "../desktop/tune";

/** What the shell around the pages (the desktop or the web navigation) lets Settings › General
 *  change: the look, its colours (#840) and the stored language. The shell owns these preferences; a page
 *  outside a shell (a test, the login) gets null and leaves the look out. */
export interface LookControls {
  theme: ThemeManifest;
  themes: readonly ThemeManifest[];
  /** The hue the theme is drawn with now (tuned for it, else the person's general one). */
  hue: number;
  /** What the person tuned for the theme shown (#840). */
  tuned: TunedValues;
  onTheme: (key: string) => void;
  /** Tune the theme shown; null puts it back to the theme's own colours. Shown at once. */
  onTune: (values: TunedValues | null) => void;
  onSaveLanguage?: (lang: Language) => void;
}

export const LookContext = createContext<LookControls | null>(null);

export function useLook(): LookControls | null {
  return useContext(LookContext);
}
