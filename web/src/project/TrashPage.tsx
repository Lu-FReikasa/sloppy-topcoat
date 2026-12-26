import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { markDirections } from "../shell/directionMarks";
import { TrustedSurface } from "../shell/TrustedSurface";
import { nodeRef } from "./ablagen";
import type { Project, ProjectPurgeMode, ProjectTrash } from "./types";

interface Target {
  kind: "project" | "node";
  id: string;
  title: string;
}

/** The trash: what was moved there stays whole until the person deletes it for good, by typing its
 *  title. No agent has a tool for any of this. A project can leave its timeline behind (without the
 *  texts) or take everything with it; an entry always leaves the timeline. The form for that is drawn
 *  in the trusted shell's surface (D113). */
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
  const [purging, setPurging] = useState<Target | null>(null);
  const [typed, setTyped] = useState("");
  const [mode, setMode] = useState<ProjectPurgeMode>("keep_timeline");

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

  // every question starts anew: what was typed or chosen for another one does not count here
  const ask = (target: Target | null) => {
    setPurging(target);
    setTyped("");
    setMode("keep_timeline");
  };

  const act = async (run: () => Promise<unknown>, message: string) => {
    try {
      await run();
      ask(null);
      await load();
      onChanged(message);
    } catch (err) {
      onError(err);
    }
  };

  const empty =
    trash !== null && trash.projects.length === 0 && trash.nodes.length === 0;
  // typed as it is stored, or as the form shows it
  const named = purging !== null && [purging.title, markDirections(purging.title)].includes(typed);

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
                    ask({ kind: "project", id: p.id, title: p.title })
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
                    ask({ kind: "node", id: n.id, title: n.title })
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
        <TrustedSurface>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!named) return;
              void act(
                () =>
                  purging.kind === "project"
                    ? api.purgeProject(purging.id, purging.title, mode)
                    : api.purgeProjectNode(purging.id, purging.title),
                t("project.purged"),
              );
            }}
          >
            <p role="alert">
              {t("project.purgeConfirm", { title: purging.title })}
            </p>
            <input
              aria-label={t("project.purgeConfirm", { title: purging.title })}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
            {/* not a closed list: it would cut the choice on a narrow screen */}
            {purging.kind === "project" && (
              <fieldset>
                <legend>{t("project.purgeMode")}</legend>
                <label className="check">
                  <input
                    type="radio"
                    name="purge-mode"
                    checked={mode === "keep_timeline"}
                    onChange={() => setMode("keep_timeline")}
                  />
                  {t("project.purgeKeep")}
                </label>
                <label className="check">
                  <input
                    type="radio"
                    name="purge-mode"
                    checked={mode === "remove_everything"}
                    onChange={() => setMode("remove_everything")}
                  />
                  {t("project.purgeAll")}
                </label>
              </fieldset>
            )}
            <div className="dialog-actions">
              <button type="submit" disabled={!named}>
                {t("project.deleteForGood")}
              </button>
              <button
                type="button"
                onClick={() => ask(null)}
              >
                {t("project.cancel")}
              </button>
            </div>
          </form>
        </TrustedSurface>
      )}
    </section>
  );
}
