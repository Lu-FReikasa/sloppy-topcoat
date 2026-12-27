import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { markDirections } from "../shell/directionMarks";
import { TrustedSurface } from "../shell/TrustedSurface";
import type { ProjectPurgeMode } from "./types";

export interface PurgeTarget {
  kind: "project" | "node";
  id: string;
  title: string;
}

/** The form that deletes a project or an entry of the trash for good, once its title is typed. Drawn
 *  in the trusted shell's surface (D113). Give it a `key` per target: every question starts anew,
 *  what was typed or chosen for another one does not count here. */
export function PurgeForm({
  api,
  target,
  onPurge,
  onCancel,
}: {
  api: ApiClient;
  target: PurgeTarget;
  /** runs the call and says how it went */
  onPurge: (run: () => Promise<unknown>) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [typed, setTyped] = useState("");
  const [mode, setMode] = useState<ProjectPurgeMode>("keep_timeline");
  // typed as it is stored, or as the form shows it
  const named = [target.title, markDirections(target.title)].includes(typed);

  return (
    <TrustedSurface>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!named) return;
          onPurge(() =>
            target.kind === "project"
              ? api.purgeProject(target.id, target.title, mode)
              : api.purgeProjectNode(target.id, target.title),
          );
        }}
      >
        <p role="alert">
          {t("project.purgeConfirm", { title: target.title })}
        </p>
        <input
          aria-label={t("project.purgeConfirm", { title: target.title })}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
        />
        {/* not a closed list: it would cut the choice on a narrow screen */}
        {target.kind === "project" && (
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
          <button type="button" onClick={onCancel}>
            {t("project.cancel")}
          </button>
        </div>
      </form>
    </TrustedSurface>
  );
}
