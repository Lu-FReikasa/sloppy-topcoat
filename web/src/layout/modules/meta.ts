// The modules of the web build, as data (ARCHITECTURE D60). Which module opens which page,
// what it is called, whether it needs the admin role or a tool group, and how big a free-floating
// shell makes it by default. What a module *renders* is in `render.tsx`; this file has no React so
// that the tests and the hub's manifest (`proto/ui/modules.json`) can be compared with it.
import moved from "../../../../proto/ui/moved.json";
import { docOfLibraryId } from "../../desktop/docs";
import type { Route } from "../../route";

interface ModuleMeta {
  /** Dotted, stable, never reused: it is stored in layout documents. */
  id: string;
  /** i18n key of the title. */
  titleKey: string;
  kind: "page" | "widget";
  /** Needs the admin role. */
  admin: boolean;
  /** A tool group that must not be denied for the person. */
  needs?: string;
  /** The `Route["view"]` this module shows, so an address can open it. */
  view?: Route["view"];
  /** The names of the props it takes (`#/tasks/<id>` is `{id}`). */
  props?: readonly string[];
  /** Cannot be opened without them (a node page needs a node): it is not offered in "add window". */
  needsProps?: boolean;
}

const page = (
  id: string,
  titleKey: string,
  view: Route["view"],
  extra: Partial<ModuleMeta> = {},
): ModuleMeta => ({ id, titleKey, kind: "page", admin: false, view, ...extra });

export const MODULES: readonly ModuleMeta[] = [
  page("page.home", "home.title", "start"),
  page("page.running", "running.title", "start"),
  page("page.chat", "header.chat", "chat", { props: ["id"] }),
  page("page.chat.research", "workspace.research", "chat"),
  page("page.chat.dev", "workspace.dev", "chat"),
  page("page.chat.admin", "workspace.admin", "chat"),
  page("page.chat.project", "workspace.project", "chat"),
  { id: "page.incognito", titleKey: "incognito.title", kind: "page", admin: false },
  // D127 V5: talking with the assistant, its own conversations (opened at one by `id`)
  { id: "page.voice", titleKey: "voice.page.title", kind: "page", admin: false, props: ["id"] },
  { id: "page.themes", titleKey: "header.themes", kind: "page", admin: true },
  // the theme workshop: a theme talked into shape, drawn live (opened from a task or the themes)
  { id: "page.theme-workshop", titleKey: "header.themeWorkshop", kind: "page", admin: true, props: ["task", "base", "key"] },
  page("page.handovers", "handover.title", "handovers", { props: ["from", "incognito", "id"] }),
  page("page.tasks", "header.tasks", "tasks", { props: ["id"], needsProps: true }),
  page("page.library", "header.library", "library", { props: ["id"] }),
  page("page.archive", "header.archive", "archive"),
  // a document of the Ablage in a window of its own (desktop/docs.ts): opened only from the list
  { id: "page.document", titleKey: "shelf.document", kind: "page", admin: false, props: ["kind", "id", "title"], needsProps: true },
  page("page.wiki", "header.wiki", "wiki", { props: ["id"] }),
  page("page.sheets", "header.sheets", "sheets", { props: ["id", "tab", "proposal"] }),
  { id: "page.program", titleKey: "program.title", kind: "page", admin: false },
  page("page.memory", "header.memory", "memory"),
  page("page.knowledge", "header.knowledge", "knowledge", { needs: "notes" }),
  { id: "page.research", titleKey: "research.title", kind: "page", admin: false },
  page("page.project", "header.project", "project", { props: ["project", "node"] }),
  page("page.instructions", "header.instructions", "instructions"),
  page("page.settings", "header.settings", "settings", { props: ["section", "app", "focus"] }),
  page("page.overview", "header.overview", "overview", { admin: true }),
  page("page.node", "layout.module.node", "node", { admin: true, props: ["id"], needsProps: true }),
  page("page.models", "header.models", "models", { admin: true }),
  page("page.model", "layout.module.model", "model", { admin: true, props: ["name"], needsProps: true }),
  page("page.scheduling", "header.scheduling", "scheduling", { admin: true }),
  { id: "page.applications", titleKey: "applications.title", kind: "page", admin: true },
  // the registry of data plug-ins (D105)
  { id: "page.plugins", titleKey: "plugins.title", kind: "page", admin: true },
  page("page.releases", "header.releases", "releases", { admin: true }),
  page("page.params", "header.params", "params", { admin: true }),
  page("page.programs", "header.programs", "programs", { admin: true }),
  page("page.inventory", "header.inventory", "inventory", { admin: true, needs: "host" }),
  page("page.identity", "header.identity", "identity", { admin: true, needs: "identity" }),
  page("page.repos", "header.repos", "repos", { admin: true, needs: "workshop" }),
  page("page.workshop", "header.workshop", "workshop", { admin: true, needs: "workshop" }),
  { id: "page.files", titleKey: "header.files", kind: "page", admin: true, needs: "workshop" },
  // D139 item 5: what the agents may read, every release, the deny list (no workshop needed)
  { id: "page.file-access", titleKey: "fileAccess.title", kind: "page", admin: true },
  // D139 item 1: the saved folders of a node, read only through its files.* (no workshop needed)
  { id: "page.machine-files", titleKey: "machineFiles.title", kind: "page", admin: true },
  page("page.care", "header.care", "care", { admin: true }),
  // D145: the infrastructure knowledge base
  { id: "page.kb", titleKey: "header.kb", kind: "page", admin: true },
  { id: "page.sources", titleKey: "header.sources", kind: "page", admin: true, needs: "notes" },
  page("page.access", "header.access", "access", { admin: true }),
  {
    id: "layout.workspaces",
    titleKey: "layout.module.workspaces",
    kind: "widget",
    admin: true,
  },
];

