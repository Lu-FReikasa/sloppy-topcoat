import { MessageBlock } from "./MessageBlock";
import { waitsForClick } from "./MessageCards";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { Markdown } from "../chat/Markdown";
import { ThemeCardContext } from "../chat/ThemeCard";
import { HistoryPane } from "./HistoryPane";
import { IterationPanel } from "./IterationPanel";
import { CheckOpenIssues, IssuePanel } from "./IssuePanel";
import { LabelsEditor, RelationsEditor, RemindersEditor } from "./NodeExtras";
import { LargeTaskPanel } from "./SubtaskView";
import { AppBadge } from "./AppBadge";
import { RunFields } from "./RunFields";
import { WikiTakeOver } from "./WikiTakeOver";
import { nodeRef } from "./ablagen";
import { patchOf, useNodeDraft, type NodeField, type NodePatch } from "./nodeDraft";
import {
  hasSubtasks,
  isIssue,
  isSubtask,
  runsForAdminsOnly,
  type Project,
  type ProjectNode,
  type ProjectTaskStatus,
} from "./types";

const TASK_STATUSES: readonly ProjectTaskStatus[] = [
  "todo",
  "in_progress",
  "in_review",
  "blocked",
  "done",
  "dropped",
];
const UNITS = ["minute", "hour", "day", "week", "month", "year"] as const;

/** The name each field has on the page, for the line that says which were changed twice. */
const FIELD_NAMES: Record<NodeField, string> = {
  title: "project.nodeTitle",
  body: "project.body",
  start: "project.fieldStart",
  due: "project.fieldDue",
  end: "project.fieldEnd",
  priority: "project.fieldPriority",
  percent: "project.fieldPercent",
  estimate: "project.fieldEstimate",
  milestone: "project.milestone",
  run: "project.executionFold",
  repeat: "project.repeat",
  parent: "project.moveTo",
};

/** How the last save of a node ended, in words. */
export interface SaveNotice {
  node: string;
  ok: boolean;
  text: string;
}

/** The selected node: its fields, labels, relations and reminders. A save sends only what changed,
 *  with the revision the page read; a stale one is refused by the hub and the page reloads. What the
 *  person typed stays through every change of the entry, until it is saved or the entry is closed. */
