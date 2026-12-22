// The seven areas of the navigation as the hub's bootstrap offers them to an admin
// (hub/src/topcoat_hub/ui/seeds.py), for the layout checks: real names, and as many views.
import { readFileSync } from "node:fs";

const MODULES = JSON.parse(
  readFileSync(new URL("../../../proto/ui/modules.json", import.meta.url), "utf8"),
).modules;

const AREAS = [
  ["chat", "workspace.start", "tc", ["page.home", "page.running", "page.chat", "page.archive", "page.incognito", "page.voice"]],
  ["project", "workspace.project", "#", ["page.project", "page.library", "page.research"]],
  ["sheets", "workspace.sheets", "♪", ["page.sheets"]],
  ["wiki", "workspace.knowledge", "W", ["page.wiki", "page.kb", "page.knowledge"]],
  ["admin", "workspace.homelab", "**", ["page.overview", "page.models", "page.machine-files"]],
  ["dev", "workspace.dev", "{}", ["page.workshop", "page.repos", "page.releases"]],
  ["settings", "workspace.settings", "::", ["page.settings"]],
];

/** A bootstrap with the areas instead of the fake hub's programs. */
export const withAreas = (boot) => ({
  ...boot,
  modules: MODULES.map((m) => ({ needs: null, ...m, allowed: true })),
  workspaces: AREAS.map(([key, title_key, icon, modules], i) => ({
    ...boot.workspaces[0],
    key,
    title: key,
    title_key,
    icon,
    modules,
    position: (i + 1) * 10,
  })),
});
