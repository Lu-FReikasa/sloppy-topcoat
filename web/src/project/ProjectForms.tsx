// The small forms of the Projekte page (ProjectPage, ProjectView): a new project, a new node, the
// project agent's scope and a request to it.
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { TrustedSurface } from "../shell/TrustedSurface";
import {
  PROJECT_GRANTS,
  type Project,
  type ProjectGrant,
  type ProjectNode,
  type ProjectReportKind,
  type ProjectScope,
} from "./types";

const REPORT_KINDS: readonly ProjectReportKind[] = [
  "note",
  "question",
  "decision",
  "document",
  "fact",
];

/** Which Ablage a new Akte goes into; "" makes a new Ablage instead. */
export function AblageField({
  ablagen,
  value,
  onChange,
}: {
  ablagen: Project[];
  value: string;
  onChange: (id: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <label>
      {t("project.inAblage")}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("project.newAblage")}</option>
        {ablagen.map((a) => (
          <option key={a.id} value={a.id}>
            {a.title}
          </option>
        ))}
      </select>
    </label>
  );
}

export function NewProject({
  ablagen,
  onCreate,
}: {
  ablagen: Project[];
  onCreate: (
    title: string,
    description: string,
    parentId: string | null,
  ) => void;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [parent, setParent] = useState("");
  // an Ablage that went away (trashed, deleted) is no longer offered
  const parentId = ablagen.some((a) => a.id === parent) ? parent : "";
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    onCreate(title.trim(), description.trim(), parentId || null);
    setTitle("");
    setDescription("");
  };
  return (
    <form className="project-form" onSubmit={submit}>
      <h3>{t("project.newProject")}</h3>
      <label>
        {t("project.titleLabel")}
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={200}
        />
      </label>
      <AblageField ablagen={ablagen} value={parentId} onChange={setParent} />
      <label>
        {t("project.description")}
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          rows={3}
        />
      </label>
      <button type="submit" disabled={!title.trim()}>
        {t("project.create")}
      </button>
    </form>
  );
}

export function NewNode({
  nodes,
  onCreate,
}: {
  nodes: ProjectNode[];
  onCreate: (body: {
    kind: "topic" | "task" | "report";
    title: string;
    parent_id: string | null;
    report_kind?: ProjectReportKind;
  }) => void;
}) {
  const { t } = useTranslation();
  const [kind, setKind] = useState<"topic" | "task" | "report">("task");
  const [reportKind, setReportKind] = useState<ProjectReportKind>("note");
  const [title, setTitle] = useState("");
  const [parent, setParent] = useState<string>("");
  const parents = nodes.filter((n) => n.kind !== "report");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    onCreate({
      kind,
      title: title.trim(),
      parent_id: parent || null,
      ...(kind === "report" ? { report_kind: reportKind } : {}),
    });
    setTitle("");
  };
  return (
    <form className="project-form project-inline" onSubmit={submit}>
      <select
        aria-label={t("project.kind")}
        value={kind}
        onChange={(e) => setKind(e.target.value as typeof kind)}
      >
        <option value="topic">{t("project.kindTopic")}</option>
        <option value="task">{t("project.kindTask")}</option>
        <option value="report">{t("project.kindReport")}</option>
      </select>
      {kind === "report" && (
        <select
          aria-label={t("project.reportKind")}
          value={reportKind}
          onChange={(e) => setReportKind(e.target.value as ProjectReportKind)}
        >
          {REPORT_KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`project.reportKinds.${k}`)}
            </option>
          ))}
        </select>
      )}
      <input
        aria-label={t("project.titleLabel")}
        placeholder={t("project.newNode")}
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        maxLength={200}
      />
      <select
        aria-label={t("project.below")}
        value={parent}
        onChange={(e) => setParent(e.target.value)}
      >
        <option value="">{t("project.topLevel")}</option>
        {parents.map((n) => (
          <option key={n.id} value={n.id}>
            {n.number} {n.title}
          </option>
        ))}
      </select>
      <button type="submit" disabled={!title.trim()}>
        {t("project.add")}
      </button>
    </form>
  );
}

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
