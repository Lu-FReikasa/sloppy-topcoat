/** The research dossiers by topic in the wiki (D164): their ids in the wiki's address and the tree
 *  of their topics. A dossier is no wiki page; it is read in the library (Ablage). */
import type { Dossier } from "../types";

const PREFIX = "dossier:";

/** The folder's key among the closed ones; no folder of the person can have it. */
export const LIBRARY_FOLDER = "/knowledge";

export const dossierPageId = (reportId: string): string => PREFIX + reportId;

export const dossierId = (id: string | undefined): string | undefined => (id?.startsWith(PREFIX) ? id.slice(PREFIX.length) : undefined);

export interface TopicFolder {
  name: string;
  /** "Area/Subject"; "" for the dossiers not sorted yet. */
  path: string;
  folders: TopicFolder[];
  dossiers: Dossier[];
}

const byName = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });

export function topicTree(dossiers: readonly Dossier[]): TopicFolder {
  const root: TopicFolder = { name: "", path: "", folders: [], dossiers: [] };
  for (const d of dossiers) {
    let node = root;
    for (const name of d.topic.split("/").filter(Boolean)) {
      let next = node.folders.find((f) => f.name === name);
      if (!next) {
        next = { name, path: node.path ? `${node.path}/${name}` : name, folders: [], dossiers: [] };
        node.folders.push(next);
      }
      node = next;
    }
    node.dossiers.push(d);
  }
  const sort = (f: TopicFolder) => {
    f.folders.sort((a, b) => byName(a.name, b.name));
    f.dossiers.sort((a, b) => byName(a.title, b.title));
    f.folders.forEach(sort);
  };
  sort(root);
  return root;
}

export const countDossiers = (f: TopicFolder): number => f.dossiers.length + f.folders.reduce((n, c) => n + countDossiers(c), 0);

export function matchesSearch(d: Dossier, search: string): boolean {
  const text = `${d.title} ${d.topic} ${d.keywords.join(" ")}`.toLowerCase();
  return search.toLowerCase().split(/\s+/).filter(Boolean).every((w) => text.includes(w));
}
