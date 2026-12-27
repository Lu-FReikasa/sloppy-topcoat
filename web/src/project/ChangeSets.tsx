import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ChangeSetCard } from "./ChangeSetCard";
import { SingleChanges } from "./SingleChanges";
import { changeOfSet, isCallSet } from "./singleChange";
import type { ProjectChangeSet } from "./types";

/** The change sets of a project that wait for the person; the decided ones only on request. A
 *  single change a chat prepared for this project (a set of one call, X4) shows here too, as its
 *  compact card. */
export function ChangeSets({
  api,
  projectId,
  tick,
  onDecided,
  onError,
}: {
  api: ApiClient;
  projectId: string;
  tick: number;
  onDecided: (message: string) => void;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const [sets, setSets] = useState<ProjectChangeSet[] | null>(null);
  const [showDecided, setShowDecided] = useState(false);
  const load = useCallback(async () => {
    try {
      setSets(
        (await api.projectChangeSets({ project: projectId })).change_sets,
      );
    } catch (err) {
      onError(err);
    }
  }, [api, projectId, onError]);
  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load, tick]);
  if (sets === null)
    return <p className="project-muted">{t("project.loading")}</p>;
  const open = sets.filter((s) => s.status === "pending" || s.status === "running");
  const decided = sets.filter((s) => !open.includes(s));
  const shown = showDecided ? [...open, ...decided] : open;
  // the hub lists a project's sets newest first; single changes read as a plan, in the order the
  // chat prepared them (as on the chat card, which lists its check's sets oldest first)
  const singles = shown
    .filter(isCallSet)
    .map(changeOfSet)
    .sort((a, b) => (a.created_at ?? "").localeCompare(b.created_at ?? ""));
  return (
    <section className="project-sets" aria-label={t("project.changeSetsTab")}>
      {open.length === 0 && (
        <p className="project-muted">{t("project.changeSetsNoneOpen")}</p>
      )}
      <SingleChanges
        api={api}
        changes={singles}
        onDecided={(done) => {
          void load();
          onDecided(
            done.status === "applied"
              ? t("project.setApplied")
              : done.status === "refused"
                ? t("project.setRefused")
                : t(`changes.status.${done.status}`),
          );
        }}
        onError={() => {
          void load();
          onError(new Error(t("changes.decideFailed")));
        }}
      />
      {shown.filter((s) => !isCallSet(s)).map((s) => (
        <ChangeSetCard
          key={`${s.id}:${s.status}`}
          api={api}
          set={s}
          onError={onError}
          onDecided={(done, message) => {
            setSets((list) =>
              (list ?? []).map((x) => (x.id === done.id ? done : x)),
            );
            onDecided(message);
          }}
        />
      ))}
      {decided.length > 0 && (
        <button
          type="button"
          className="project-linkbutton"
          aria-expanded={showDecided}
          onClick={() => setShowDecided((v) => !v)}
        >
          {showDecided
            ? t("project.setsHideDecided")
            : t("project.setsShowDecided", { count: decided.length })}
        </button>
      )}
    </section>
  );
}
