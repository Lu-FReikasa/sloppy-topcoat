import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { AktenScopeCard } from "./AktenScopeCard";
import type { ApiClient } from "../api/client";
import { askConfirm } from "../components/askConfirm";
import { useTabList } from "../components/useTabList";
import { nodeRef, projectName } from "./ablagen";
import { BoardView } from "./BoardView";
import { CalendarView } from "./CalendarView";
import { ChangeSets } from "./ChangeSets";
import { Conversations } from "./Conversations";
import { saveBlob } from "./download";
import { FilterBar } from "./FilterBar";
import { GanttView } from "./GanttView";
import { ListView } from "./ListView";
import { AskAgent, ScopeEditor } from "./AgentScopeForms";
import { NewNode } from "./ProjectForms";
import { ProjectMenu } from "./ProjectMenu";
import { QuickAdd } from "./QuickAddForm";
import { ReasonForm } from "./ReasonForm";
import { TableView } from "./TableView";
import { Timeline } from "./Timeline";
import {
  runsForAdminsOnly,
  type Project,
  type ProjectNode,
  type ProjectNodeCreate,
  type ProjectSavedView,
  type ProjectTaskStatus,
} from "./types";
import type { useProjectDetail } from "./useProjectDetail";
import type { useProjectTree } from "./useProjectTree";

type ProjectTree = ReturnType<typeof useProjectTree>;
type ProjectDetailState = ReturnType<typeof useProjectDetail>;

/** The Akte whose close or reopen waits for a reason (D138). */
export interface ReasonFor {
  id: string;
  mode: "close" | "reopen";
}

/** The selected project in the middle of the Projekte page (ProjectPage): its head with the "⋯"
 *  menu, the tabs (tree, timeline, change sets, chains) and the tree in the chosen layout, with
 *  the forms that add to it. The page keeps the tree's and the detail's state and runs the writes. */
