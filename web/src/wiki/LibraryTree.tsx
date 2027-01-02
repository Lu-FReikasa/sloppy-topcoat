import { useState } from "react";
import { useTranslation } from "react-i18next";
import { wikiHref } from "../route";
import type { Dossier } from "../types";
import { countDossiers, dossierPageId, LIBRARY_FOLDER, matchesSearch, topicTree, type TopicFolder } from "./library";

interface Props {
  dossiers: Dossier[];
  search: string;
  id?: string;
  closed: ReadonlySet<string>;
  onToggle: (path: string) => void;
}

/** The folder "Knowledge" of the wiki's tree: the research dossiers by topic. */
export function LibraryTree({ dossiers, search, id, closed, onToggle }: Props) {
  const { t } = useTranslation();
  const [showHidden, setShowHidden] = useState(false);
  const filtering = search.trim() !== "";
  const hidden = dossiers.filter((d) => d.hidden).length;
  const shown = dossiers.filter((d) => (showHidden || !d.hidden) && matchesSearch(d, search));
  if (shown.length === 0 && (filtering || hidden === 0)) return null;
  const root = topicTree(shown);

  const row = (d: Dossier, depth: number) => (
    <li key={d.report_id} role="treeitem" aria-label={d.title}>
      <a
        className="wiki-app-link"
        href={wikiHref(dossierPageId(d.report_id))}
        aria-current={dossierPageId(d.report_id) === id ? "page" : undefined}
        draggable={false}
        style={{ paddingLeft: `${depth * 0.9 + 0.5}rem` }}
      >
        <span aria-hidden="true">📄</span> {d.title}
        {d.hidden && <span className="wiki-open muted"> {t("wiki.library.hiddenMark")}</span>}
      </a>
    </li>
  );

  const folder = (key: string, name: string, count: number, depth: number, children: () => React.ReactNode) => {
    const open = filtering || !closed.has(key);
    return (
      <li key={key} role="treeitem" aria-expanded={open} aria-label={name}>
        <div className="wiki-folder" style={{ paddingLeft: `${depth * 0.9}rem` }}>
          <button
            type="button"
            className="wiki-folder-toggle"
            onClick={() => onToggle(key)}
            aria-label={t(open ? "wiki.collapse" : "wiki.expand", { folder: name })}
          >
            <span aria-hidden="true">{open ? "▾" : "▸"}</span> <span aria-hidden="true">📁</span> {name}
            <span className="wiki-count muted">{count}</span>
          </button>
        </div>
        {open && <ul role="group">{children()}</ul>}
      </li>
    );
  };

  const topic = (f: TopicFolder, depth: number): React.ReactNode =>
    folder(`${LIBRARY_FOLDER}/${f.path}`, f.name, countDossiers(f), depth, () => [
      ...f.folders.map((c) => topic(c, depth + 1)),
      ...f.dossiers.map((d) => row(d, depth + 1)),
    ]);

  return folder(LIBRARY_FOLDER, t("wiki.library.folder"), countDossiers(root), 0, () => (
    <>
      {root.folders.map((f) => topic(f, 1))}
      {root.dossiers.length > 0 &&
        folder(`${LIBRARY_FOLDER}/`, t("wiki.library.unsorted"), root.dossiers.length, 1, () => root.dossiers.map((d) => row(d, 2)))}
      {hidden > 0 && (
        <li role="none">
          <button type="button" className="link small" aria-pressed={showHidden} onClick={() => setShowHidden((s) => !s)}>
            {t(showHidden ? "wiki.library.hideHidden" : "wiki.library.showHidden", { count: hidden })}
          </button>
        </li>
      )}
    </>
  ));
}
