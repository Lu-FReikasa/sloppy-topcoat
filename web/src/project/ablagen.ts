import type { Project } from "./types";

/** One row of the side list: an Ablage (a top-level project) or an Akte below it (D138). */
export interface ShelfRow {
  project: Project;
  /** 0 = Ablage, 1 = Akte, 2 = older and deeper than the rule allows (shown flagged) */
  depth: 0 | 1 | 2;
  tooDeep: boolean;
}

/** The projects as Ablagen with their Akten below each, in the order the hub gave them. A project
 * whose parent is not in the list (trashed, or deeper still) stands on its own at the top level;
 * the hub's `too_deep` flag is kept, never worked out again here. */
export function shelve(projects: Project[]): ShelfRow[] {
  const ids = new Set(projects.map((p) => p.id));
  const children = new Map<string, Project[]>();
  for (const p of projects) {
    if (p.parent_id && ids.has(p.parent_id)) {
      const list = children.get(p.parent_id) ?? [];
      list.push(p);
      children.set(p.parent_id, list);
    }
  }
  const rows: ShelfRow[] = [];
  const placed = new Set<string>();
  const put = (p: Project, depth: 0 | 1 | 2) => {
    if (placed.has(p.id)) return;
    placed.add(p.id);
    rows.push({ project: p, depth, tooDeep: Boolean(p.too_deep) });
    if (depth < 2)
      for (const c of children.get(p.id) ?? []) put(c, depth === 0 ? 1 : 2);
  };
  for (const p of projects)
    if (!p.parent_id || !ids.has(p.parent_id)) put(p, 0);
  // what is left sits in a loop or below a row placed at depth 2: list it flat, never drop it
  for (const p of projects) put(p, 0);
  return rows;
}

/** The projects a new Akte may go into: the Ablagen (top level, not in the trash, not the system's
 *  project for what is not assigned yet). */
export function ablagen(projects: Project[]): Project[] {
  return projects.filter((p) => !p.parent_id && !p.trashed_at && !p.inbox);
}

type Words = (key: string) => string;

/** The name a project is shown under: the system's inbox project is no Akte a person named. */
export function projectName(project: Project, t: Words): string {
  return project.inbox ? t("project.notAssigned") : project.title;
}

/** How an entry is named across projects ("Topcoat 1.3"), with the shown name of its project. */
export function nodeRef(
  node: { ref: string; project_id: string },
  projects: Project[] | null,
  t: Words,
): string {
  const home = projects?.find((p) => p.id === node.project_id);
  return home?.inbox && node.ref.startsWith(home.title)
    ? projectName(home, t) + node.ref.slice(home.title.length)
    : node.ref;
}