export function ProjectView({
  api,
  current,
  tree,
  detail,
  planning,
  isAdmin,
  zone,
  notices,
  write,
  complete,
  setStatus,
  fail,
  setError,
  setMessage,
  reasonFor,
  setReasonFor,
  onWaiting,
}: {
  api: ApiClient;
  current: Project;
  tree: ProjectTree;
  detail: ProjectDetailState;
  /** The planning functions show (the person's switch). */
  planning: boolean;
  isAdmin: boolean;
  zone: string;
  /** The page's error and message lines. */
  notices: ReactNode;
  write: (
    action: () => Promise<unknown>,
    done?: string,
    beside?: string,
  ) => Promise<void>;
  complete: (node: ProjectNode) => Promise<void>;
  setStatus: (node: ProjectNode, status: ProjectTaskStatus) => Promise<void>;
  fail: (err: unknown) => void;
  setError: (text: string | null) => void;
  setMessage: (text: string | null) => void;
  reasonFor: ReasonFor | null;
  setReasonFor: (next: ReasonFor | null) => void;
  /** To "Waiting for you". */
  onWaiting: () => void;
}) {
  const tabList = useTabList();
  const { t } = useTranslation();
  const {
    selected,
    nodes,
    loadList,
    loadDetail,
    tick,
    bump,
    now,
    collapsed,
    layouts,
    layout,
    setLayout,
    showReplaced,
    setShowReplaced,
    hasReplaced,
    showDone,
    setShowDone,
    doneColumn,
    hiddenDone,
    pendingSets,
    filter,
    sort,
    filterError,
    applyFilter,
    views,
    pickView,
    turns,
    shown,
    tasks,
    listRows,
  } = tree;
  const {
    nodeId,
    setNodeId,
    tab,
    setTab,
    showScope,
    setShowScope,
    naming,
    setNaming,
    templateName,
    setTemplateName,
  } = detail;

  const exportAs = async (id: string, format: "json" | "markdown") => {
    setError(null);
    try {
      const file = await api.downloadProjectExport(id, format);
      saveBlob(file.blob, file.filename);
      setMessage(t("project.exported"));
    } catch (err) {
      fail(err);
    }
  };

  const saveTemplate = async (project: Project) => {
    const name = templateName.trim();
    if (!name) return;
    await write(async () => {
      await api.saveProjectTemplate({ project_id: project.id, name });
      setNaming(false);
      setTemplateName("");
    }, t("project.templateSaved"));
  };

  /** Make a task from the quick add line; its labels are found by name or made. */
  const quickCreate = async (
    project: Project,
    body: ProjectNodeCreate,
    labels: string[],
  ) => {
    await write(async () => {
      const created = await api.createProjectNode(project.id, body);
      if (labels.length > 0) {
        const known = (await api.projectLabels()).labels;
        const ids: string[] = [];
        for (const name of labels) {
          const hit = known.find(
            (l) => l.title.toLowerCase() === name.toLowerCase(),
          );
          ids.push(
            hit ? hit.id : (await api.createProjectLabel({ title: name })).id,
          );
        }
        await api.setProjectNodeLabels(created.id, { add: ids });
      }
    }, t("project.created"));
  };

  const saveView = (title: string) =>
    write(async () => {
      await api.createProjectView({
        title,
        type: layout,
        filter,
        sort,
        config: {},
        project_id: selected,
      });
      tree.setViews((await api.projectViews(selected ?? undefined)).views);
    }, t("project.viewSaved"));

  const deleteView = (view: ProjectSavedView) =>
    write(async () => {
      await api.deleteProjectView(view.id);
      tree.setViews((await api.projectViews(selected ?? undefined)).views);
    });

  // the open tasks this person can start
  const open = nodes.filter(
    (n) => n.kind === "task" && n.status === "todo" && (isAdmin || !runsForAdminsOnly(n)),
  );
  const approveBatch = async () => {
    if (!selected) return;
    if (open.length === 0) return;
    const titles = open.map((n) => `${nodeRef(n, [current], t)} ${n.title}`).join("\n");
    if (
      !(await askConfirm(
        t("project.runBatchConfirm", { count: open.length, titles }),
      ))
    )
      return;
    try {
      const batch = await api.createProjectBatch(selected, {
        node_ids: open.map((n) => n.id),
        max_runs: open.length,
      });
      if (batch.status === "stopped") {
        setMessage(
          t("project.runBatchStopped", { reason: batch.stop_reason ?? "" }),
        );
      }
      await loadDetail(selected);
    } catch (err) {
      fail(err);
    }
  };

  return (
    <>
      <header className="project-head">
        <div>
          <h2>{projectName(current, t)}</h2>
          <span className="project-muted">
            {t(`project.statuses.${current.status}`)}
          </span>
        </div>
        <ProjectMenu
          label={t("project.menu.open")}
          items={[
            ...(open.length > 0
              ? [
                  {
                    key: "batch",
                    label: t("project.runBatch"),
                    onSelect: () => void approveBatch(),
                  },
                ]
              : []),
            {
              key: "scope",
              label: t("project.scope"),
              checked: showScope,
              onSelect: () => setShowScope((v) => !v),
            },
            {
              key: "json",
              label: t("project.exportJson"),
              onSelect: () => void exportAs(current.id, "json"),
            },
            {
              key: "zip",
              label: t("project.exportZip"),
              onSelect: () => void exportAs(current.id, "markdown"),
            },
            ...(planning
              ? [
                  {
                    key: "template",
                    label: t("project.saveTemplate"),
                    checked: naming,
                    onSelect: () => setNaming((v) => !v),
                  },
                ]
              : []),
            {
              key: "trash",
              label: t("project.moveToTrash"),
              onSelect: () =>
                void write(async () => {
                  await api.trashProject(current.id);
                  tree.unselect();
                }, t("project.trashed")),
            },
            current.status === "closed"
              ? {
                  key: "reopen",
                  label: t("project.reopen"),
                  onSelect: () =>
                    setReasonFor({ id: current.id, mode: "reopen" }),
                }
              : {
                  key: "close",
                  label: t("project.close"),
                  onSelect: () =>
                    setReasonFor({ id: current.id, mode: "close" }),
                },
            ...(current.status !== "dropped" && current.status !== "closed"
              ? [
                  {
                    key: "archive",
                    label: t("project.archive"),
                    onSelect: () =>
                      void write(
                        () =>
                          api.updateProject(current.id, {
                            revision: current.revision,
                            status: "dropped",
                          }),
                        t("project.archived"),
                      ),
                  },
                ]
              : []),
            ...(current.status === "dropped"
              ? [
                  {
                    key: "unarchive",
                    label: t("project.unarchive"),
                    onSelect: () =>
                      void write(
                        () =>
                          api.updateProject(current.id, {
                            revision: current.revision,
                            status: "active",
                          }),
                        t("project.unarchived"),
                      ),
                  },
                ]
              : []),
          ]}
        />
      </header>
      {notices}

      {current.status === "closed" && (
        <p className="project-muted">{t("project.closedHint")}</p>
      )}
      {reasonFor?.id === current.id && (
        <ReasonForm
          key={`${current.id}-${reasonFor.mode}`}
          mode={reasonFor.mode}
          onCancel={() => setReasonFor(null)}
          onSubmit={(reason) => {
            const mode = reasonFor.mode;
            setReasonFor(null);
            void write(
              () =>
                (mode === "close" ? api.closeProject : api.reopenProject).call(
                  api,
                  current.id,
                  {
                    revision: current.revision,
                    reason,
                  },
                ),
              t(
                mode === "close"
                  ? "project.closedDone"
                  : "project.reopenedDone",
              ),
            );
          }}
        />
      )}
      {planning && naming && (
        <form
          className="project-form project-bar"
          onSubmit={(e) => {
            e.preventDefault();
            void saveTemplate(current);
          }}
        >
          <input
            aria-label={t("project.templateName")}
            placeholder={t("project.templateName")}
            value={templateName}
            onChange={(e) => setTemplateName(e.target.value)}
            maxLength={80}
          />
          <button type="submit" disabled={!templateName.trim()}>
            {t("project.saveTemplate")}
          </button>
        </form>
      )}
      <div
        className="project-switch"
        role="tablist"
        {...tabList}
        aria-label={t("project.tree")}
      >
        {(["tree", "timeline", "sets", "chains"] as const).map((tb) => (
          <button
            key={tb}
            type="button"
            role="tab"
            aria-selected={tab === tb}
            className={tab === tb ? "is-selected" : undefined}
            onClick={() => setTab(tb)}
          >
            {t(
              tb === "tree"
                ? "project.treeTab"
                : tb === "timeline"
                  ? "project.timelineTab"
                  : tb === "sets"
                    ? "project.changeSetsTab"
                    : "project.chainsTab",
            )}
            {tb === "sets" && pendingSets > 0 ? ` (${pendingSets})` : ""}
          </button>
        ))}
      </div>
      {tab === "timeline" ? (
        <Timeline
          api={api}
          projectId={current.id}
          nodes={nodes}
          zone={zone}
          tick={tick}
          onError={fail}
        />
      ) : tab === "chains" ? (
        <Conversations
          api={api}
          projectId={current.id}
          tick={tick}
          onError={fail}
          onChanged={() => {
            void loadDetail(current.id);
            bump();
          }}
        />
      ) : tab === "sets" ? (
        <ChangeSets
          api={api}
          projectId={current.id}
          tick={tick}
          onError={fail}
          onDecided={(m) => {
            setError(null);
            setMessage(m);
            void loadDetail(current.id);
            void loadList();
            bump();
          }}
        />
      ) : showScope ? (
        <>
          {!current.parent_id && (
            // D146: the standing scope of an Ablage for its Akten
            <AktenScopeCard
              api={api}
              ablageId={current.id}
              ablageTitle={projectName(current, t)}
              onError={fail}
            />
          )}
          {current.parent_id && (
            // D138 step 5: an Akte reports its finished orders by default
            <label className="project-akte-switch">
              <input
                type="checkbox"
                checked={current.report_orders !== false}
                onChange={(e) =>
                  write(
                    () =>
                      api.setProjectReportOrders(current.id, {
                        revision: current.revision,
                        on: e.target.checked,
                      }),
                    t("project.reportOrdersSaved"),
                  )
                }
              />
              {t("project.reportOrders")}
            </label>
          )}
          {current.parent_id && (
            // D138: a confidential Akte reaches Clipper only as a pointer
            <label className="project-akte-switch">
              <input
                type="checkbox"
                checked={current.confidential === true}
                onChange={(e) =>
                  write(
                    () =>
                      api.setProjectConfidential(current.id, {
                        revision: current.revision,
                        on: e.target.checked,
                      }),
                    t("project.confidentialSaved"),
                  )
                }
              />
              {t("project.confidential")}
            </label>
          )}
          <ScopeEditor
            scope={current.scope}
            onSave={(scope) =>
              write(
                () =>
                  api.setProjectScope(current.id, {
                    revision: current.revision,
                    scope,
                  }),
                t("project.scopeSaved"),
              )
            }
          />
        </>
      ) : (
        <>
          <p className="project-description">
            {current.description || t("project.noDescription")}
          </p>
          <FilterBar
            key={current.id}
            api={api}
            filter={filter}
            sort={sort}
            views={views}
            error={filterError}
            onApply={applyFilter}
            onPickView={pickView}
            onSaveView={(title) => void saveView(title)}
            onDeleteView={(v) => void deleteView(v)}
            leading={
              // A2: the two ways to add (quick line, full form) behind one "+ New"
              <details className="project-addmenu">
                <summary>{t("project.addNew")}</summary>
                <div className="project-addmenu-body">
                  <QuickAdd
                    zone={zone}
                    parentId={null}
                    onCreate={(body, labels) =>
                      void quickCreate(current, body, labels)
                    }
                  />
                  <NewNode
                    nodes={nodes}
                    onCreate={(body) =>
                      write(
                        () => api.createProjectNode(current.id, body),
                        t("project.created"),
                      )
                    }
                  />
                </div>
              </details>
            }
            layouts={
              // the list is the default; the others are one visible click away
              <div
                className="project-switch project-layouts"
                role="group"
                aria-label={t("project.viewSwitch")}
              >
                {layouts.map((l) => (
                  <button
                    key={l}
                    type="button"
                    aria-pressed={layout === l}
                    className={layout === l ? "is-selected" : undefined}
                    onClick={() => setLayout(l)}
                  >
                    {t(`project.view${l[0]!.toUpperCase()}${l.slice(1)}`)}
                  </button>
                ))}
              </div>
            }
            menuBottom={
              <>
                {(layout === "list" || layout === "table" || layout === "board") && (
                  <label className="project-bar">
                    <input
                      type="checkbox"
                      checked={showDone}
                      onChange={(e) => setShowDone(e.target.checked)}
                    />
                    {t("project.showDone")}
                  </label>
                )}
              </>
            }
          />
          {hasReplaced && (
            <label className="project-bar">
              <input
                type="checkbox"
                checked={showReplaced}
                onChange={(e) => setShowReplaced(e.target.checked)}
              />
              {t("project.showReplaced")}
            </label>
          )}
          {(layout === "list" || layout === "table" || layout === "board") &&
            hiddenDone > 0 &&
            (filter || (layout === "list" ? listRows : tasks).length === 0) && (
              <p className="project-bar">
                <span className="project-muted">
                  {t("project.hiddenDone", { count: hiddenDone })}
                </span>
                <button
                  type="button"
                  onClick={(e) => {
                    // the line goes away with its button
                    e.currentTarget.closest<HTMLElement>(".project-tree")?.focus({ preventScroll: true });
                    setShowDone(true);
                  }}
                >
                  {t("project.showDone")}
                </button>
              </p>
            )}
          {layout === "list" &&
            (listRows.length === 0 ? (
              hiddenDone === 0 && <p className="project-muted">{t("project.noNodes")}</p>
            ) : (
              <ListView
                rows={listRows}
                collapsed={collapsed}
                selectedId={nodeId}
                now={now}
                zone={zone}
                onToggle={tree.toggleNode}
                onOpen={setNodeId}
                onComplete={(n) => void complete(n)}
              />
            ))}
          {layout === "table" && (
            <TableView
              nodes={tasks}
              sort={sort}
              selectedId={nodeId}
              now={now}
              zone={zone}
              onSort={(next) => applyFilter(filter, next)}
              onOpen={setNodeId}
              onComplete={(n) => void complete(n)}
            />
          )}
          {layout === "calendar" && (
            <CalendarView
              tasks={tasks}
              zone={zone}
              selectedId={nodeId}
              onOpen={setNodeId}
              onMove={(task, patch) =>
                void write(
                  () =>
                    api.updateProjectNode(task.id, {
                      revision: task.revision,
                      ...patch,
                    }),
                  t("project.saved"),
                )
              }
            />
          )}
          {layout === "gantt" && (
            <GanttView
              nodes={shown}
              zone={zone}
              selectedId={nodeId}
              onOpen={setNodeId}
              onMove={(task, patch) =>
                void write(
                  () =>
                    api.updateProjectNode(task.id, {
                      revision: task.revision,
                      ...patch,
                    }),
                  t("project.saved"),
                )
              }
            />
          )}
          {layout === "board" && (
            <BoardView
              tasks={tasks}
              turns={turns}
              showDone={doneColumn}
              selectedId={nodeId}
              now={now}
              zone={zone}
              onClose={(task) => void setStatus(task, "done")}
              onOpen={setNodeId}
              onWaiting={onWaiting}
            />
          )}
          <AskAgent
            project={projectName(current, t)}
            onSend={(prompt) =>
              write(
                () =>
                  api.startProjectRun(current.id, {
                    prompt,
                    // the scope this card shows (D83); the hub checks it on every write
                    scope: { project_id: current.id },
                  }),
                t("project.started"),
              )
            }
          />
        </>
      )}
    </>
  );
}