const BY_ID = new Map(MODULES.map((m) => [m.id, m]));

export function moduleMeta(id: string): ModuleMeta | undefined {
  return BY_ID.get(id);
}

interface MovedProgram {
  program: string;
  module: string;
  others?: Record<string, string>;
}
interface MovedTab {
  module: string;
  section?: string;
}

/** Where the programs, views and tabs of an earlier navigation are now (proto/ui/moved.json, #182):
 *  a saved desktop, a theme and an old link still name them. The hub reads the same file. */
const MOVED: {
  programs: Record<string, MovedProgram>;
  views: Record<string, string>;
  sections: Record<string, string>;
  unlisted: Record<string, string>;
  tabs: Record<string, Record<string, MovedTab>>;
} = moved;

/** The module that shows today what `id` showed when it was written down. */
export function currentModule(id: string): string {
  return MOVED.views[id] ?? id;
}

/** A program that has no place in the navigation any more, and where its views went. */
export function movedProgram(key: string): MovedProgram | undefined {
  return Object.hasOwn(MOVED.programs, key) ? MOVED.programs[key] : undefined;
}

/** Views no program lists, with the view they are opened from. */
export const UNLISTED: Readonly<Record<string, string>> = MOVED.unlisted;

export const KNOWN_MODULES: ReadonlySet<string> = new Set(MODULES.map((m) => m.id));

type Props = Record<string, string | number | boolean | null>;

/** Pages no program lists because they are a part of another view: their address opens that view
 *  there. */
const PART_OF: Record<string, { module: string; props: Props }> = {
  "page.chat.research": { module: "page.chat", props: {} },
  "page.chat.dev": { module: "page.chat", props: {} },
  "page.chat.admin": { module: "page.chat", props: {} },
  "page.chat.project": { module: "page.chat", props: {} },
  // each node's page has its own
  "page.inventory": { module: "page.overview", props: {} },
  ...Object.fromEntries(
    Object.entries(MOVED.sections).map(([id, section]) => [id, { module: "page.settings", props: { section } }]),
  ),
};

/** The view that shows a page no program lists, or undefined. */
export function partOf(id: string): { module: string; props: Props } | undefined {
  return PART_OF[id];
}

