import { useLayoutEffect, useRef, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import {
  contrast,
  contrastPairs,
  parseRgb,
  toHex,
  tunables,
  type ColourToken,
  type Tunable,
  type TunedValues,
} from "../desktop/tune";
import type { LookControls } from "./lookContext";

/** WCAG AA for body text: a pair below it is marked. */
const AA = 4.5;
const HUE_MAX = 359;

/** The i18n key of each control and of each colour a contrast pair names. */
const LABEL: Readonly<Record<string, string>> = {
  hue: "hue",
  "--bg": "bg",
  "--surface": "surface",
  "--text": "text",
  "--muted": "muted",
  "--border": "border",
  "--accent": "accent",
  "--accent-text": "accentText",
  "--paper": "paper",
};
const label = (token: string): string => `tune.${LABEL[token] ?? "text"}`;

/** Where a token is read: the window this page stands in for the desk's paper, else the root. */
function scopeOf(el: HTMLElement | null, scope: Tunable["scope"]): HTMLElement | null {
  const root = el?.closest<HTMLElement>(".dt-root") ?? null;
  if (scope === "root") return root;
  return el?.closest<HTMLElement>(".dt-program") ?? root?.querySelector<HTMLElement>(".dt-program") ?? root;
}

/** The colour a token has where it is read, as `rgb(…)`, through a probe (custom properties are
 *  given back as written, `hsl(var(--ws-hue) …)`; a colour property is computed). */
function measure(at: HTMLElement | null, token: string): string {
  if (!at) return "";
  const probe = document.createElement("span");
  probe.style.color = `var(${token})`;
  probe.hidden = true;
  at.appendChild(probe);
  const value = getComputedStyle(probe).color;
  probe.remove();
  return value;
}

/** Settings › Appearance (#840): the colours of the theme shown, as the theme offers them. Each
 *  change is seen at once on the desktop around it; reset gives the theme its own colours back. */
export function ThemeColours({ look }: { look: LookControls }): ReactElement {
  const { t } = useTranslation();
  const here = useRef<HTMLElement>(null);
  const controls = tunables(look.theme);
  const [now, setNow] = useState<Record<string, string>>({});
  const tuned = look.tuned;

  // what each token is now, read after the tuned style sheet is drawn (same commit)
  useLayoutEffect(() => {
    const el = here.current;
    const tokens = [...new Set([...controls.map((c) => c.name), ...contrastPairs(look.theme).flat()])].filter(
      (n) => n !== "hue",
    );
    const paper = look.theme.base === "schreibtisch";
    setNow(
      Object.fromEntries(
        tokens.map((tok) => {
          const scope = paper && tok !== "--bg" && tok !== "--surface" ? "paper" : "root";
          return [tok, measure(scopeOf(el, scope), tok)];
        }),
      ),
    );
  }, [look.theme, look.hue, tuned, controls]);

  const set = (name: Tunable["name"], value: string | number) =>
    look.onTune({ ...tuned, [name]: value } as TunedValues);
  const any = Object.keys(tuned).length > 0;
  const name = look.theme.key;

  return (
    <section ref={here} className="theme-colours" data-setting="colours" aria-labelledby="theme-colours-h">
      <h3 id="theme-colours-h">{t("tune.heading")}</h3>
      <p className="muted small">
        {t("tune.intro")}
        {controls.some((c) => c.scope === "paper") && ` ${t("tune.onPaper")}`}
      </p>
      <div className="theme-colours-grid">
        {controls.map((c) =>
          c.name === "hue" ? (
            <label key={c.name} className="theme-colour">
              <span>{t(label(c.name))}</span>
              <input
                type="range"
                min={0}
                max={HUE_MAX}
                value={look.hue}
                onChange={(e) => set("hue", Number(e.target.value))}
              />
            </label>
          ) : (
            <label key={c.name} className="theme-colour">
              <span>{t(label(c.name))}</span>
              <input
                type="color"
                value={tuned[c.name as ColourToken] ?? toHex(parseRgb(now[c.name] ?? "", true) ?? [0, 0, 0])}
                onChange={(e) => set(c.name, e.target.value)}
                data-token={c.name}
              />
            </label>
          ),
        )}
      </div>
      <ul className="theme-contrast" aria-label={t("tune.contrast")}>
        {contrastPairs(look.theme).map(([fg, bg]) => {
          const a = parseRgb(now[fg] ?? "");
          const b = parseRgb(now[bg] ?? "");
          if (!a || !b) return null;
          const ratio = contrast(a, b);
          const low = ratio < AA;
          return (
            <li key={`${fg}${bg}`} className={low ? "bad" : "muted"} data-pair={`${fg} ${bg}`}>
              {fg === "--accent-text"
                ? t("tune.pairAccent", { ratio: ratio.toFixed(1) })
                : t("tune.pair", { fg: t(label(fg)), bg: t(label(bg)), ratio: ratio.toFixed(1) })}
              {low && ` · ${t("tune.low")}`}
            </li>
          );
        })}
      </ul>
      <button type="button" disabled={!any} onClick={() => look.onTune(null)} data-theme={name}>
        {t("tune.reset")}
      </button>
    </section>
  );
}
