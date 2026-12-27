// The forms that give the project agent a scope (ProjectView): its standing grants, and a request to
// it with the scope of that one run.
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { TrustedSurface } from "../shell/TrustedSurface";
import type { ProjectGrant, ProjectScope } from "./types";

/** The grants a person can set, per target application and action. */
const PROJECT_GRANTS: Record<string, readonly string[]> = {
  research: ["request_report"],
  dev: ["request_report", "create_branch", "create_prototype"],
  admin: ["read_released"],
  // the project itself: create and change the sub-tasks of a large task (D109); never delete
  project: ["decompose"],
};

/** What the project agent may do in an Akte, and what it may do without asking. Drawn in the trusted
 *  shell's surface like the other forms that give a scope (D113). */
export function ScopeEditor({
  scope,
  onSave,
}: {
  scope: ProjectScope;
  onSave: (scope: ProjectScope) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<ProjectScope>(scope);
  const set = (target: string, action: string, level: string) => {
    setDraft((prev) => {
      const next: ProjectScope = JSON.parse(JSON.stringify(prev));
      next[target] = { ...(next[target] ?? {}) };
      if (level === "none") delete next[target][action];
      else next[target][action] = level as ProjectGrant;
      if (Object.keys(next[target]).length === 0) delete next[target];
      return next;
    });
  };
  return (
    <TrustedSurface>
      <div data-testid="project-scope">
        <p className="muted small">{t("project.scopeHelp")}</p>
        <table className="grants">
          <thead>
            <tr>
              <th>{t("project.scopeTarget")}</th>
              <th>{t("project.scopeAction")}</th>
              <th>{t("project.scopeLevel")}</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(PROJECT_GRANTS).flatMap(([target, actions]) =>
              actions.map((action) => (
                <tr key={`${target}.${action}`}>
                  <td>{t(`project.targets.${target}`)}</td>
                  <td>{t(`project.actions.${action}`)}</td>
                  <td>
                    <select
                      aria-label={t("project.grantFor", {
                        target: t(`project.targets.${target}`),
                        action: t(`project.actions.${action}`),
                      })}
                      value={draft[target]?.[action] ?? "none"}
                      onChange={(e) => set(target, action, e.target.value)}
                    >
                      <option value="none">{t("project.grantNone")}</option>
                      <option value="free">{t("project.grantFree")}</option>
                      <option value="confirm">{t("project.grantConfirm")}</option>
                    </select>
                  </td>
                </tr>
              )),
            )}
          </tbody>
        </table>
        <p className="muted small">{t("project.scopeNever")}</p>
        <div className="dialog-actions">
          <button type="button" onClick={() => onSave(draft)}>
            {t("project.saveScope")}
          </button>
        </div>
      </div>
    </TrustedSurface>
  );
}

export function AskAgent({
  project,
  onSend,
}: {
  project: string;
  onSend: (prompt: string) => void;
}) {
  const { t } = useTranslation();
  const [prompt, setPrompt] = useState("");
  return (
    <details className="project-fold">
      <summary>{t("project.ask")}</summary>
      {/* the send is the click that gives the run its scope: the trusted shell's surface (D113) */}
      <TrustedSurface>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!prompt.trim()) return;
            onSend(prompt.trim());
            setPrompt("");
          }}
        >
          <textarea
            aria-label={t("project.ask")}
            placeholder={t("project.askPlaceholder")}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            rows={3}
          />
          <p className="muted small">{t("project.runScope", { project })}</p>
          <div className="dialog-actions">
            <button type="submit" disabled={!prompt.trim()}>
              {t("project.send")}
            </button>
          </div>
        </form>
      </TrustedSurface>
    </details>
  );
}
