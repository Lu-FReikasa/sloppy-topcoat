// The dashboard engine (D113, #41): a grid of the theme's regions, each showing the registered
// views the theme places in it, from several programs at once. This file holds what the engine
// decides; Dashboard.tsx draws it.
import { currentModule, moduleMeta, partOf, UNLISTED } from "../layout/modules/meta";
import type { UiModuleInfo, Workspace } from "../layout/types";
import { placedViews, regionNames, themeProblems, type ThemeManifest } from "./theme";

/** A view placed on the dashboard: the program it belongs to and the page (module) it shows. */
export interface BoardView {
  program: string;
  module: string;
}

/** A region of the grid with the views the person can see there, in the theme's order. */
interface BoardRegion {
  name: string;
  views: BoardView[];
}

/** `<plug-in>:<view id>` as a program and a module; null for anything else. */
export function parseView(ref: string): BoardView | null {
  const at = ref.indexOf(":");
  if (at < 1 || at === ref.length - 1) return null;
  return { program: ref.slice(0, at), module: currentModule(ref.slice(at + 1)) };
}

/** Whether a program has a view: it lists it, it lists the view that one is opened from, or the
 *  view is a section of its Settings (the same places the hub accepts, `unlisted_views`). */
const has = (modules: readonly string[], view: string): boolean =>
  [view, UNLISTED[view], partOf(view)?.module].some((m) => m !== undefined && modules.includes(m));

/** The regions of a dashboard theme and what stands in each, for this person: a view whose program
 *  the person is not offered, which that program does not have, or which the person may not open
 *  (an admin page for someone else) is left out; so is a view that only opens on a record
 *  (`needsProps`). The dashboard has one grid for every program: it reads the views placed for
 *  `*`. A region keeps its place in the grid even when nothing stands in it. */
export function boardRegions(
  theme: Pick<ThemeManifest, "regions" | "views">,
  programs: readonly Pick<Workspace, "key" | "modules">[],
  modules: ReadonlyMap<string, UiModuleInfo>,
): BoardRegion[] {
  const byKey = new Map(programs.map((p) => [p.key, p]));
  const seen = (views: readonly BoardView[], v: BoardView, i: number) =>
    views.findIndex((w) => w.program === v.program && w.module === v.module) === i;
  const shown = (v: BoardView | null): v is BoardView => {
    const program = v ? byKey.get(v.program) : undefined;
    const meta = v ? moduleMeta(v.module) : undefined;
    return (
      !!v && !!program && has(program.modules, v.module) && !!meta && !meta.needsProps && (modules.get(v.module)?.allowed ?? false)
    );
  };
  return regionNames(theme).map((name) => ({
    name,
    views: placedViews(theme, "*", name)
      .map(parseView)
      .filter(shown)
      .filter((v, i, all) => seen(all, v, i)),
  }));
}

/** The CSS grid the theme's regions make, or null when they make none (no regions, or regions the
 *  web build would refuse: then the engine stacks the regions in one column). */
export function boardGrid(theme: ThemeManifest): { areas: string; columns?: string; rows?: string } | null {
  const areas = theme.regions?.areas;
  if (!areas?.length) return null;
  if (themeProblems(theme).some((p) => p.startsWith("regions"))) return null;
  return {
    // the cells of a row, split at runs of spaces: "  a   b " is ["a", "b"] (a row has no other blanks)
    areas: areas.map((row) => `"${row.trim().split(/\s+/).join(" ")}"`).join(" "),
    ...(theme.regions?.columns ? { columns: theme.regions.columns } : {}),
    ...(theme.regions?.rows ? { rows: theme.regions.rows } : {}),
  };
}
