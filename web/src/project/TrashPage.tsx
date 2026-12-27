import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { nodeRef } from "./ablagen";
import { PurgeForm, type PurgeTarget } from "./PurgeForm";
import type { Project, ProjectTrash } from "./types";

/** The trash: what was moved there stays whole until the person deletes it for good, by typing its
 *  title. No agent has a tool for any of this. A project can leave its timeline behind (without the
 *  texts) or take everything with it; an entry always leaves the timeline. The form for that is
 *  {@link PurgeForm}. */
export function TrashPage({
  api,
  projects,
  tick,
  onChanged,
  onError,
}: {
  api: ApiClient;
  projects: Project[] | null;
  tick: number;
  onChanged: (message: string) => void;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const [trash, setTrash] = useState<ProjectTrash | null>(null);
  const [purging, setPurging] = useState<PurgeTarget | null>(null);

  const load = useCallback(async () => {
    try {
      setTrash(await api.projectTrash());
    } catch (err) {
      onError(err);
    }
  }, [api, onError]);
  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load, tick]);

  const act = async (run: () => Promise<unknown>, message: string) => {
    try {
      await run();
      setPurging(null);
      await load();
      onChanged(message);
    } catch (err) {
      onError(err);
    }
  };

  const empty =
    trash !== null && trash.projects.length === 0 && trash.nodes.length === 0;

  return (
    <section className="project-trash" aria-label={t("project.trash")}>
      <h2>{t("project.trash")}</h2>
      {empty && <p className="project-muted">{t("project.trashEmpty")}</p>}
      {trash && trash.projects.length > 0 && (
        <>
          <h3>{t("project.trashedProjects")}</h3>
          <ul className="project-list">
            {trash.projects.map((p) => (
              <li key={p.id} className="project-row">
                <span className="project-name">{p.title}</span>
                <button
                  type="button"
                  onClick={() =>
                    act(() => api.restoreProject(p.id), t("project.restored"))
                  }
                >
                  {t("project.restore")}: {p.title}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setPurging({ kind: "project", id: p.id, title: p.title })
                  }
                >
                  {t("project.deleteForGood")}: {p.title}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {trash && trash.nodes.length > 0 && (
        <>
          <h3>{t("project.trashedNodes")}</h3>
          <ul className="project-list">
            {trash.nodes.map((n) => (
              <li key={n.id} className="project-row">
                <span className="project-name">
                  {nodeRef(n, projects, t)} {n.title}
                </span>
                <button
                  type="button"
                  onClick={() =>
                    act(
                      () => api.restoreProjectNode(n.id),
                      t("project.restored"),
                    )
                  }
                >
                  {t("project.restore")}: {nodeRef(n, projects, t)}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setPurging({ kind: "node", id: n.id, title: n.title })
                  }
                >
                  {t("project.deleteForGood")}: {nodeRef(n, projects, t)}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {purging && (
        <PurgeForm
          key={`${purging.kind}:${purging.id}`}
          api={api}
          target={purging}
          onPurge={(run) => void act(run, t("project.purged"))}
          onCancel={() => setPurging(null)}
        />
      )}
    </section>
  );
}