/** The prop that names a part of a view: a section of Settings, a tab of any other. */
const partProp = (module: string) => (module === "page.settings" ? "section" : "tab");

/** A view at a tab (in Settings: a section) it once had, as the view that shows it now; any other
 *  as it is. */
export function tabMoved(module: string, props: Props): { module: string; props: Props } {
  const prop = partProp(module);
  const part = props[prop];
  const tabs = MOVED.tabs[module];
  const to = typeof part === "string" && tabs && Object.hasOwn(tabs, part) ? tabs[part] : undefined;
  if (!to) return { module, props };
  const { [prop]: _gone, ...rest } = props;
  return { module: to.module, props: to.section ? { ...rest, section: to.section } : rest };
}

/** The address of a view by its module (`#/v/file-access`), optionally at one of its tabs or, in
 *  Settings, at a section. Every module has one; a view that needs to know what to show (a node, a
 *  model) is opened from its list instead. */
export function moduleHref(id: string, part?: string): string {
  return `#/v/${id.replace(/^page\./, "")}${part ? `/${part}` : ""}`;
}

function viewOfName(name: string, part?: string): { module: string; props: Props } | null {
  const meta = BY_ID.get(currentModule(`page.${name}`)) ?? BY_ID.get(name);
  if (!meta || meta.needsProps) return null;
  const asked: Props = part ? { [partProp(meta.id)]: part } : {};
  const now = tabMoved(meta.id, asked);
  if (now.props !== asked) return now;
  const home = PART_OF[meta.id];
  if (home) return home;
  return now;
}

/** The module and props an address stands for, or null: the workspaces of today, and the bare
 *  address (`#/`), which names no page and keeps the workspace the person used last. Retired
 *  addresses (bookmarks of pages that became a tab or a section) lead to their new home; an
 *  address nobody knows leads to the Overview, which says so (`moved`). */
export function routeToModule(route: Route): { module: string; props: Props; moved?: true } | null {
  switch (route.view) {
    case "w": {
      // a program that left the navigation (`#/w/research`): the view it opened on
      const to = route.key ? movedProgram(route.key) : undefined;
      return to ? { module: to.module, props: {} } : null;
    }
    case "start":
      return null;
    case "unknown":
      return { module: "page.home", props: {}, moved: true };
    case "view":
      return viewOfName(route.name, route.part) ?? { module: "page.home", props: {}, moved: true };
    // the menu of everything is gone: the Overview
    case "more":
      return { module: "page.home", props: {} };
    case "research":
      return { module: "page.research", props: {} };
    // pages that became a tab of a view or a section of Settings (phase 4)
    case "params":
    case "identity":
    case "memory":
    case "instructions":
      return PART_OF[`page.${route.view}`] ?? null;
    case "talk":
      return { module: "page.chat", props: {} };
    case "library": {
      // an address of a document opens the document's own window
      const doc = route.id ? docOfLibraryId(route.id) : null;
      if (doc) return { module: "page.document", props: { kind: doc.kind, id: doc.id } };
      return { module: "page.library", props: {} };
    }
    case "chat":
    case "tasks":
    case "wiki":
    case "handovers":
      return { module: `page.${route.view}`, props: route.id ? { id: route.id } : {} };
    case "sheets":
      return {
        module: "page.sheets",
        props: {
          ...(route.id ? { id: route.id } : {}),
          ...(route.tab ? { tab: route.tab } : {}),
          ...(route.proposal ? { proposal: route.proposal } : {}),
        },
      };
    case "node":
      return { module: "page.node", props: { id: route.id } };
    case "project":
      return {
        module: "page.project",
        props: { ...(route.project ? { project: route.project } : {}), ...(route.node ? { node: route.node } : {}) },
      };
    case "model":
      return { module: "page.model", props: { name: route.name } };
    default: {
      const m = MODULES.find((x) => x.view === route.view);
      return m ? { module: m.id, props: {} } : null;
    }
  }
}
