import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { sheetsHref } from "../route";
import type { SheetDetail } from "./types";
import { balanceColumns, chooseCalmFit, type Fit, maxColumns, neighbour, noWraps, packColumns, positionOf } from "./fit";
import type { SheetGroup } from "./group";
import { asWritten, collapseRepeats } from "./collapse";
import { COLLAPSE_KEY, remember, remembered } from "./storage";
import { Body } from "./SheetBody";
import { typing } from "../typing";
import { inFront } from "./pageKeys";
import { TransposeControl, TransposedFrom, transposeSaved, useRememberedTranspose } from "./transpose";

/** Down to this size a layout without wrapped lines beats a larger one with them. */
const CALM_FONT = 18;

/** The stage mode: the sheet alone, full screen, fitted on one screen in columns. ←/→ and
 *  PageUp/PageDown (a foot pedal sends these) page through the songs of the list as it is
 *  filtered and sorted, or through a setlist (`setlistName`; `at` is where `id` is in it, since a
 *  setlist may hold one song twice); Esc leaves. `from` is the address open before the stage
 *  (default `id`): leaving opens the song paged to when it differs. */
export function Stage({
  api,
  id: startId,
  from,
  groups,
  at: startAt,
  setlistName,
  onExit,
}: {
  api: ApiClient;
  id: string;
  from?: string;
  groups: SheetGroup[];
  at?: number;
  setlistName?: string;
  onExit: () => void;
}) {
  const { t, i18n } = useTranslation();
  // paging stays inside the stage: a new address would be taken over by the desktop shell
  const [id, setId] = useState(startId);
  const [at, setAt] = useState(startAt);
  const opened = from ?? startId;
  const [sheet, setSheet] = useState<SheetDetail | null>(null);
  const [error, setError] = useState("");
  // null: the song's remembered transposition; a change is remembered for the song (per person)
  const [transpose, setTranspose] = useState<number | null>(null);
  const stageFail = useCallback((e: unknown) => setError(describeError(toActionError(e), t, i18n)), [t, i18n]);
  const saveTranspose = useRememberedTranspose(api, stageFail);
  // default on: a repeat written out once saves lines when a song has to fit one screen
  const [collapse, setCollapseState] = useState(() => remembered(COLLAPSE_KEY) !== "0");
  const [fit, setFit] = useState<Fit | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const setCollapse = (on: boolean) => {
    setCollapseState(on);
    remember(COLLAPSE_KEY, on ? "1" : "0");
  };

  useEffect(() => {
    let current = true;
    (transpose === null ? transposeSaved(id).then(() => api.sheet(id, {})) : api.sheet(id, { transpose })).then(
      (s) => {
        if (!current) return;
        setError("");
        setSheet(s);
      },
      (e) => {
        if (current) stageFail(e);
      },
    );
    return () => {
      current = false;
    };
  }, [api, id, transpose, stageFail]);

  const here = positionOf(groups, id, at);
  const prev = neighbour(groups, id, -1, at);
  const next = neighbour(groups, id, 1, at);
  const go = (to: string | null, step: number) => {
    if (!to) return;
    setId(to);
    setAt(here + step);
    setTranspose(null);
  };
  const leave = useCallback(() => {
    onExit();
    if (id !== opened) window.location.hash = sheetsHref(id);
  }, [onExit, id, opened]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // a dialog over the stage (the desktop's command palette) keeps its keys, and so does another
      // window brought in front of this one (its text field's arrows, its own Esc)
      if (e.defaultPrevented || !inFront(root.current)) return;
      // the stage has no fields: keys typed in one beside it (the Clipper dock) stay with the field
      if (typing(e)) return;
      if (e.key === "Escape") leave();
      else if (e.key === "ArrowRight" || e.key === "PageDown") go(next, 1);
      else if (e.key === "ArrowLeft" || e.key === "PageUp") go(prev, -1);
      else return;
      e.preventDefault();
    };
    // capture, before the desktop shell's Esc (minimise the window, which it skips for a key taken
    // here): otherwise the window goes and the stage never sees its Esc
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  });

  // full screen where the browser allows it. Leaving full screen does not end the stage (some
  // browsers drop full screen on their own); Esc and the button do.
  useEffect(() => {
    if (!document.fullscreenElement) document.documentElement.requestFullscreen?.().catch(() => undefined);
  }, []);

  const items = useMemo(() => {
    const sections = sheet ? sheet.view.sections : [];
    return collapse ? collapseRepeats(sections) : asWritten(sections);
  }, [sheet, collapse]);

  // fit: columns and the largest font at which every part has its place. The parts are measured in
  // a hidden copy one column wide and placed into the columns here (packColumns): browsers differ in
  // how CSS columns overflow (some wrap them below), so the layout does not rely on that.
  const [cols, setCols] = useState<number[][]>([]);
  useLayoutEffect(() => {
    const b = box.current;
    const m = body.current;
    if (!b || !m || items.length === 0) return;
    const heights = (columns: number, font: number): number[] => {
      const gap = 2 * font;
      m.style.width = `${(b.clientWidth - gap * (columns - 1)) / columns}px`;
      m.style.fontSize = `${font}px`;
      const parts = [...(m.firstElementChild?.children ?? [])] as HTMLElement[];
      return parts.map((p) => p.getBoundingClientRect().height + (parseFloat(getComputedStyle(p).marginBottom) || 0));
    };
    const measure = () => {
      const height = b.clientHeight;
      const f = chooseCalmFit(
        maxColumns(b.clientWidth),
        (columns, font) => packColumns(heights(columns, font), columns, height) !== null,
        () => noWraps(m),
        CALM_FONT,
      );
      const hs = heights(f.columns, f.font);
      setCols((f.fits && packColumns(hs, f.columns, height)) || balanceColumns(hs, f.columns));
      setFit((old) => (old && old.columns === f.columns && old.font === f.font && old.fits === f.fits ? old : f));
    };
    measure();
    // turning the screen comes in steps (full screen, rotation, scrollbar): measure once the layout
    // has settled, in the next frame and again a moment later; resize events cover what the
    // observer of the box misses on some devices
    let frame = 0;
    let later = 0;
    const again = () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(later);
      frame = requestAnimationFrame(measure);
      later = window.setTimeout(measure, 400);
    };
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(again);
    ro?.observe(b);
    window.addEventListener("resize", again);
    window.addEventListener("orientationchange", again);
    screen.orientation?.addEventListener?.("change", again);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", again);
      window.removeEventListener("orientationchange", again);
      screen.orientation?.removeEventListener?.("change", again);
      cancelAnimationFrame(frame);
      window.clearTimeout(later);
    };
  }, [items]);

  const v = sheet?.view;
  return (
    <>
      {/* the desktop client's Esc leaves the stage before it hides the overlay (#599,
          desktop/client.ts CLOSES_FIRST) */}
      <div ref={root} className="sheet-stage" data-testid="sheet-stage" data-esc-first="">
      <header className="sheet-stage-head">
        {/* one line: a long title or artist is cut short, the buttons keep their place */}
        <div className="sheet-stage-info">
        {setlistName && here >= 0 && (
          <span className="sheet-stage-set" data-testid="sheet-stage-set">
            {t("sheets.setlists.position", { name: setlistName, n: here + 1, total: groups.length })}
          </span>
        )}
        {v ? (
          <>
            <strong>{v.title}</strong>
            {v.artist && <span className="muted">{v.artist}</span>}
            {v.shown_key && (
              <span data-testid="sheet-stage-key">
                {t("sheets.key")}: <strong>{v.shown_key}</strong>
                <TransposedFrom view={v} />
              </span>
            )}
            {v.capo > 0 && v.capo_view && <span>{t("sheets.capoN", { n: v.capo })}</span>}
            {fit && !fit.fits && <span className="sheet-stage-hint">{t("sheets.stage.scroll")}</span>}
          </>
        ) : (
          <span className="muted">{error || t("sheets.loading")}</span>
        )}
        </div>
        <div className="sheet-stage-tools">
          <button type="button" className="sheet-stage-arrow" onClick={() => go(prev, -1)} disabled={!prev} aria-label={t("sheets.stage.prev")} title={t("sheets.stage.prev")}>
            ←
          </button>
          <button type="button" className="sheet-stage-arrow" onClick={() => go(next, 1)} disabled={!next} aria-label={t("sheets.stage.next")} title={t("sheets.stage.next")}>
            →
          </button>
          <button type="button" aria-pressed={collapse} onClick={() => setCollapse(!collapse)}>
            {t("sheets.collapse")}
          </button>
          {/* always there, so the buttons keep their places while the next song loads */}
          <TransposeControl
            className="sheet-stage-transpose"
            value={transpose ?? (v && sheet?.id === id ? v.transpose : 0)}
            original={v?.original_key ?? null}
            disabled={!v || sheet?.id !== id}
            onChange={(n) => {
              setTranspose(n);
              saveTranspose(id, n);
            }}
          />
          <button type="button" onClick={leave}>
            {t("sheets.stage.exit")}
          </button>
        </div>
      </header>
      <div ref={box} className={`sheet-stage-box${fit && !fit.fits ? " is-scroll" : ""}`}>
        {v && fit && (
          <div
            className="sheet-stage-cols"
            style={{ gridTemplateColumns: `repeat(${fit.columns}, minmax(0, 1fr))`, fontSize: `${fit.font}px`, columnGap: `${2 * fit.font}px` }}
          >
            {cols.map((idx, k) => (
              <div key={k} className="sheet-stage-body sheet-stage-col">
                <Body items={idx.map((i) => items[i]!).filter(Boolean)} />
              </div>
            ))}
          </div>
        )}
      </div>
      </div>
      {/* the measuring copy: out of sight, one column wide, at the font being tried */}
      <div ref={body} className="sheet-stage-body sheet-stage-measure" aria-hidden="true">
        {v && <Body items={items} anchors={false} />}
      </div>
    </>
  );
}
