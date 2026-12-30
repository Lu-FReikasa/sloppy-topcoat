// "Arrange windows" in Settings › Appearance (D152): one choice, above the themes.
import { useTranslation } from "react-i18next";
import { clientConfig } from "../desktop/client";
import { overlayOf } from "../desktop/state";
import { drawnWindowMode, formerWindowMode, setWindowMode, useStoredWindowMode, WINDOW_MODES, type WindowMode } from "../desktop/windowMode";
import { useWantsNav } from "../webshell/shell";
import type { LookControls } from "./lookContext";

/** A small picture of each arrangement: the windows as rects on a 24×16 screen. */
const PICTURES: Record<WindowMode, [number, number, number, number][]> = {
  free: [[2, 2, 11, 8], [10, 6, 12, 8]],
  tiles: [[1, 1, 11, 14], [13, 1, 10, 7], [13, 9, 10, 6]],
  nest: [[1, 1, 11, 14], [13, 1, 10, 14], [15, 3, 6, 4], [15, 9, 6, 4]],
  single: [[1, 1, 4, 14], [6, 1, 17, 14]],
};

export function WindowModeChoice({ look }: { look: LookControls }) {
  const { t } = useTranslation();
  const chosen = useStoredWindowMode();
  const nav = useWantsNav();
  const overlay = overlayOf(window.location.search);
  // the client's own windows of one program are not arranged; the overlay is
  const inClient = clientConfig() !== null;
  const shown = drawnWindowMode(chosen ?? formerWindowMode(look.theme.key, look.theme), overlay || inClient);
  const modes = WINDOW_MODES.filter((m) => m !== "free" || overlay || inClient);
  return (
    <div data-setting="window-mode">
      <span>{t("windowMode.title")}</span>
      <div className="row window-modes" role="radiogroup" aria-label={t("windowMode.title")}>
        {modes.map((m) => (
          <label key={m} className="check">
            <input type="radio" name="window-mode" checked={shown === m} onChange={() => setWindowMode(m)} />
            <svg viewBox="0 0 24 16" width="36" height="24" aria-hidden="true" fill="none" stroke="currentColor">
              {PICTURES[m].map(([x, y, w, h], i) => (
                <rect key={i} x={x} y={y} width={w} height={h} />
              ))}
            </svg>
            {t(`windowMode.${m}`)}
          </label>
        ))}
      </div>
      <p className="muted small">{t(nav ? "windowMode.navHint" : "windowMode.hint")}</p>
    </div>
  );
}
