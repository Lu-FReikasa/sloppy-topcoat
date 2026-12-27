import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ChangeSetCard } from "../project/ChangeSetCard";
import { SingleChanges } from "../project/SingleChanges";
import { changeOfSet, isCallSet } from "../project/singleChange";
import type { ProjectChange, ProjectChangeSet } from "../project/types";

/** What the Projekte chat prepared in one check (ARCHITECTURE D15). The chat reads its own
 *  application freely but changes nothing: every change waits here for a click. The state is read
 *  from the hub, so a reload shows what was decided. Since X4 everything the check prepared is a
 *  change set: a single change is a set of one call, shown as its own compact card
 *  (``SingleChanges``), a set of operations with what each one writes (``ChangeSetCard``). */
export function PreparedChanges({
  api,
  taskId,
}: {
  api: ApiClient;
  taskId: string;
}) {
  const { t } = useTranslation();
  const [changes, setChanges] = useState<ProjectChange[] | null>(null);
  // the change sets of the same check: in the chat too, with what each operation writes (live
  // 2026-11-14: they showed only on the project's page, so the chat said "waits for your click"
  // and showed nothing to click)
  const [sets, setSets] = useState<ProjectChangeSet[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api
      .projectChangeSets({ taskId })
      .then((r) => {
        setChanges(r.change_sets.filter(isCallSet).map(changeOfSet));
        setSets(r.change_sets.filter((x) => !isCallSet(x) && x.status !== "refused"));
      })
      .catch(() => setError(t("changes.loadFailed")));
  }, [api, taskId, t]);

  useEffect(load, [load]);

  if ((!changes || changes.length === 0) && sets.length === 0) return null;

  return (
    <section
      className="prepared-changes"
      data-testid="prepared-changes"
      aria-label={t("changes.title")}
    >
      <h4>{t("changes.title")}</h4>
      {sets.map((set) => (
        <ChangeSetCard
          key={`${set.id}:${set.status}`}
          api={api}
          set={set}
          onError={() => setError(t("changes.decideFailed"))}
          onDecided={(done) =>
            setSets((list) => list.map((x) => (x.id === done.id ? done : x)))
          }
        />
      ))}
      <SingleChanges
        api={api}
        changes={changes ?? []}
        onDecided={(done) => {
          setError("");
          setChanges((list) => (list ?? []).map((c) => (c.id === done.id ? done : c)));
        }}
        onError={() => {
          setError(t("changes.decideFailed"));
          load();
        }}
      />
      {error && <p className="notice-line">{error}</p>}
    </section>
  );
}
