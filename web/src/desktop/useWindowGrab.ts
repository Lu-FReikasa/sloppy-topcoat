// Moving and sizing a window of the overlay with the pointer (Desktop.tsx; moved here for #510).
import { useCallback, type Dispatch, type PointerEvent as ReactPointerEvent, type RefObject, type SetStateAction } from "react";
import { onScreens, saveBoxes, sizeBox, snapLines, snapMove, snapSize, zoneAt, MIN, type Box, type Grip } from "./floating";
import { ratioAt, setRatio, swap, tile, type Tiles } from "./dwindle";
import { talkPlace } from "./talkPlace";
import { pct } from "./tiling";

export interface GrabDeps {
  stage: RefObject<HTMLElement | null>;
  screens: Box[];
  primary: Box;
  boxesNow: RefObject<Record<string, Box>>;
  setBoxes: Dispatch<SetStateAction<Record<string, Box>>>;
  setPreview: Dispatch<SetStateAction<Box | null>>;
  putTiles: (fn: (t: Tiles) => Tiles) => void;
}

export function useWindowGrab({ stage, screens, primary, boxesNow, setBoxes, setPreview, putTiles }: GrabDeps) {
  // Moving and sizing a window does not go through React: the pointer's moves are gathered to one
  // per frame and written to this window's element only (a move as a transform, which the
  // compositor does without layout); the box is set once, when the pointer lets go.
  // A free window snaps to screen and window edges and, dragged to a screen's edge, takes a half,
  // a quarter or the whole screen (Alt held: no snapping). A tiled window swaps places with the
  // tile it is let go on, or joins the tiles of another screen; its divider moves the split.
  return useCallback((key: string, e: ReactPointerEvent<HTMLElement>, grip: Grip) => {
    const area = stage.current?.getBoundingClientRect();
    const el = e.currentTarget.closest<HTMLElement>(".dt-program");
    if (e.button !== 0 || !el || !area || !area.width || !area.height) return;
    // where the window stands now, as drawn (its own box, or the first place it got): the
    // fractions of its style, read without a layout
    const frac = (v: string) => parseFloat(v) / 100;
    const boxOf = (node: HTMLElement): Box => ({
      x: frac(node.style.left),
      y: frac(node.style.top),
      w: frac(node.style.width),
      h: frac(node.style.height),
    });
    const start = boxOf(el);
    if (![start.x, start.y, start.w, start.h].every(Number.isFinite)) return;
    e.preventDefault();
    const tiled = el.dataset.tileScreen !== undefined;
    const others = [...(stage.current?.querySelectorAll<HTMLElement>(".dt-program:not(.dt-pane)") ?? [])].filter((n) => n !== el);
    const lines = snapLines(others.map(boxOf), screens);
    const t = { x: 12 / area.width, y: 12 / area.height }; // snap within 12 px
    const edge = { x: 6 / area.width, y: 6 / area.height }; // a zone within 6 px of a screen edge
    const min = { w: MIN.w * primary.w, h: MIN.h * primary.h };
    const [x0, y0] = [e.clientX, e.clientY];
    const at = (ev: PointerEvent) => [(ev.clientX - area.left) / area.width, (ev.clientY - area.top) / area.height] as const;
    let last = start;
    let zone: Box | null = null;
    let ratio: number | null = null;
    let frame = 0;
    let shown = "";
    const show = (b: Box | null) => {
      const k = b ? `${b.x},${b.y},${b.w},${b.h}` : "";
      if (k !== shown) {
        shown = k;
        setPreview(b);
      }
    };
    // Clipper attached to this window moves with it in the same frame (he hung behind until the
    // window was let go, 2026-11-12): at its upper right corner, or the column inside its frame
    const docks = [...(stage.current?.querySelectorAll<HTMLElement>(`[data-dock-for="${key}"]`) ?? [])];
    const placeDocks = (b: Box) => {
      for (const d of docks) Object.assign(d.style, talkPlace(b, d.dataset.talk === "column"));
    };
    const draw = () => {
      frame = 0;
      if (grip === "move") {
        // the property `translate`, not `transform`: a theme's animation that keeps its last frame
        // holds `transform` and would keep the window in place until it is let go (live 2026-11-16)
        const move = `${(last.x - start.x) * area.width}px ${(last.y - start.y) * area.height}px`;
        el.style.setProperty("translate", move);
        for (const d of docks) d.style.setProperty("translate", move);
      } else if (!tiled) {
        el.style.left = pct(last.x);
        el.style.top = pct(last.y);
        el.style.width = pct(last.w);
        el.style.height = pct(last.h);
        placeDocks(last);
      }
    };
    const onMove = (ev: PointerEvent) => {
      const [px, py] = at(ev);
      const free = sizeBox(start, grip, (ev.clientX - x0) / area.width, (ev.clientY - y0) / area.height, min);
      if (tiled && grip !== "move") {
        // the divider after this tile: a preview of the tile's new size, set on letting go
        const [ax, ay, aw, ah] = (el.dataset.tileArea ?? "").split(",").map(Number) as [number, number, number, number];
        const split = { x: ax, y: ay, w: aw, h: ah };
        const vertical = el.dataset.tileSplit === "v";
        ratio = ratioAt(split, vertical, px, py);
        show(vertical ? { ...split, w: split.w * ratio } : { ...split, h: split.h * ratio });
        return;
      }
      if (tiled || ev.altKey) {
        last = free;
        zone = null;
        show(null);
      } else {
        const z = grip === "move" ? zoneAt(px, py, screens, edge.x, edge.y) : null;
        zone = z?.box ?? null;
        last = z ? free : snapSize(free, grip, lines, t.x, t.y, min);
        if (grip === "move" && !z) last = snapMove(free, lines, t.x, t.y);
        show(zone);
      }
      if (!frame) frame = requestAnimationFrame(draw);
    };
    const onUp = (ev: PointerEvent) => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      if (frame) cancelAnimationFrame(frame);
      document.documentElement.classList.remove("tc-dragging");
      el.classList.remove("dt-moving");
      el.style.removeProperty("translate");
      for (const d of docks) d.style.removeProperty("translate");
      show(null);
      if (tiled) {
        const screen = Number(el.dataset.tileScreen);
        if (grip !== "move") {
          const index = Number(el.dataset.tileIndex);
          if (ratio !== null) putTiles((all) => setRatio(all, screen, index, ratio as number));
          return;
        }
        // let go on another tile: the two change places; on another screen: join its tiles
        const [px, py] = at(ev);
        const target = others.find((n) => {
          if (n.dataset.tileScreen === undefined) return false;
          const b = boxOf(n);
          return px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h;
        });
        const other = target?.dataset.program;
        if (other) {
          putTiles((all) => swap(all, key, other));
          return;
        }
        const to = screens.findIndex((sc) => px >= sc.x && px <= sc.x + sc.w && py >= sc.y && py <= sc.y + sc.h);
        if (to >= 0 && to !== screen) putTiles((all) => tile(all, key, to));
        return;
      }
      // a zone, or let go between two screens (where nobody sees it): onto the nearest one
      last = zone ?? onScreens(last, screens);
      // the element stands where React will put it, before React does (no jump back for a frame)
      el.style.left = pct(last.x);
      el.style.top = pct(last.y);
      el.style.width = pct(last.w);
      el.style.height = pct(last.h);
      placeDocks(last);
      setBoxes((b) => ({ ...b, [key]: last }));
      saveBoxes({ ...boxesNow.current, [key]: last });
    };
    document.documentElement.classList.add("tc-dragging");
    el.classList.add("dt-moving");
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }, [screens, primary, putTiles, stage, boxesNow, setBoxes, setPreview]);
}
