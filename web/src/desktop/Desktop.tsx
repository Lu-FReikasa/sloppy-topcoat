import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { StreamStatus } from "../api/sse";
import { AddNodeDialog } from "../components/AddNodeDialog";
import type { Language } from "../i18n";
import { PersonaPrompt } from "../instructions/PersonaPrompt";
import { ClipperDock } from "../persona/ClipperDock";
import { TALK_SHARE, talkPlace } from "./talkPlace";
import { INTENT_EVENT, requestOpen, takeIntent } from "../layout/intent";
import { DOC_MODULE, docKey, docPrograms } from "./docs";
import type { ModuleCtx } from "../layout/modules/render";
import { moduleMeta } from "../layout/modules/meta";
import type { Workspace } from "../layout/types";
import { useNarrow } from "../layout/useNarrow";
import { useUi } from "../layout/useUi";
import { workspaceHref } from "../route";
import { CommandPalette } from "./CommandPalette";
import { APPLICATIONS } from "../chat/applications";
import { LookContext, type LookControls } from "../settings/lookContext";
import {
  barInset,
  cascadeSteps,
  firstBox,
  loadBoxes,
  onScreens,
  pinHref,
  saveBoxes,
  screenOf,
  screensOf,
  WHOLE,
  type Box,
} from "./floating";
import { drawnWindowMode, formerWindowMode, onWindowMode, setWindowMode, storedWindowMode } from "./windowMode";
import {
  dwindle,
  inset,
  loadTiles,
  saveTiles,
  tile,
  tileOf,
  type Tiles,
} from "./dwindle";
import { ShellFailure, ShellLoading } from "../components/ShellPage";
import { FrameMeter } from "./FrameMeter";
import { useThemeAssets } from "./themeAssets";
import { clientCommand, clientConfig, installClientHandlers, installEscape, installOverlayMotion, overlayArrives, type OverlayMark } from "./client";
import { countRender } from "./frames";
import { ProgramWindow, type TileInfo, type WindowHandlers } from "./ProgramWindow";
import { useWaitingCount } from "../home/useOverview";
import { WorkCounter } from "../home/WorkCounter";
import { typing } from "../typing";
import { programHue, programInfo, programTitle, viewTitle } from "./programs";
import {
  closeProgram,
  EMPTY,
  loadOwnDesk,
  minimise,
  openProgram,
  overlayOf,
  overlayScreenOf,
  placeOf,
  saveOwnDesk,
  settle,
  setView,
  soloHref,
  soloOf,
  soloState,
  soloStep,
  soloViewOf,
  taskbarClick,
  toggleMaximise,
  viewOf,
  visible,
  withStart,
  type DesktopState,
} from "./state";
import { Taskbar } from "./Taskbar";
import { ShownContext } from "../voice/shown";
import { useTalks } from "./useTalks";
import { useWindowGrab } from "./useWindowGrab";
import { usePaletteEntries } from "./usePaletteEntries";
import { usePreviewTheme } from "./preview";
import { NewBuildNotice } from "../components/NewBuildNotice";
import { allThemes, layoutRects, leaveMs, resolveTheme, safeCss, singleChrome, singleNav, themeEngine } from "./theme";
import { Dashboard } from "./Dashboard";
import { MIN_TILE, fits, inTiles, pct } from "./tiling";
import {
  keysOf,
  loadNests,
  followZoom,
  moveProgram,
  rects as nestRects,
  reveal,
  saveNests,
  syncNest,
  validZoom,
  zoomIn,
  zoomOut,
  zoomToFit,
  type NestState,
  type Placed,
  type ZoomPath,
} from "./nest";
import { arrowDirection, neighbour, type Box as WindowBox } from "./spatial";
import { DEFAULT_HUE, themeTuning } from "./tune";

/** The id of a window's zoom move (Web Animations), to take a running one over. */
const NEST_MOVE = "dt-nest-move";
const sameZoom = (a: readonly number[], b: readonly number[]) => a.length === b.length && a.every((v, i) => b[i] === v);

interface Props {
  api: ApiClient;
  ctx: ModuleCtx;
  /** The program in the address (`#/w/<key>`): it is opened and brought forward. */
  routeKey?: string;
  /** The app is moving another address (`#/wiki/<id>`) here: the address is not the desktop's yet. */
  moving?: boolean;
  /** Bumped by the stream when the hub says the interface data changed. */
  uiTick: number;
  status: StreamStatus;
  onSaveLanguage: (lang: Language) => void;
  onLogout: () => void;
}

// Alt+arrow keys of the nest (nest v2): up goes in one level, down out, 0 shows everything
const NEST_KEYS: Readonly<Record<string, "in" | "out" | "all">> = { ArrowUp: "in", ArrowDown: "out", "0": "all" };
// Ctrl+Shift+arrow in the nest: the window in front goes to that side of its neighbour (#349)
const NEST_SIDE = { left: "left", right: "right", up: "top", down: "bottom" } as const;
// wheel events closer together than this are one gesture, so one flick zooms one level
const WHEEL_GESTURE_MS = 250;

/** The program windows on screen as boxes, for the Ctrl+arrow focus (inert and hidden ones left out). */
function windowBoxes(): WindowBox[] {
  return [...document.querySelectorAll<HTMLElement>("[data-program]")]
    .filter((el) => !el.closest("[inert]"))
    .map((el) => ({ el, r: el.getBoundingClientRect() }))
    .filter(({ r }) => r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight)
    .map(({ el, r }) => ({ key: el.dataset.program ?? "", x: r.left, y: r.top, w: r.width, h: r.height }));
}

/** The desktop (docs/DESKTOP.md, D70): programs that open, minimise, maximise and tile themselves,
 *  the taskbar at the bottom and the command palette. Replaces the shells and the menu bar. */