export function NodeDetail({
  api,
  node,
  nodes,
  projects,
  planning,
  isAdmin,
  zone,
  onSave,
  onStatus,
  saveNotice,
  onMove,
  onAnswer,
  onComplete,
  onRun,
  onTrash,
  onChanged,
  onRestored,
  onError,
  onTyped,
}: {
  api: ApiClient;
  node: ProjectNode;
  nodes: ProjectNode[];
  projects: Project[] | null;
  /** Start, end, estimate and reminders show (the person's switch); their values stay either way. */
  planning: boolean;
  isAdmin: boolean;
  zone: string;
  /** `saved` is called once the hub took the change, before the page reads the entry again. */
  onSave: (patch: NodePatch, saved?: () => void) => void;
  onStatus: (status: ProjectTaskStatus) => void;
  saveNotice?: SaveNotice;
  onMove: (parentId: string | null) => void;
  onAnswer: (answer: string) => void;
  onComplete: (node: ProjectNode) => void;
  onRun?: (node: ProjectNode) => void;
  onTrash: () => void;
  onChanged: () => void;
  onRestored: () => void;
  /** Whether the entry holds something typed that is not saved. */
  onTyped: (unsaved: boolean) => void;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const { draft, set, clashes, markSaved, takeStored } = useNodeDraft(node, zone);
  const saveButton = useRef<HTMLButtonElement>(null);
  // a result (a report) is read, not edited: it opens as it looks, a theme in it as a card to try
  const [preview, setPreview] = useState(node.kind === "report" || (isIssue(node) && node.body.trim() !== ""));
  const [answer, setAnswer] = useState("");
  // an answer the hub took leaves the field
  const [answered, setAnswered] = useState(node.answer);
  if (answered !== node.answer) {
    setAnswered(node.answer);
    if (answer.trim() === node.answer) setAnswer("");
  }
  const unsaved =
    answer.trim() !== "" ||
    draft.parent !== (node.parent_id ?? "") ||
    Object.keys(patchOf(draft, node, zone)).length > 0;
  useEffect(() => {
    onTyped(unsaved);
    return () => onTyped(false);
  }, [onTyped, unsaved]);
  const movable = nodes.filter((n) => n.kind !== "report" && n.id !== node.id);
  const isTask = node.kind === "task";
  // the task whose iterations this node shows: itself, or the task a result belongs to
  const iterTask = isTask
    ? node
    : node.kind === "report"
      ? nodes.find((n) => n.id === node.parent_id && n.kind === "task")
      : undefined;

  const save = () => {
    const patch = patchOf(draft, node, zone);
    if (Object.keys(patch).length > 0) onSave(patch, markSaved);
  };

  const canRun =
    isTask &&
    !!onRun &&
    (isAdmin || !runsForAdminsOnly(node)) &&
    (node.status === "todo" || node.status === "blocked");
  const canComplete =
    isTask && node.status !== "done" && node.status !== "dropped";

  // what this entry asks of the person stands first; answered or decided, it goes below the rest
  const asks =
    (node.report_kind === "question" && !node.answer) ||
    (!!node.message && waitsForClick(node.message));
  const question = node.kind === "report" && node.report_kind === "question" && (
    <form
      className="project-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (answer.trim()) onAnswer(answer.trim());
      }}
    >
      <p>
        {node.answer
          ? `${t("project.answer")}: ${node.answer}`
          : t("project.unanswered")}
      </p>
      <input
        aria-label={t("project.answer")}
        placeholder={t("project.answerPlaceholder")}
        value={answer}
        onChange={(e) => setAnswer(e.target.value)}
      />
      <button type="submit" disabled={!answer.trim()}>
        {t("project.answer")}
      </button>
    </form>
  );
  const message = (
    <MessageBlock api={api} node={node} onChanged={onChanged} onError={onError} />
  );

  const titleField = (
    <label>
      {t("project.nodeTitle")}
      <input
        value={draft.title}
        onChange={(e) => set("title", e.target.value)}
        maxLength={200}
      />
    </label>
  );
  const bodyField = (
    <div className="project-bodyfield">
      <div className="project-bar">
        <span id={`body-${node.id}`}>{t("project.body")}</span>
        <button
          type="button"
          aria-pressed={preview}
          onClick={() => setPreview((v) => !v)}
        >
          {preview ? t("project.edit") : t("project.preview")}
        </button>
      </div>
      {preview ? (
        <div className="project-preview" aria-labelledby={`body-${node.id}`}>
          <ThemeCardContext.Provider value={api}>
            {/* the marker that makes it an issue is for the machine, not for reading */}
            <Markdown text={draft.body.replace(/^Art: issue\n+/m, "")} />
          </ThemeCardContext.Provider>
        </div>
      ) : (
        <textarea
          aria-labelledby={`body-${node.id}`}
          value={draft.body}
          onChange={(e) => set("body", e.target.value)}
          rows={5}
        />
      )}
    </div>
  );
  // whose turn it is, said at the top: the person's, a machine's, or nobody's
  const next = asks
    ? "answer"
    : node.status === "in_review"
      ? "look"
      : node.status === "blocked"
        ? "stuck"
        : node.status === "in_progress"
          ? "running"
          : node.status === "todo"
            ? "todo"
            : "done";

  return (
    <div className="project-detail" aria-label={t("project.detail")}>
      <div className="project-detail-main">
      <h3>
        <span className="project-number">{node.number}</span> {node.title}
        <AppBadge application={node.application} mode={node.mode} />
      </h3>
      <p className="project-muted">{nodeRef(node, projects, t)}</p>
      {isTask && node.status && (
        <p className={`project-next is-${next}`}>
          <span className="project-badge">{t(`project.taskStatuses.${node.status}`)}</span>{" "}
          {t(`project.next.${next}`)}
        </p>
      )}
      {asks && question}
      {asks && message}
      {/* first what it is about, then what can be done; planning and execution folded away */}
      {isIssue(node) ? (
        <>
          {bodyField}
          <IssuePanel
            api={api}
            task={node}
            isAdmin={isAdmin}
            onChanged={onChanged}
            onError={onError}
          />
          {titleField}
        </>
      ) : (
        <>
          {(canRun || canComplete) && (
            <div className="project-actions project-due">
              {canRun && (
                <button type="button" onClick={() => onRun?.(node)}>
                  {t("project.runNode")}
                </button>
              )}
              {canComplete && (
                <button type="button" onClick={() => onComplete(node)}>
                  {t("project.complete")}
                </button>
              )}
            </div>
          )}
          {titleField}
          {bodyField}
        </>
      )}
      {isTask && node.status && (
        <>
          <label className="project-bar">
            {t("project.taskStatus")}
            <select
              value={node.status}
              onChange={(e) => onStatus(e.target.value as ProjectTaskStatus)}
            >
              {TASK_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {t(`project.taskStatuses.${s}`)}
                </option>
              ))}
            </select>
          </label>
          <details className="project-fold">
            <summary>
              {t(planning ? "project.planningFold" : "project.dueFold")}
            </summary>
            <fieldset className="project-extra">
              <legend>{t("project.dates")}</legend>
              {(
                [
                  ["fieldStart", "start"],
                  ["fieldDue", "due"],
                  ["fieldEnd", "end"],
                ] as const
              )
                .filter(([key]) => planning || key === "fieldDue")
                .map(([key, field]) => (
                <div key={key} className="project-bar">
                  <label>
                    {t(`project.${key}`)}
                    <input
                      type="datetime-local"
                      value={draft[field]}
                      onChange={(e) => set(field, e.target.value)}
                    />
                  </label>
                  <button
                    type="button"
                    onClick={() => set(field, "")}
                    disabled={!draft[field]}
                  >
                    {t("project.clearDate")}
                  </button>
                </div>
              ))}
              <label>
                {t("project.fieldPriority")}
                <select
                  value={draft.priority}
                  onChange={(e) => set("priority", Number(e.target.value))}
                >
                  {[0, 1, 2, 3, 4, 5].map((p) => (
                    <option key={p} value={p}>
                      {p} · {t(`project.priorityLevels.${p}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t("project.fieldPercent")}
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={draft.percent}
                  onChange={(e) => set("percent", Number(e.target.value))}
                />
              </label>
              {planning && (
                <label>
                  {t("project.fieldEstimate")}
                  <input
                    type="number"
                    min={0}
                    value={draft.estimate}
                    onChange={(e) => set("estimate", e.target.value)}
                  />
                </label>
              )}
              <label className="project-bar">
                <input
                  type="checkbox"
                  checked={draft.milestone}
                  onChange={(e) => set("milestone", e.target.checked)}
                />
                {t("project.milestone")}
              </label>
              <div className="project-bar">
                <label className="project-bar">
                  <input
                    type="checkbox"
                    checked={draft.repeat.on}
                    onChange={(e) => set("repeat", { ...draft.repeat, on: e.target.checked })}
                  />
                  {t("project.repeat")}
                </label>
                {draft.repeat.on && (
                  <>
                    <span>{t("project.repeatEvery")}</span>
                    <input
                      type="number"
                      min={1}
                      max={1000}
                      aria-label={t("project.repeatEvery")}
                      value={draft.repeat.every}
                      onChange={(e) =>
                        set("repeat", {
                            ...draft.repeat,
                            every: Math.max(1, Number(e.target.value)),
                          })
                      }
                    />
                    <select
                      aria-label={t("project.repeat")}
                      value={draft.repeat.unit}
                      onChange={(e) =>
                        set("repeat", {
                          ...draft.repeat,
                          unit: e.target.value as typeof draft.repeat.unit,
                        })
                      }
                    >
                      {UNITS.map((u) => (
                        <option key={u} value={u}>
                          {t(`project.repeatUnits.${u}`)}
                        </option>
                      ))}
                    </select>
                  </>
                )}
                {!draft.repeat.on && (
                  <span className="project-muted">
                    {t("project.repeatNone")}
                  </span>
                )}
              </div>
            </fieldset>
          </details>
          <details className="project-fold">
            <summary>{t("project.executionFold")}</summary>
            <RunFields draft={draft.run} onChange={(run) => set("run", run)} />
          </details>
        </>
      )}
      {clashes.length > 0 && (
        <div className="project-clash">
          <p role="status">
            {t("project.clash", {
              fields: clashes.map((key) => t(FIELD_NAMES[key])).join(", "),
            })}
          </p>
          <div className="project-actions">
            <button
              type="button"
              onClick={() => {
                takeStored();
                saveButton.current?.focus(); // this button goes away with its box
              }}
            >
              {t("project.takeStored")}
            </button>
          </div>
        </div>
      )}
      <div className="project-actions">
        <button type="button" ref={saveButton} onClick={save}>
          {t("project.save")}
        </button>
        {saveNotice && (
          <span
            role={saveNotice.ok ? "status" : "alert"}
            className={saveNotice.ok ? "project-ok" : "project-error"}
          >
            {saveNotice.text}
          </span>
        )}
      </div>

      {isTask && !isIssue(node) && !isSubtask(node) && (
        <LargeTaskPanel
          key={node.revision}
          api={api}
          nodeId={node.id}
          isAdmin={isAdmin}
          open={hasSubtasks(node, nodes)}
          onChanged={onChanged}
        />
      )}
      {isAdmin && node.kind === "topic" && node.title === "Issues" && (
        <CheckOpenIssues
          api={api}
          projectId={node.project_id}
          onChanged={onChanged}
          onError={onError}
        />
      )}

      </div>
      <div className="project-detail-more">
      {iterTask && (
        <IterationPanel
          api={api}
          node={node}
          task={iterTask}
          canStart={isAdmin || !runsForAdminsOnly(iterTask)}
          onChanged={onChanged}
          onError={onError}
        />
      )}

      {node.kind !== "report" && (
        <LabelsEditor
          api={api}
          node={node}
          onChanged={onChanged}
          onError={onError}
        />
      )}
      <RelationsEditor
        api={api}
        node={node}
        projects={projects}
        onChanged={onChanged}
        onError={onError}
      />
      {planning && (
        <RemindersEditor api={api} node={node} zone={zone} onError={onError} />
      )}

      <HistoryPane
        key={`history-${node.revision}`}
        api={api}
        node={node}
        zone={zone}
        onRestored={onRestored}
        onError={onError}
      />

      <label className="project-bar">
        {t("project.moveTo")}
        <select value={draft.parent} onChange={(e) => set("parent", e.target.value)}>
          <option value="">{t("project.topLevel")}</option>
          {movable.map((n) => (
            <option key={n.id} value={n.id}>
              {n.number} {n.title}
            </option>
          ))}
        </select>
      </label>
      <div className="project-actions">
        <button type="button" onClick={() => onMove(draft.parent || null)}>
          {t("project.move")}
        </button>
        <button type="button" onClick={onTrash}>
          {t("project.moveToTrash")}
        </button>
      </div>

      {!asks && question}

      {node.kind === "report" && node.report_kind === "document" && (
        <WikiTakeOver key={`wiki-${node.revision}`} api={api} nodeId={node.id} onError={onError} />
      )}

      {!asks && message}
      </div>
    </div>
  );
}