export function Desktop({ api, ctx, routeKey, moving = false, uiTick, status, onSaveLanguage, onLogout }: Props) {
  countRender();
  const { t } = useTranslation();
  const ui = useUi(api, uiTick);
  // the preferences as they are now (a stable function, for handlers made once)
  const prefsNow = ui.latestPrefs;
  const preview = usePreviewTheme(); // a theme that is being edited (ThemesPage)
  const narrow = useNarrow();
  const [palette, setPalette] = useState(false);
  const { talks, setTalks, talksNow, toggleTalk, callTalk, changeTalk, figure, noFigure } = useTalks(api);
  const [addNode, setAddNode] = useState(false);
  const [intentTick, setIntentTick] = useState(0);
  const { waiting, notices } = useWaitingCount(api, ctx.inboxTick);
  // the size of the desktop: how many programs fit side by side
  const stage = useRef<HTMLElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = stage.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(([entry]) => {
      if (entry) setSize({ w: entry.contentRect.width, h: entry.contentRect.height });
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [ui.boot]);

  // the programs, and the documents of the Ablage that are open in windows of their own (docs.ts)
  const docFallback = t("shelf.document");
  const soloKey = useMemo(() => soloOf(window.location.search), []);
  const soloDocView = useMemo(() => (soloKey ? soloViewOf(window.location.search) : null), [soloKey]);
  const deskNow = ui.prefs?.desktop;
  const docWindows = useMemo(
    () =>
      docPrograms(
        [deskNow, soloKey && soloDocView ? { open: [], views: { [soloKey]: soloDocView } } : null],
        [soloKey],
        docFallback,
      ),
    [deskNow, soloKey, soloDocView, docFallback],
  );
  const programs: Workspace[] = useMemo(() => [...ui.workspaces, ...docWindows], [ui.workspaces, docWindows]);
  // by what is offered, not by the whole interface data: that changes with every preference
  const offered = ui.boot?.modules;
  const modules = useMemo(() => new Map((offered ?? []).map((m) => [m.id, m])), [offered]);
  const infos = useMemo(() => programs.map((p) => programInfo(p, modules)), [programs, modules]);
  // Settings is a program of its own: the ⚙ of an application, the name menu and the palette open it
  const hasSettings = programs.some((p) => p.key === "settings");
  // the program with the overview of the applications (Start): the taskbar's start button
  const startProgram = programs.find((p) => p.modules.includes("page.home"))?.key ?? null;
  const known = useCallback((m: string) => moduleMeta(m) !== undefined, []);
  const prefs = ui.prefs;
  // a window of the desktop client that shows one program (`?solo=<key>`): its state is its own
  const solo = useMemo(() => soloOf(window.location.search), []);
  // the view another window sent this one to (`soloHref`), else the person's last one
  // the overlay of the desktop client (`?overlay=1`): the same desktop, on a see-through page
  const overlay = useMemo(() => overlayOf(window.location.search), []);
  // the screens the overlay spans (one window over all of them): the taskbar, Clipper and the
  // dialogs stay on the primary one, the programs go wherever the person drags them
  const screens = useMemo(() => (overlay ? screensOf(window.location.search) : [WHOLE]), [overlay]);
  const primary = screens[0] ?? WHOLE;
  // one overlay window per screen: its windows end where its taskbar begins (they lay under it)
  const screenArea = useRef<HTMLDivElement>(null);
  const [barRoom, setBarRoom] = useState({ top: 0, right: 0, bottom: 0, left: 0 });
  const ownScreenOnly = overlay && screens.length === 1;
  // the overlay's windows float: each has its own box (moved and sized by the person)
  const [boxes, setBoxes] = useState<Record<string, Box>>(() =>
    overlay ? Object.fromEntries(Object.entries(loadBoxes()).map(([k, b]) => [k, onScreens(b, screens)])) : {},
  );
  const boxesNow = useRef(boxes);
  useEffect(() => {
    boxesNow.current = boxes;
  }, [boxes]);
  // the overlay's tiles: per screen a group of windows that share it (dwindle.ts)
  const [tileGroups, setTiles] = useState<Tiles>(() => (overlay ? loadTiles() : {}));
  const putTiles = useCallback((fn: (t: Tiles) => Tiles) => {
    setTiles((t) => {
      const next = fn(t);
      saveTiles(next);
      return next;
    });
  }, []);
  // where a window would land if let go now (a snap zone, a new divider): drawn under the windows
  const [snapPreview, setPreview] = useState<Box | null>(null);

  const grab = useWindowGrab({ stage, screens, primary, boxesNow, setBoxes, setPreview, putTiles });

  // Esc in the overlay belongs to the client; it hands it to the page (client.ts)
  useEffect(() => (overlay ? installEscape() : undefined), [overlay]);
  // the client's Clipper key and the herald's "open this task"
  useEffect(
    () =>
      overlay
        ? installClientHandlers(
            () => {
              const key = prefsNow()?.desktop?.focus;
              if (key) callTalk(key);
            },
            (o) => requestOpen({ module: o.module, props: o.props }),
          )
        : undefined,
    [overlay, prefsNow, callTalk],
  );
  useEffect(() => {
    if (!overlay) return;
    // the page itself lets the blurred screen through; the programs keep their own background
    const root = document.documentElement;
    root.classList.add("tc-overlay");
    // where the primary screen lies in the window: the palette and the dialogs center there
    const vars: [string, string][] = [
      ["--scr-l", `${primary.x * 100}vw`],
      ["--scr-t", `${primary.y * 100}vh`],
      ["--scr-w", `${primary.w * 100}vw`],
      ["--scr-h", `${primary.h * 100}vh`],
    ];
    for (const [k, v] of vars) root.style.setProperty(k, v);
    return () => {
      root.classList.remove("tc-overlay");
      for (const [k] of vars) root.style.removeProperty(k);
    };
  }, [overlay, primary]);
  const soloView = useMemo(() => (solo ? soloViewOf(window.location.search) : null), [solo]);
  const [soloDesk, setSoloDesk] = useState<DesktopState | null>(null);
  // an overlay window on a screen beside the primary one keeps a desktop of its own (state.ts)
  const ownScreen = useMemo(() => {
    const place = overlay ? overlayScreenOf(window.location.search) : null;
    return place?.own ? place.id : null;
  }, [overlay]);
  const [ownDesk, setOwnDesk] = useState<DesktopState | null>(() => (ownScreen ? loadOwnDesk(ownScreen) : null));
  const state: DesktopState = useMemo(
    () =>
      solo
        ? settle(
            soloDesk ??
              soloState(solo, soloView ? { ...prefs?.desktop?.views, [solo]: soloView } : (prefs?.desktop?.views ?? {})),
            infos,
            known,
          )
        : ownDesk
        ? settle(ownDesk, infos, known)
        : prefs
        ? settle(prefs.desktop, infos, known)
        : settle(
            {
              open: [],
              minimised: [],
              focus: null,
              maximised: null,
              views: {},
            },
            infos,
            known,
          ),
    [prefs, infos, known, solo, soloDesk, soloView, ownDesk],
  );
  const { setPrefs, latestPrefs } = ui;
  // A window of the desktop changes the person's preferences; it reads them as they are when it
  // runs, so `change` stays the same function and the windows' handlers with it (a window draws
  // again only for what it shows, redraw.ts). A solo window keeps its own state.
  const changeDesk = useCallback(
    (next: (s: DesktopState) => DesktopState, lazy = false) => {
      const raw = latestPrefs()?.desktop ?? { open: [], minimised: [], focus: null, maximised: null, views: {} };
      void setPrefs({ desktop: next(settle(raw, infos, known)) }, { lazy });
    },
    [setPrefs, latestPrefs, infos, known],
  );
  const changeSolo = useCallback(
    (next: (s: DesktopState) => DesktopState) => {
      if (!solo) return;
      // another program goes to a window of its own: the desktop client sees the address and
      // opens that window, this one stays as it is
      const step = soloStep(solo, state, next(state));
      if (step.handoff) window.location.assign(soloHref(step.handoff.key, step.handoff.view));
      // like a saved preference, the solo state arrives after this render, not within it
      queueMicrotask(() => setSoloDesk(step.state));
    },
    [state, solo],
  );
  const changeOwn = useCallback(
    (next: (s: DesktopState) => DesktopState) => {
      if (!ownScreen) return;
      setOwnDesk((now) => {
        const after = next(settle(now ?? loadOwnDesk(ownScreen), infos, known));
        saveOwnDesk(ownScreen, after); // the same each time it runs
        return after;
      });
    },
    [ownScreen, infos, known],
  );
  /** `lazy`: the hub hears of it a moment later (the focus: shown at once, one write for many). */
  const change: (next: (s: DesktopState) => DesktopState, lazy?: boolean) => void = solo
    ? changeSolo
    : ownScreen
      ? changeOwn
      : changeDesk;
  const ready = ui.status === "ready";
  const themeNow = preview ?? resolveTheme(prefs?.look, ui.boot?.themes ?? []);
  // the dashboard engine (D113, #41): the theme's grid of views is the ground of the stage; a
  // program opened from it, the taskbar or the palette lies over it (outside the overlay: the one in
  // front, the whole stage). A solo window shows its one program, as with every engine.
  const board = themeEngine(themeNow) === "dashboard" && !solo;

  // a window asked for a view (`requestOpen`): the effect below looks again
  useEffect(() => {
    const onIntent = () => setIntentTick((n) => n + 1);
    window.addEventListener(INTENT_EVENT, onIntent);
    return () => window.removeEventListener(INTENT_EVENT, onIntent);
  }, []);
  useEffect(() => {
    if (!ready) return;
    const intent = takeIntent();
    if (!intent) return;
    // a program the window named shows the view; else the one that lists the page itself, else
    // the one with the view it is a part of (placeOf)
    // a document of the Ablage opens in a window of its own, one per document
    if (intent.module === DOC_MODULE) {
      const kind = intent.props.kind === "report" ? "report" : "artifact";
      const key = typeof intent.props.id === "string" ? docKey(kind, intent.props.id) : null;
      if (key) change((s) => openProgram(s, key, { module: DOC_MODULE, props: intent.props }));
      return;
    }
    const named = intent.program;
    if (named && infos.some((p) => p.key === named)) {
      change((s) => setView(s, named, { module: intent.module, props: intent.props }));
      return;
    }
    const place = placeOf(infos, intent.module, intent.props, state.focus);
    if (place) change((s) => setView(s, place.key, place.view));
    // only a new intent opens something; the state it changes is not a reason to look again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, intentTick, infos]);

  // The address follows the program in front; an address the person brings (a bookmark, a link,
  // the back button) brings its program forward. What the desktop wrote itself is not read back.
  const written = useRef<string | null | undefined>(undefined);
  // An address counts once, when it arrives: this effect runs again with every change of the desktop
  // (`infos`), and an address not yet replaced took the front back, from the first click after a
  // load and from another window of the same person (which lost its own address that way).
  const read = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (solo) {
      // a solo window keeps its program; a link to another one opens that program's own window
      if (!ready || !routeKey || routeKey === solo || !infos.some((p) => p.key === routeKey)) return;
      window.location.replace(`#/w/${solo}`);
      window.location.assign(soloHref(routeKey));
      return;
    }
    if (!ready || routeKey === read.current) return;
    // a program that is not offered (yet) stays unread: a later load may bring it
    if (routeKey && !infos.some((p) => p.key === routeKey)) return;
    read.current = routeKey;
    if (!routeKey || routeKey === written.current || state.focus === routeKey) return;
    change((s) => openProgram(s, routeKey));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, routeKey, infos, solo]);
  // Nothing in front when the desktop is first ready (a fresh account, cleared preferences, a
  // program that is gone): Start opens, once per load (#115). A focus the person has, an address
  // that names a program or a view asked for (opened just above, its change already in the
  // preferences) wins. A solo window has its program; a screen beside the primary one keeps its own.
  const started = useRef(false);
  useEffect(() => {
    if (started.current || !ready || moving || solo || ownScreen) return;
    started.current = true;
    // the dashboard is the start itself: nothing opens over it
    if (board) return;
    if (routeKey && infos.some((p) => p.key === routeKey)) return;
    const now = settle(latestPrefs()?.desktop ?? EMPTY, infos, known);
    if (withStart(now, infos) !== now) change((s) => withStart(s, infos));
    // only the first ready load decides
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, moving]);
  useEffect(() => {
    if (solo) return;
    if (moving) return;
    if (!ready || (routeKey ?? null) === state.focus) return;
    written.current = state.focus;
    window.location.replace(workspaceHref(state.focus ?? undefined));
  }, [ready, routeKey, state.focus, solo, moving]);
  // a solo window names its program; the desktop client puts that into the window's title bar
  const soloProgram = solo ? programs.find((p) => p.key === solo) : undefined;
  const soloTitle = soloProgram ? programTitle(soloProgram, t) : null;
  useEffect(() => {
    if (soloTitle) document.title = `${soloTitle} · Topcoat`;
  }, [soloTitle]);

  const focusChat = useCallback(
    (key: string) => {
      const p = infos.find((x) => x.key === key);
      if (!p?.modules.includes("page.chat")) return;
      // a chat already shown stays (#814: a view without an id would start a new one); else the
      // window opens on a new chat
      change((s) =>
        s.views[key]?.module === "page.chat" && !s.minimised.includes(key)
          ? s
          : setView(s, key, { module: "page.chat", props: {} }),
      );
      window.requestAnimationFrame(() =>
        document.querySelector<HTMLTextAreaElement>(`[data-program="${key}"] textarea`)?.focus(),
      );
    },
    [change, infos],
  );

  // A window that closes or is minimised plays the theme's leaving first (.dt-closing for its
  // length, closeMs), then the state changes; the lengths are read when it happens (refs, set below
  // where the theme is known), so the handlers stay the same functions.
  const closeMs = useRef(0);
  const overlayMs = useRef(0);
  const [closing, setClosing] = useState<ReadonlySet<string>>(() => new Set());
  const [overlayMark, setOverlayMark] = useState<OverlayMark>(null);
  const leave = useCallback(
    (key: string, next: (s: DesktopState) => DesktopState) => {
      const wait = closeMs.current;
      if (!wait) return change(next);
      setClosing((now) => new Set(now).add(key));
      window.setTimeout(() => {
        change(next);
        setClosing((now) => {
          const rest = new Set(now);
          rest.delete(key);
          return rest;
        });
      }, wait);
    },
    [change],
  );
  useEffect(() => (overlay ? installOverlayMotion(() => overlayMs.current, setOverlayMark) : undefined), [overlay]);
  useLayoutEffect(() => {
    if (overlayMark === "arriving") overlayArrives();
  }, [overlayMark]);

  // The nest layout (nest.ts, #14): a tree of the shown programs and the part of it that is framed;
  // the rest lies outside the stage and keeps running. One tree per screen: the browser has one, and
  // the overlay has one window per screen, each with its own storage.
  // the `single` engine (D113, #40): one program at a time, full size, with a navigation; the
  // desktop's state stays the same (the program shown is the one in front), only the drawing differs
  // how the windows are arranged is the person's choice (D152), not the theme's; a solo window shows
  // its one program. Until they choose, what they had before counts.
  const [chosenMode, setChosenMode] = useState(storedWindowMode);
  const mode = drawnWindowMode(chosenMode ?? formerWindowMode(prefs?.look, themeNow), overlay);
  useEffect(() => {
    // kept once, so that a later change of theme moves no window
    if (chosenMode === null && ready && !solo && !preview) setWindowMode(formerWindowMode(prefs?.look, themeNow));
  }, [chosenMode, ready, solo, preview, prefs?.look, themeNow]);
  const modeNow = useRef(mode);
  useLayoutEffect(() => {
    modeNow.current = mode;
  }, [mode]);
  useEffect(
    () =>
      onWindowMode((next) => {
        // to free windows: one that has no place of its own takes the one it stands on now (read
        // before the page draws the new arrangement). One at a time gives no places: every window
        // is the whole screen there, and so is a maximised one.
        if (overlay && next === "free" && (modeNow.current === "tiles" || modeNow.current === "nest")) {
          const frac = (v: string) => parseFloat(v) / 100;
          const kept: Record<string, Box> = {};
          for (const el of document.querySelectorAll<HTMLElement>(".dt-program[data-program]")) {
            const k = el.dataset.program ?? "";
            if (boxesNow.current[k] || el.style.scale || el.classList.contains("dt-maxi")) continue;
            const here = { x: frac(el.style.left), y: frac(el.style.top), w: frac(el.style.width), h: frac(el.style.height) };
            if ([here.x, here.y, here.w, here.h].every(Number.isFinite)) kept[k] = onScreens(here, screens);
          }
          if (Object.keys(kept).length) {
            setBoxes((b) => ({ ...b, ...kept }));
            saveBoxes({ ...boxesNow.current, ...kept });
          }
        }
        setChosenMode(next);
      }),
    [overlay, screens],
  );
  const single = mode === "single" && !solo;
  const nesting = mode === "nest" && !solo;
  const tiling = overlay && mode === "tiles";
  // its title bar has the program's name and settings, no window buttons (there is no window)
  const chrome = single ? singleChrome(themeNow.chrome) : themeNow.chrome;
  // measured again when the engine changes: the single engine draws no taskbar in `.dt-screen`
  useLayoutEffect(() => {
    const area = screenArea.current;
    if (!ownScreenOnly || !area) return;
    const measure = () => {
      const bar = area.querySelector<HTMLElement>(".dt-taskbar");
      const shown = bar && bar.offsetParent !== null ? bar.getBoundingClientRect() : null;
      const next = barInset(shown, area.getBoundingClientRect());
      setBarRoom((was) =>
        was.top === next.top && was.right === next.right && was.bottom === next.bottom && was.left === next.left ? was : next,
      );
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(measure);
    watch.observe(area);
    const bar = area.querySelector<HTMLElement>(".dt-taskbar");
    if (bar) watch.observe(bar);
    return () => watch.disconnect();
  }, [ownScreenOnly, single, ui.boot]);
  const [nest, setNest] = useState<NestState>(() => loadNests(() => true)[0] ?? { tree: null, zoom: [] });
  // a solo window shows one program and keeps no nest: it shares this storage with the overlay in
  // the desktop client, and its one-program tree would replace the overlay's
  useEffect(() => {
    if (nesting && !solo) saveNests({ 0: nest });
  }, [nest, nesting, solo]);
  // the nest is drawn only on a wide screen (a narrow one shows the program in front alone): its
  // keys and Esc step do nothing there, so Esc minimises as in every other layout
  const nestKeys = nesting && !narrow;
  // A zoom moves every window at once: where each was is read from the page just before, and the
  // windows play the move from there to their new place as a transform (FLIP), for the theme's
  // length. The windows are not drawn again for it, nor mounted again.
  const nestFrom = useRef<Map<string, DOMRect> | null>(null);
  const focusNow = useRef<string | null>(null);
  useLayoutEffect(() => {
    focusNow.current = state.focus;
  }, [state.focus]);
  const nestMs = useRef(0);
  const zoomNest = useCallback(
    (fn: (n: NestState) => ZoomPath) => {
      const el = stage.current;
      nestFrom.current = el
        ? new Map([...el.querySelectorAll<HTMLElement>(".dt-program:not(.dt-pane)")].map((w) => [w.dataset.program ?? "", w.getBoundingClientRect()]))
        : null;
      setNest((n) => {
        const zoom = fn(n);
        return sameZoom(zoom, n.zoom) ? n : { ...n, zoom };
      });
    },
    [],
  );
  // a program drawn scaled down is zoomed to where it has its full size when it is clicked
  const zoomToProgram = useCallback(
    (key: string) =>
      zoomNest((n) => {
        const el = stage.current;
        const w = el?.clientWidth ?? 0;
        const h = el?.clientHeight ?? 0;
        if (!w || !h) return n.zoom;
        const area = { x: primary.x * w, y: primary.y * h, w: primary.w * w, h: primary.h * h };
        return zoomToFit(n.tree, key, area, MIN_TILE);
      }),
    [zoomNest, primary],
  );

  // The handlers of each program's window, made once per program: they read the state when they
  // run, so a window does not draw again only because the desktop did.
  const pin = useCallback(
    (key: string, el: HTMLElement) => {
      // the client sees the solo address with a pin, opens a native window at this place and
      // keeps the overlay's page where it is
      // the talk goes along: the new window goes on with it (it was lost here before, 2026-11-13)
      const talk = talksNow.current[key];
      const href = pinHref(soloHref(key, latestPrefs()?.desktop?.views?.[key], talk), el.getBoundingClientRect());
      if (talk) setTalks(({ [key]: _gone, ...rest }) => rest);
      change((s) => minimise(s, key));
      window.location.assign(href);
    },
    [change, latestPrefs, setTalks, talksNow],
  );
  // one overlay window per screen: a program goes to the next screen's window (the client opens it
  // there on the view it shows here) and leaves this one
  const canSend = overlay && (clientConfig()?.screens ?? 1) > 1;
  const send = useCallback(
    (key: string) => {
      const p = programs.find((x) => x.key === key);
      if (!p) return;
      let asked = false; // a state updater may run twice: the client is asked once
      change((s) => {
        const { module } = viewOf(s, { key, modules: p.modules, first: p.modules[0] ?? "" });
        if (!asked) {
          asked = true;
          queueMicrotask(() => clientCommand("send", { module }));
        }
        return closeProgram(s, key);
      });
    },
    [programs, change],
  );
  const handlers = useMemo(
    () =>
      new Map<string, WindowHandlers>(
        programs.map(({ key, modules: views }) => [
          key,
          {
            // an application's ⚙ opens Settings › Applications › it (phase 4); a program that
            // still lists its own settings view (a template an admin changed) keeps that
            onSettings: views.includes("page.program")
              ? () => change((s) => setView(s, key, { module: "page.program", props: {} }))
              : hasSettings && (APPLICATIONS as readonly string[]).includes(key)
                ? () => change((s) => setView(s, "settings", { module: "page.settings", props: { section: "apps", app: key } }))
                : undefined,
            // a click into a window brings it forward at once; the hub hears of it a moment later
            onFocus: () => change((s) => openProgram(s, key), true),
            onView: (m) => change((s) => setView(s, key, { module: m, props: {} })),
            // eslint-disable-next-line react-hooks/refs -- handler: leave() reads its refs when it runs
            onMinimise: () => leave(key, (s) => minimise(s, key)),
            onMaximise: () => change((s) => toggleMaximise(s, key)),
            onClose: () => leave(key, (s) => closeProgram(s, key)),
            onZoom: () => {
              // the press before the click brought it forward already; a second change at once
              // raced the address (it brought the program back that the address still named)
              if (focusNow.current !== key) change((s) => openProgram(s, key), true);
              // eslint-disable-next-line react-hooks/refs -- handler: the zoom reads its refs when it runs
              zoomToProgram(key);
            },
            free: {
              onGrab: (e, grip) => grab(key, e, grip),
              onPin: (el) => pin(key, el),
              onSend: canSend ? () => send(key) : undefined,
            },
          },
        ]),
      ),
    [programs, change, leave, grab, pin, hasSettings, canSend, send, zoomToProgram],
  );

  // Tiles (overlay): every shown window joins the tiles of the screen it stands on, new ones too.
  // The groups stay while another arrangement is drawn, so they come back as they were; the free
  // windows' places are not touched.
  useEffect(() => {
    if (!tiling) return;
    const loose = visible(state).filter((k) => !tileOf(tileGroups, k));
    if (!loose.length) return;
    putTiles((all) =>
      loose.reduce((acc, k) => {
        const own = boxesNow.current[k];
        const at = own ? Math.max(0, screens.indexOf(screenOf(own, screens))) : 0;
        return tileOf(acc, k) ? acc : tile(acc, k, at);
      }, all),
    );
  }, [tiling, state, tileGroups, screens, putTiles]);

  // The order the windows lie in, the one in front last: a window brought forward goes on top
  // and the others keep their order beneath it (only the one in front was raised before, so
  // overlapping windows changed places on every click).
  const [stack, setStack] = useState<string[]>(() => (state.focus ? [state.focus] : []));
  const [stackTop, setStackTop] = useState(state.focus);
  if (stackTop !== state.focus) {
    // adjusted while drawing (React's pattern for state that follows other state)
    setStackTop(state.focus);
    const top = state.focus;
    if (top) setStack((s) => [...s.filter((k) => k !== top), top]);
  }

  // the places of the windows nobody has moved yet: kept while the program is open
  const [steps, setSteps] = useState(() => cascadeSteps({}, state.open));
  const stepsNow = cascadeSteps(steps, state.open);
  if (stepsNow !== steps) setSteps(stepsNow);

  const nestAspect = size.w > 0 && size.h > 0 ? (size.w * primary.w) / (size.h * primary.h) : 16 / 9;
  // a new program splits the place of the one that was in front before it (the stack's top that is
  // in the tree already)
  const inNest = keysOf(nest.tree);
  const nestTarget = [...stack].reverse().find((k) => inNest.includes(k)) ?? null;
  const nestTree = nesting
    ? syncNest(nest.tree, visible(state), { focus: nestTarget, aspect: nestAspect, zoom: nest.zoom })
    : nest.tree;
  // the program in front is always in view: brought forward from outside the frame, the view zooms
  // out just far enough
  // (the zoom path is made of indices: when the tree changed, it follows the programs it framed)
  const followed = nestTree === nest.tree ? nest.zoom : followZoom(nest.tree, nest.zoom, nestTree);
  const nestZoom = nesting && state.focus ? reveal(nestTree, followed, state.focus) : validZoom(nestTree, followed);
  if (nesting && (nestTree !== nest.tree || !sameZoom(nestZoom, nest.zoom))) {
    // adjusted while drawing, like the stack above: the next drawing has the tree it shows
    setNest({ tree: nestTree, zoom: nestZoom });
  }
  useLayoutEffect(() => {
    const from = nestFrom.current;
    nestFrom.current = null;
    const el = stage.current;
    if (!from || !el || !nestMs.current) return;
    const windows = [...el.querySelectorAll<HTMLElement>(".dt-program:not(.dt-pane)")];
    // the places change at once: the move is the transform below, not the places' own short
    // transition (desktop.css), which would also hide the new place from the measuring
    for (const w of windows) w.style.transition = "none";
    for (const w of windows) {
      const was = from.get(w.dataset.program ?? "");
      if (!was || typeof w.animate !== "function") continue;
      // a zoom that is still moving is taken over from where it is (`was` was read mid-move)
      for (const a of w.getAnimations()) if (a.id === NEST_MOVE) a.cancel();
      const now = w.getBoundingClientRect();
      if (!now.width || !now.height) continue;
      // the window's own scale (a program drawn smaller than its minimum) stays outside the move;
      // such a window turns about its top left corner, the others about their middle
      const s = parseFloat(w.style.getPropertyValue("scale")) || 1;
      const [dx, dy] =
        s < 1
          ? [(was.left - now.left) / s, (was.top - now.top) / s]
          : [was.left + was.width / 2 - (now.left + now.width / 2), was.top + was.height / 2 - (now.top + now.height / 2)];
      // the look's own transform (a paper slip's tilt) stays on while it moves, so it does not jump at the end
      const own = getComputedStyle(w).transform;
      const base = own && own !== "none" ? own : "";
      w.animate(
        [
          { transform: `translate(${dx}px, ${dy}px) scale(${was.width / now.width}, ${was.height / now.height}) ${base}`.trim() },
          { transform: base || "none" },
        ],
        { id: NEST_MOVE, duration: nestMs.current, easing: "ease-out" },
      );
    }
    // measured: the places are final, so the transition coming back starts nothing
    for (const w of windows) w.style.transition = "";
  }, [nest.zoom, nest.tree]);
  // the windows' places read for a zoom belong to that zoom only: one that changed nothing must not
  // leave them for a later move (they would be stale by then)
  useLayoutEffect(() => {
    nestFrom.current = null;
  });
  const nestStep = useCallback(
    (go: "in" | "out" | "all") =>
      zoomNest((n) =>
        go === "all" ? [] : go === "out" ? zoomOut(n.tree, n.zoom) : state.focus ? zoomIn(n.tree, n.zoom, state.focus) : n.zoom,
      ),
    [zoomNest, state.focus],
  );
  // Ctrl+Shift+arrow (#349): the window in front moves to that side of the window next to it, and
  // the others make room (the nest's own split rule); the move plays like a zoom
  const nestMove = useCallback(
    (key: string, dir: keyof typeof NEST_SIDE): boolean => {
      const target = neighbour(windowBoxes(), key, dir);
      if (!target || target === key) return false;
      const el = stage.current;
      nestFrom.current = el
        ? new Map([...el.querySelectorAll<HTMLElement>(".dt-program:not(.dt-pane)")].map((w) => [w.dataset.program ?? "", w.getBoundingClientRect()]))
        : null;
      setNest((n) => {
        const tree = moveProgram(n.tree, key, target, NEST_SIDE[dir]);
        return tree === n.tree ? n : { tree, zoom: followZoom(n.tree, n.zoom, tree) };
      });
      return true;
    },
    [],
  );
  // After Ctrl+arrow the person walks the windows by keyboard: plain arrows go on moving the focus
  // while it sits on a window's frame, until a click or any other key ends the walk (#349). A
  // click alone never starts it, so arrows inside a program keep scrolling and choosing.
  const walking = useRef(false);

  // The keys of the desktop. Attached while the drawing is committed (layout effect), not after
  // it: a passive effect can run a moment after the windows are already on screen, and a key
  // pressed in that gap reached a listener that still knew the earlier state (no window in front
  // while loading, or the window that was in front before), so AltGr+C was lost (#73).
  useLayoutEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && !e.altKey && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        setPalette((p) => !p);
        return;
      }
      if (palette) return;
      // AltGr+C (on Windows Ctrl+Alt): Clipper comes to the window in front, or leaves it
      if (e.ctrlKey && e.altKey && !e.metaKey && e.code === "KeyC" && state.focus) {
        e.preventDefault();
        callTalk(state.focus);
        return;
      }
      if (mod && e.key === "Enter" && state.focus) {
        e.preventDefault();
        focusChat(state.focus);
        return;
      }
      // the nest's levels: Alt+Up in towards the program in front, Alt+Down out, Alt+0 everything
      // a program that took the key for itself (moving a block, a song, a task by Alt+arrow) keeps it
      if (nestKeys && e.altKey && !mod && !e.shiftKey && !typing(e) && !e.defaultPrevented) {
        const go = NEST_KEYS[e.key] ?? null;
        if (go) {
          e.preventDefault();
          nestStep(go);
          return;
        }
      }
      const arrow = arrowDirection(e.key);
      const bare = !e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey;
      // a plain arrow walks on only while the walk lasts and the focus sits on a window's frame
      const walk =
        arrow !== null &&
        bare &&
        walking.current &&
        e.target instanceof HTMLElement &&
        e.target.dataset.program !== undefined;
      if (!walk && e.key !== "Control" && e.key !== "Shift") walking.current = false;
      // Ctrl+Shift+arrow in the nest: the window in front moves that way, the others make room
      // (#349). Not in a text field, where it selects by word.
      if (
        arrow &&
        nestKeys &&
        e.ctrlKey &&
        e.shiftKey &&
        !e.altKey &&
        !e.metaKey &&
        state.focus &&
        !typing(e) &&
        !e.defaultPrevented
      ) {
        if (nestMove(state.focus, arrow)) e.preventDefault();
        return;
      }
      // Ctrl+arrow: the focus goes to the neighbouring window in that direction (every layout), and
      // plain arrows go on from there (the walk above). Not inside a text field: there Ctrl+arrow
      // moves by word or paragraph, and Ctrl+Alt is AltGr on Windows, so an extra modifier would
      // type characters instead.
      const dir = (e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey) || walk ? arrow : null;
      if (dir && !typing(e) && !e.defaultPrevented) {
        const next = neighbour(windowBoxes(), state.focus ?? "", dir);
        if (next) {
          e.preventDefault();
          walking.current = true;
          change((s) => openProgram(s, next));
          requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-program="${next}"]`)?.focus());
        } else if (state.focus) {
          // at the edge the focus stays, and the walk starts (or goes on) from the window in front
          e.preventDefault();
          walking.current = true;
          const here = state.focus;
          if (!walk) document.querySelector<HTMLElement>(`[data-program="${here}"]`)?.focus();
        }
        return;
      }
      if (e.altKey && !mod && /^[1-9]$/.test(e.key)) {
        const p = programs[Number(e.key) - 1];
        if (p) {
          e.preventDefault();
          change((s) => openProgram(s, p.key));
        }
        return;
      }
      // zoomed into the nest, Esc steps out one level before it minimises anything
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        nestKeys &&
        !overlay &&
        nestZoom.length > 0 &&
        !typing(e) &&
        !document.querySelector("[aria-modal='true']")
      ) {
        e.preventDefault();
        nestStep("out");
        return;
      }
      // in the overlay Esc hides the overlay (the client's key), it does not minimise; a page that
      // took Esc for itself (Sheets: back to the list, #148) keeps its window; the single engine
      // has nothing to minimise to (it would leave an empty page)
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        !overlay &&
        !single &&
        state.focus &&
        !typing(e) &&
        !document.querySelector("[aria-modal='true']")
      ) {
        const key = state.focus;
        change((s) => minimise(s, key));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [palette, state.focus, programs, change, focusChat, overlay, single, toggleTalk, nestKeys, nestStep, nestMove, nestZoom.length, callTalk]);
  // a click anywhere ends the keyboard walk: the arrows belong to what was clicked
  useEffect(() => {
    const stop = () => {
      walking.current = false;
    };
    window.addEventListener("pointerdown", stop, true);
    return () => window.removeEventListener("pointerdown", stop, true);
  }, []);

  // Alt+wheel and a touchpad pinch (a wheel event with ctrlKey) zoom the nest: up or apart in, down
  // or together out. A plain wheel stays the programs' scrolling. One gesture is one level: events
  // that follow each other closer than WHEEL_GESTURE_MS belong to the gesture that already zoomed.
  const wheelAt = useRef(0);
  useEffect(() => {
    if (!nestKeys || palette) return undefined;
    const onWheel = (e: WheelEvent) => {
      if (!(e.altKey || e.ctrlKey) || e.deltaY === 0) return;
      e.preventDefault();
      const last = wheelAt.current;
      wheelAt.current = e.timeStamp;
      if (e.timeStamp - last < WHEEL_GESTURE_MS) return;
      nestStep(e.deltaY < 0 ? "in" : "out");
    };
    window.addEventListener("wheel", onWheel, { passive: false });
    return () => window.removeEventListener("wheel", onWheel);
  }, [nestKeys, palette, nestStep]);

  const entries = usePaletteEntries({
    programs,
    modules,
    isAdmin: ctx.isAdmin,
    boot: ui.boot,
    hasSettings,
    focus: state.focus,
    change,
    setPrefs,
    setAddNode,
    callTalk,
    nestKeys,
    nestStep,
    onLogout,
  });

  // the theme's images, loaded with the token (D114); before the early returns: it is a hook
  const css = useThemeAssets(api, safeCss(themeNow));

  if (ui.status === "loading" && !ui.boot) return <ShellLoading />;
  if (!ui.boot) return <ShellFailure unreachable={ui.unreachable} detail={ui.error} onRetry={ui.reload} />;

  const shown = visible(state);
  // a narrow screen shows the one in front; a maximised window only grows (D: the others stay
  // where they are, beneath it)
  const only = narrow || (board && !overlay) ? state.focus : null;
  const maxi = state.maximised && shown.includes(state.maximised) ? state.maximised : null;
  // the nest draws every shown program (too small ones scaled), so none waits for room
  const tiles = overlay || nesting ? shown : inTiles(shown, state.focus, fits(size.w, size.h));
  // one program at a time: the others stay mounted and hidden, so a change of arrangement keeps
  // what is typed in them
  const drawn = single
    ? shown
    : only
    ? shown.filter((k) => k === only)
    : // free windows lie over each other, none waits for room; tiles keep their place under a
      // maximised window, so it goes back there when it is restored
      maxi && !tiles.includes(maxi)
      ? [...tiles, maxi]
      : tiles;
  const customThemes = ui.boot.themes ?? [];
  const themes = allThemes(customThemes);
  const theme = themeNow;
  // the colours the person tuned for this theme (#840), drawn on top of the theme's own
  const tuning = themeTuning(theme, prefs, setPrefs, DEFAULT_HUE);
  const hue = tuning.hue;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches === true;
  // eslint-disable-next-line react-hooks/refs -- the timing of the closing animation is read in event handlers; it follows the theme of this render
  closeMs.current = leaveMs(theme, "close", reduced);
  // eslint-disable-next-line react-hooks/refs -- as above
  overlayMs.current = overlay ? leaveMs(theme, "overlay", reduced) : 0;
  // eslint-disable-next-line react-hooks/refs -- as above: the zoom's length, read when it plays
  nestMs.current = reduced ? 0 : Math.min(Math.max(theme.motion.ms, 0), 2000);
  const rects = layoutRects("tile", drawn.length);
  // the tiled windows' places: per screen, the shown windows of its group (dwindle.ts), with a
  // small gap between them
  const placed = new Map<string, { box: Box; info: TileInfo }>();
  // the nest's places (fractions of the stage): the framed part fills the stage (in the overlay the
  // primary screen), the rest lies outside it; measured in pixels, so a program below its minimum
  // size is scaled rather than squeezed
  const nestPlaced = new Map<string, Placed>();
  if (nesting && !only) {
    const measured = size.w > 0 && size.h > 0;
    const [uw, uh] = measured ? [size.w, size.h] : [1, 1];
    const area = { x: primary.x * uw, y: primary.y * uh, w: primary.w * uw, h: primary.h * uh };
    for (const p of nestRects(nestTree, area, nestZoom, measured ? MIN_TILE : { w: 0, h: 0 }))
      nestPlaced.set(p.key, { ...p, rect: { x: p.rect.x / uw, y: p.rect.y / uh, w: p.rect.w / uw, h: p.rect.h / uh } });
  }
  if (tiling) {
    const aspect = size.w > 0 && size.h > 0 ? size.w / size.h : 16 / 9;
    const gx = size.w > 0 ? 3 / size.w : 0.002;
    const gy = size.h > 0 ? 3 / size.h : 0.003;
    for (const [sk, g] of Object.entries(tileGroups)) {
      const scr = screens[Number(sk)];
      if (!scr) continue;
      const keys = g.keys.filter((k) => drawn.includes(k) && k !== maxi);
      const lay = dwindle(keys.length, scr, keys.map((k) => g.ratios[g.keys.indexOf(k)] ?? 0.5), aspect);
      keys.forEach((k, i) => {
        const rect = lay.rects[i];
        if (!rect) return;
        const split = lay.areas[i];
        placed.set(k, {
          box: inset(rect, gx, gy),
          info: {
            screen: Number(sk),
            index: g.keys.indexOf(k),
            split: split ? (lay.vertical[i] ? "v" : "h") : null,
            area: split ?? null,
          },
        });
      });
    }
  }
  const taskbar = solo ? null : (
    <Taskbar
          programs={programs}
          state={state}
          status={status}
          me={ctx.me}
          theme={theme}
          notices={notices}
          waiting={waiting}
          work={<WorkCounter api={api} tick={ctx.inboxTick} />}
          nav={single}
          onProgram={(key) => {
            // the single engine's navigation shows the program; nothing is minimised there
            if (single) return change((s) => openProgram(s, key));
            // a click on the program in front minimises it: that plays the leaving too
            const next = (s: DesktopState) => taskbarClick(s, key);
            const goes = next(state).minimised.includes(key) && !state.minimised.includes(key);
            if (goes) leave(key, next);
            else change(next);
          }}
          onPalette={() => setPalette(true)}
          start={startProgram ? { key: startProgram, open: () => change((s) => setView(s, startProgram, { module: "page.home", props: {} })) } : undefined}
          onSettings={
            hasSettings ? () => change((s) => setView(s, "settings", { module: "page.settings", props: {} })) : undefined
          }
          onSaveLanguage={onSaveLanguage}
          onLogout={onLogout}
        />
  );
  const look: LookControls = {
    theme,
    themes,
    hue,
    tuned: tuning.tuned,
    onTheme: (l) => void setPrefs({ look: l }),
    onTune: tuning.onTune,
    onSaveLanguage,
  };
  const banner = ui.error ? (
    <p className="bad dt-banner" role="alert">
      {ui.error}
    </p>
  ) : noFigure ? (
    <p className="dt-banner" role="status" data-testid="no-figure">
      {t("figure.dock.none")}
    </p>
  ) : null;

  // where the primary screen lies in the overlay's window (the taskbar, the hint, the single engine)
  const onPrimary: CSSProperties = { left: pct(primary.x), top: pct(primary.y), width: pct(primary.w), height: pct(primary.h) };
  const nav = singleNav(theme);
  const stageEl = (
  <main
    className="dt-stage"
    ref={stage}
    // the single engine's navigation has its own place in `.dt-single`: no room kept for a taskbar
    style={ownScreenOnly && !single ? barRoom : undefined}
  >
    {board && (
      <Dashboard
        theme={theme}
        programs={programs}
        modules={modules}
        ctx={ctx}
        boot={ui.boot}
        covered={!overlay && drawn.length > 0}
        onOpen={(v) => change((s) => setView(s, v.program, { module: v.module, props: {} }))}
        // in the overlay the grid lies on the primary screen, clear of its taskbar
        style={
          overlay
            ? {
                left: pct(primary.x),
                top: pct(primary.y),
                width: pct(primary.w),
                height: pct(primary.h),
                // its own gap (desktop.css) plus the room of the taskbar on that side
                ...(ownScreenOnly
                  ? {
                      paddingTop: `calc(0.5rem + ${barRoom.top}px)`,
                      paddingRight: `calc(0.5rem + ${barRoom.right}px)`,
                      paddingBottom: `calc(0.5rem + ${barRoom.bottom}px)`,
                      paddingLeft: `calc(0.5rem + ${barRoom.left}px)`,
                    }
                  : {}),
              }
            : undefined
        }
      />
    )}
    {drawn.map((key, i) => {
      const program = programs.find((p) => p.key === key);
      const info = infos.find((p) => p.key === key);
      const own = overlay ? (boxes[key] ?? firstBox(steps[key] ?? i, primary)) : null;
      const big = key === maxi && !only;
      // the overlay maximises a program on the screen it stands on, not over all of them
      const tiledHere = placed.get(key);
      const nestHere = big ? undefined : nestPlaced.get(key);
      const r = single
        ? WHOLE
        : big
          ? own
            ? screenOf(own, screens)
            : WHOLE
          : (nestHere?.rect ?? tiledHere?.box ?? own ?? rects[i]);
      if (!program || !info || !r) return null;
      // a program smaller than its minimum is laid out at that size and drawn scaled down
      const scale = nestHere ? Math.max(0.001, Math.round(nestHere.scale * 1000) / 1000) : 1;
      const style: CSSProperties = {
        left: pct(r.x),
        top: pct(r.y),
        width: pct(r.w / scale),
        height: pct(r.h / scale),
        // scaled from its top left corner, where its place starts; the others keep the look's origin
        ...(scale < 1 ? { transformOrigin: "0 0", scale: String(scale) } : {}),
        // the order they lie in; a maximised window lies above the rest
        zIndex: 1 + Math.max(0, stack.indexOf(key)) + (big ? stack.length + 1 : 0),
      };
      const h = handlers.get(key);
      if (!h) return null;
      const view = viewOf(state, info);
      const behind = single && key !== state.focus;
      if (behind) style.display = "none";
      const talk = behind ? undefined : talks[key];
      // the folded-out talk takes the right part of the window's frame, below its title bar
      if (talk?.open) (style as Record<string, string | number>)["--talk-share"] = TALK_SHARE;
      return (
        <Fragment key={key}>
        <ShownContext.Provider value={!behind}>
        <ProgramWindow
          program={program}
          view={view}
          focused={state.focus === key}
          maximised={big || single}
          closing={closing.has(key)}
          modules={modules}
          ctx={ctx}
          boot={ui.boot}
          chrome={chrome}
          style={style}
          onFocus={h.onFocus}
          onView={h.onView}
          onMinimise={h.onMinimise}
          onMaximise={h.onMaximise}
          onClose={h.onClose}
          onSettings={h.onSettings}
          // the single engine's program is not moved or sized, but it can be pinned or sent on
          free={overlay && !nesting ? h.free : undefined}
          scaled={scale < 1}
          unframed={nestHere ? !nestHere.framed : false}
          onZoom={h.onZoom}
          tile={tiledHere?.info}
        />
        </ShownContext.Provider>
        {talk && figure && (
          <ClipperDock
            api={api}
            figure={figure}
            program={key}
            programTitle={programTitle(program, t)}
            module={view.module}
            props={view.props}
            viewTitle={viewTitle(view.module, t)}
            expanded={talk.open}
            // no room above the title bar at the screen's top edge (maximised, upper tiles)
            atTop={r.y < 0.08}
            conversationId={talk.conversationId}
            onConversation={(id) => changeTalk(key, { conversationId: id })}
            onExpand={(open) => changeTalk(key, { open })}
            style={{
              ...talkPlace(r, talk.open),
              zIndex: Number(style.zIndex) + 1,
              ["--pg-hue" as string]: String(programHue(key)),
            }}
            onClose={() => toggleTalk(key)}
          />
        )}
        </Fragment>
      );
    })}
    {snapPreview && (
      <div
        className="dt-snap-preview"
        aria-hidden="true"
        style={{ left: pct(snapPreview.x), top: pct(snapPreview.y), width: pct(snapPreview.w), height: pct(snapPreview.h) }}
      />
    )}
    {(single ? !state.focus || !drawn.includes(state.focus) : drawn.length === 0) && !board && (
      <div className="dt-empty">
        <p>{t("desktop.empty")}</p>
        <button type="button" className="primary" onClick={() => setPalette(true)}>
          {t("desktop.palette")}
        </button>
      </div>
    )}
  </main>
  );

  return (
    <LookContext.Provider value={look}>
    <div
      className={`dt-root dt-look-${theme.base ?? "terminal"} dt-theme-${theme.key} dt-engine-${board ? "dashboard" : single ? "single" : "desktop"} dt-bar-${theme.bar.position}${solo ? " dt-solo" : ""}${overlay ? " dt-overlay" : ""}${overlayMark ? ` dt-${overlayMark}` : ""}`}
      data-motion={theme.motion.style}
      data-close={theme.motion.close ?? "none"}
      data-overlay-motion={theme.motion.overlay ?? "none"}
      style={{
        ["--ws-hue" as string]: String(hue),
        ["--ws-sat" as string]: "70%",
        ["--dt-ms" as string]: `${theme.motion.ms}ms`,
      }}
    >
      {css && <style data-testid="theme-css">{css}</style>}
      {tuning.css && <style data-testid="theme-tune">{tuning.css}</style>}
      <NewBuildNotice tick={uiTick} />
      {!overlay && banner}
      {!overlay && <PersonaPrompt api={api} />}
      {single && overlay && (
        <div className="dt-screen" style={onPrimary}>
          {banner}
          <PersonaPrompt api={api} />
        </div>
      )}
      {/* the same elements in every arrangement: switching it mounts no window again */}
      <div className={single ? `dt-single dt-single-${nav}` : "dt-arrange"} style={single && overlay ? onPrimary : undefined}>
        {single && nav === "palette" && !solo && (
          <div className="dt-single-find">
            <button type="button" aria-label={t("desktop.paletteSearch")} onClick={() => setPalette(true)}>
              <span aria-hidden="true">⌕</span> <span className="dt-label">{t("desktop.paletteSearch")}</span>{" "}
              <kbd aria-hidden="true">{t("desktop.paletteKey")}</kbd>
            </button>
          </div>
        )}
        {stageEl}
        {single ? (
          nav !== "palette" && taskbar
        ) : overlay ? (
          <div className="dt-screen" ref={screenArea} style={onPrimary}>
            {banner}
            <PersonaPrompt api={api} />
            {taskbar}
          </div>
        ) : (
          taskbar
        )}
      </div>
      <FrameMeter />
      {palette && <CommandPalette entries={entries} onClose={() => setPalette(false)} />}
      {addNode && <AddNodeDialog api={api} onClose={() => setAddNode(false)} />}
    </div>
    </LookContext.Provider>
  );
}
