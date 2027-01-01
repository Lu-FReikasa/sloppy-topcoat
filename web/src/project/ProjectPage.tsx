import { RESELECT_EVENT } from "../layout/intent";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { WaitingPage } from "../home/OverviewPage";
import { useWaitingCount } from "../home/useOverview";
import { requestOpen } from "../layout/intent";
import { ablagen, projectName, shelve } from "./ablagen";
import { NodeDetail, type SaveNotice } from "./NodeDetail";
import { NewProject } from "./ProjectForms";
import { ProjectSettings } from "./ProjectSettings";
import { ProjectView, type ReasonFor } from "./ProjectView";
import { TemplatesPage } from "./TemplatesPage";
import { TrashPage } from "./TrashPage";
import { TodayView } from "./TodayView";
import { browserZone, formatDue } from "./time";
import type { ProjectNode, ProjectTaskStatus } from "./types";
import "./project.css";
import { askConfirm } from "../components/askConfirm";
import { EntryHead } from "./EntryHead";
import { boardColumns, placeIn } from "./turns";
import { scrollParent } from "./scrollport";
import { useProjectDetail } from "./useProjectDetail";
import {
  WAITING,
  SETTINGS,
  TEMPLATES,
  TODAY,
  TRASH,
  useProjectTree,
} from "./useProjectTree";

export { visibleNodes } from "./useProjectTree";

/** An opened entry takes the place of the list, so the second click of a double click would land on
 *  whatever stands there now, an approval among it. */
const TOO_SOON_MS = 900;
const SAME_SPOT_PX = 10;

interface Props {
  api: ApiClient;
  /** Open this project (an inbox item of a reminder does). */
  project?: string;
  /** and this entry of it. */
  node?: string;
  /** Bumped when something new may wait: the number here moves with the one in the navigation. */
  inboxTick?: number;
  /** The person's switch for the planning functions (UiPrefs.planning); off when it is left out. */
  planning?: boolean;
  /** Issue programs start only for an administrator: what starts one shows only then. */
  isAdmin?: boolean;
}

/** The Projekte page. Projects (and "Today", across all of them) on the left; the selected project
 *  in the middle as a list, a table or a board, with a filter, a sort rule and saved views; the
 *  selected node in a side panel next to it (over it, with a back button, in a narrow window); the
 *  project's actions in a "⋯" menu. Each project has its own grants for the project agent. Every write
 *  carries the revision it was read at; a conflict reloads and says so, it never overwrites.
 *  The tree's state lives in useProjectTree, the detail's (tab, open node) in useProjectDetail;
 *  the selected project's view is ProjectView. */
export function ProjectPage({
  api,
  project: openProject,
  node: openNode,
  inboxTick = 0,
  planning: storedPlanning = false,
  isAdmin = false,
}: Props) {
  const { t, i18n } = useTranslation();
  const [zone, setZone] = useState(() => browserZone());
  const [ownZone, setOwnZone] = useState<string | null>(null);
  const [hubZone, setHubZone] = useState("UTC");
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // closing or reopening the open Akte asks for a reason first (D138)
  const [reasonFor, setReasonFor] = useState<ReasonFor | null>(null);

  // the outcome of a save in the open node's panel, said beside its Save button: the page's own
  // line stands at the top of the tree, which is scrolled away or covered by the panel
  const [saveNotice, setSaveNotice] = useState<SaveNotice | null>(null);
  // what waits for the person: the Overview's list and number (#946)
  const { waiting } = useWaitingCount(api, inboxTick);

  // only a stale revision is "changed meanwhile"; every other 409 (a fix made on an older code,
  // one run of its kind going) says the hub's own reason
  const errorText = useCallback(
    (err: unknown) =>
      err instanceof ApiError && err.status === 409 && err.code === "conflict"
        ? t("project.conflict")
        : describeError(toActionError(err), t, i18n),
    [t, i18n],
  );
  const fail = useCallback(
    (err: unknown) => setError(errorText(err)),
    [errorText],
  );

  // the switch shows at once; what the hub sends later (this change or another window's) wins
  const [planning, setPlanning] = useState(storedPlanning);
  const [seenPlanning, setSeenPlanning] = useState(storedPlanning);
  if (seenPlanning !== storedPlanning) {
    setSeenPlanning(storedPlanning);
    setPlanning(storedPlanning);
  }
  const switchPlanning = async (on: boolean) => {
    setError(null);
    setPlanning(on);
    try {
      await api.putUiPrefs({ planning: on });
    } catch (err) {
      setPlanning(!on);
      fail(err);
    }
  };

  const tree = useProjectTree(api, fail, planning, inboxTick);
  const {
    projects,
    selected,
    isProject,
    nodes,
    loadList,
    loadDetail,
    tick,
    bump,
    now,
  } = tree;
  const current = tree.project;
  const detail = useProjectDetail(nodes);
  const { nodeId, setNodeId, node, tab, showScope } = detail;

  // the person's own time zone drives the dates of the page, as it drives "today" on the hub
  useEffect(() => {
    let alive = true;
    void Promise.resolve()
      .then(() => api.me())
      .then(
        (me) => {
          if (!alive) return;
          setOwnZone(me.timezone ?? null);
          setHubZone(me.hub_timezone ?? "UTC");
          if (me.effective_timezone) setZone(me.effective_timezone);
        },
        () => undefined, // the browser's zone stays
      );
    return () => {
      alive = false;
    };
  }, [api]);

  // opened from an inbox item: in the project, on the entry
  const { setSelected, setLayout } = tree;
  const { open } = detail;
  useEffect(() => {
    if (!openProject) return;
    void Promise.resolve().then(() => {
      setSelected(openProject);
      setLayout("list");
      open(openNode ?? null);
    });
  }, [openProject, openNode, setSelected, setLayout, open]);

  const select = (id: string) => {
    tree.select(id);
    detail.reset();
    setError(null);
    setMessage(null);
  };

  /** Run a write, then reload what it touched. A stale revision reloads and says so. With
   *  `beside` (a node) the outcome is said in that node's panel instead of above the tree. */
  const write = async (
    action: () => Promise<unknown>,
    done?: string,
    beside?: string,
  ) => {
    setError(null);
    setMessage(null);
    setSaveNotice(null);
    try {
      await action();
      if (done && beside) setSaveNotice({ node: beside, ok: true, text: done });
      else if (done) setMessage(done);
      await loadList();
      if (isProject && selected) await loadDetail(selected);
      bump();
    } catch (err) {
      if (beside)
        setSaveNotice({ node: beside, ok: false, text: errorText(err) });
      else fail(err);
      if (isProject && selected) await loadDetail(selected);
    }
  };

  const complete = async (node: ProjectNode, beside?: string) => {
    await write(async () => {
      const done = await api.completeProjectNode(node.id, node.revision);
      const text = done.reopened
        ? t("project.reopened", {
            when: formatDue(done.due_at, i18n.language, zone),
          })
        : t("project.completed");
      if (beside) setSaveNotice({ node: beside, ok: true, text });
      else setMessage(text);
    }, undefined, beside);
  };

  /** Another status. "Done" on a repeating task is the same as "Mark done": it comes back. */
  const setStatus = async (
    node: ProjectNode,
    status: ProjectTaskStatus,
    beside?: string,
  ) => {
    if (status === "done" && node.repeat_rule && node.status !== "dropped")
      await complete(node, beside);
    else
      await write(
        () =>
          api.updateProjectNode(node.id, { revision: node.revision, status }),
        t("project.saved"),
        beside,
      );
  };

  // the page's error and message lines, said above the project's tree
  const notices = (
    <>
      {error && (
        <p role="alert" className="project-error">
          {error}
        </p>
      )}
      {message && (
        <p role="status" className="project-ok">
          {message}
        </p>
      )}
    </>
  );

  // the open node takes the place of the list (lu, 2026-12-28): the tree and the Akten are hidden,
  // the focus moves into the entry, and going back gives back the row and the scroll position
  const sideNode = current && tab === "tree" && !showScope ? node : null;
  const sideRef = useRef<HTMLElement>(null);
  const treeRef = useRef<HTMLElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const returnTo = useRef<string | null>(null);
  const scrolled = useRef(0);
  const rememberScroll = () => {
    scrolled.current = scrollParent(rootRef.current)?.scrollTop ?? 0;
  };
  const lastClick = useRef<{ x: number; y: number; at: number } | null>(null);
  const rememberClick = (e: MouseEvent) => {
    rememberScroll();
    lastClick.current = e.detail > 0 ? { x: e.clientX, y: e.clientY, at: e.timeStamp } : null;
  };
  const dropSecondClick = (e: MouseEvent) => {
    const last = lastClick.current;
    if (!last || e.detail === 0 || e.timeStamp - last.at > TOO_SOON_MS) return;
    if (Math.hypot(e.clientX - last.x, e.clientY - last.y) > SAME_SPOT_PX) return;
    e.preventDefault();
    e.stopPropagation();
  };
  const sideId = sideNode?.id;
  // a save's outcome belongs to the visit: another node, or this one opened again, starts clean
  const [noticeVisit, setNoticeVisit] = useState(nodeId);
  if (noticeVisit !== nodeId) {
    setNoticeVisit(nodeId);
    setSaveNotice(null);
  }
  useEffect(() => {
    if (!sideId) {
      const id = returnTo.current;
      returnTo.current = null;
      if (id === null || !treeRef.current) return;
      const row = [
        ...treeRef.current.querySelectorAll<HTMLElement>("[data-node-id]"),
      ].find((el) => el.dataset.nodeId === id);
      (row ?? treeRef.current).focus({ preventScroll: true });
      const port = scrollParent(rootRef.current);
      if (port) port.scrollTop = scrolled.current;
      // after "next" it is another row than the one the list was left from
      row?.scrollIntoView?.({ block: "nearest" });
      return;
    }
    sideRef.current?.scrollIntoView?.({ block: "start" });
    sideRef.current?.focus({ preventScroll: true });
  }, [sideId]);
  // a button that goes away with its click ("Mark done") leaves the focus on the page, where Escape
  // hides the desktop overlay instead of going back
  const lastFocus = useRef<Element | null>(null);
  useEffect(() => {
    const gone = lastFocus.current !== null && !lastFocus.current.isConnected;
    if (sideId && gone && document.activeElement === document.body)
      sideRef.current?.focus({ preventScroll: true });
  });

  // leaving the entry drops what was typed and not saved: only after a yes
  const unsaved = useRef(false);
  const onTyped = useCallback((is: boolean) => {
    unsaved.current = is;
  }, []);
  const leave = async (go: () => void) => {
    const focused = document.activeElement as HTMLElement | null;
    if (!unsaved.current || (await askConfirm(t("project.side.confirmLeave")))) go();
    else focused?.focus({ preventScroll: true });
  };

  // Escape goes back. From a field it goes to the entry first, so one press too many loses nothing
  const escape = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key !== "Escape" || e.defaultPrevented || e.nativeEvent.isComposing) return;
    const from = e.target as HTMLElement;
    if (from.closest("[role=dialog]")) return;
    e.preventDefault();
    if (from.closest("input,textarea,select")) sideRef.current?.focus({ preventScroll: true });
    else void leave(closeSide);
  };
  // previous and next walk the entries in the order the person came from: the board column by column
  const listOrder = (
    tree.layout === "list"
      ? tree.listRows.map((r) => r.node)
      : tree.layout === "board"
        ? boardColumns(tree.tasks, tree.turns, tree.doneColumn).flatMap((c) =>
            c.cards.map(({ task }) => task),
          )
        : tree.tasks
  ).map((n) => n.id);
  // an entry that is marked done leaves the list, but not its place between the other two
  const [lastOrder, setLastOrder] = useState<string[]>([]);
  const place = sideId ? placeIn(listOrder, nodes, sideId) : "";
  const inList = listOrder.includes(place);
  if (inList && listOrder.join() !== lastOrder.join()) setLastOrder(listOrder);
  const order = inList
    ? listOrder
    : lastOrder.filter((id) => id === place || listOrder.includes(id));

  const closeSide = () => {
    returnTo.current = place;
    setNodeId(null);
  };

  // a click on "Akten" in the navigation while an entry is open goes back to the list
  const reselect = useRef(() => {});
  useEffect(() => {
    reselect.current = () => {
      if (nodeId) void leave(closeSide);
    };
  });
  useEffect(() => {
    const on = () => reselect.current();
    window.addEventListener(RESELECT_EVENT, on);
    return () => window.removeEventListener(RESELECT_EVENT, on);
  }, []);

  // A task's run (project_runs.py): start it, approve a batch of the open tasks; the tree keeps
  // the page current while a run is in progress.
  const runNode = async (node: ProjectNode) => {
    try {
      await api.runProjectNode(node.id);
      await loadDetail(node.project_id);
    } catch (err) {
      fail(err);
    }
  };

  return (
    // the project and task in view, for Clipper's conversation (persona/ClipperDock.tsx, placeOf):
    // the window's props name only what it was opened with (live 2026-11-20: the agent guessed "p1")
    <div
      ref={rootRef}
      className={`project${sideNode ? " has-side" : ""}`}
      data-place-project={selected ?? undefined}
      data-place-node={nodeId ?? undefined}
    >
      <aside className="project-projects" aria-label={t("project.projects")}>
        {/* A3 (2026-12-18d): a new Ablage or Akte only behind the "+" beside the heading */}
        <div className="project-projects-head">
          <h2>{t("project.projects")}</h2>
          <button
            type="button"
            className="project-add"
            aria-expanded={adding}
            aria-label={t("project.newProject")}
            title={t("project.newProject")}
            onClick={() => setAdding((v) => !v)}
          >
            +
          </button>
        </div>
        {adding && (
          <NewProject
            ablagen={ablagen(projects ?? [])}
            onCreate={(title, description, parentId) =>
              write(async () => {
                const created = await api.createProject({
                  title,
                  description,
                  parent_id: parentId,
                });
                setAdding(false);
                select(created.id);
              }, t("project.created"))
            }
          />
        )}
        <ul className="project-list">
          <li>
            <button
              type="button"
              className={`project-row project-row-waiting${selected === WAITING ? " is-selected" : ""}`}
              onClick={() => select(WAITING)}
            >
              <span className="project-name">{t("home.waiting")}</span>
              {waiting > 0 && <span className="project-count">{waiting}</span>}
            </button>
          </li>
          <li>
            <button
              type="button"
              className={`project-row${selected === TODAY ? " is-selected" : ""}`}
              onClick={() => select(TODAY)}
            >
              <span className="project-name">{t("project.today")}</span>
            </button>
          </li>
          {planning && (
            <li>
              <button
                type="button"
                className={`project-row${selected === TEMPLATES ? " is-selected" : ""}`}
                onClick={() => select(TEMPLATES)}
              >
                <span className="project-name">{t("project.templates")}</span>
              </button>
            </li>
          )}
          <li>
            <button
              type="button"
              className={`project-row${selected === TRASH ? " is-selected" : ""}`}
              onClick={() => select(TRASH)}
            >
              <span className="project-name">{t("project.trash")}</span>
            </button>
          </li>
          <li>
            <button
              type="button"
              className={`project-row${selected === SETTINGS ? " is-selected" : ""}`}
              onClick={() => select(SETTINGS)}
            >
              <span className="project-name">{t("project.pageSettings")}</span>
            </button>
          </li>
        </ul>
        {projects === null ? (
          <p className="project-muted">{t("project.loading")}</p>
        ) : projects.length === 0 ? (
          <p className="project-muted">{t("project.empty")}</p>
        ) : (
          <ul className="project-list">
            {shelve(projects).map(({ project: p, depth, tooDeep }) => (
              <li key={p.id} className={`project-depth-${depth}`}>
                <button
                  type="button"
                  className={`project-row${p.id === selected ? " is-selected" : ""}`}
                  onClick={() => select(p.id)}
                >
                  <span className="sr-only">
                    {p.inbox
                      ? null
                      : `${t(depth === 0 ? "project.ablage" : "project.akte")}: `}
                  </span>
                  <span className="project-name" title={projectName(p, t)}>
                    {projectName(p, t)}
                  </span>
                  {p.identifier && <span className="project-muted small">{p.identifier}</span>}
                  {tooDeep && (
                    <span
                      className="project-too-deep"
                      title={t("project.tooDeepHelp")}
                    >
                      {t("project.tooDeep")}
                    </span>
                  )}
                  {/* A4: "active" is the normal case and says nothing; the others are badges */}
                  {p.status !== "active" && (
                    <span className="project-badge">
                      {t(`project.statuses.${p.status}`)}
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </aside>

      <section
        className="project-tree"
        aria-label={t("project.tree")}
        tabIndex={-1}
        ref={treeRef}
        onClickCapture={rememberClick}
        onKeyDownCapture={rememberScroll}
      >
        {selected === TEMPLATES && planning ? (
          <>
            {error && (
              <p role="alert" className="project-error">
                {error}
              </p>
            )}
            {message && (
              <p role="status" className="project-ok">
                {message}
              </p>
            )}
            <TemplatesPage
              api={api}
              ablagen={ablagen(projects ?? [])}
              zone={zone}
              tick={tick}
              onError={fail}
              onChanged={(m) => {
                setError(null);
                setMessage(m);
              }}
              onCreated={(created) => {
                void loadList();
                select(created.id);
                setMessage(t("project.created"));
              }}
            />
          </>
        ) : selected === SETTINGS ? (
          <>
            {error && (
              <p role="alert" className="project-error">
                {error}
              </p>
            )}
            <ProjectSettings
              api={api}
              zone={zone}
              planning={planning}
              onPlanning={(on) => void switchPlanning(on)}
              ownZone={ownZone}
              hubZone={hubZone}
              onError={fail}
              onZone={(own, effective) => {
                setOwnZone(own);
                setZone(effective);
              }}
            />
          </>
        ) : selected === TRASH ? (
          <>
            {error && (
              <p role="alert" className="project-error">
                {error}
              </p>
            )}
            {message && (
              <p role="status" className="project-ok">
                {message}
              </p>
            )}
            <TrashPage
              api={api}
              projects={projects}
              tick={tick}
              onError={fail}
              onChanged={(m) => {
                setError(null);
                setMessage(m);
                void loadList();
              }}
            />
          </>
        ) : selected === WAITING ? (
          <WaitingPage
            api={api}
            tick={inboxTick}
            // an Akte opens right here: asked for over the workspace, the one this page was opened
            // with would not open a second time (its props would not change)
            onOpen={({ module, props }) => {
              if (module !== "page.project") {
                requestOpen({ module, props });
                return;
              }
              // no Akte named: the list of overdue tasks, which is Today
              select(props.project ?? TODAY);
              if (props.project) open(props.node ?? null);
            }}
          />
        ) : selected === TODAY ? (
          <>
            {error && (
              <p role="alert" className="project-error">
                {error}
              </p>
            )}
            {message && (
              <p role="status" className="project-ok">
                {message}
              </p>
            )}
            <TodayView
              api={api}
              projects={projects}
              now={now}
              zone={zone}
              tick={tick}
              onError={fail}
              onComplete={complete}
              onOpen={(n) => {
                select(n.project_id);
                setNodeId(n.id);
              }}
            />
          </>
        ) : !current ? (
          <p className="project-muted">{t("project.pick")}</p>
        ) : (
          <ProjectView
            api={api}
            current={current}
            tree={tree}
            detail={detail}
            planning={planning}
            isAdmin={isAdmin}
            zone={zone}
            notices={sideNode ? null : notices}
            write={write}
            complete={complete}
            setStatus={setStatus}
            fail={fail}
            setError={setError}
            setMessage={setMessage}
            reasonFor={reasonFor}
            setReasonFor={setReasonFor}
            onWaiting={() => select(WAITING)}
          />
        )}
      </section>
      {sideNode && (
        <aside
          className="project-side"
          aria-label={t("project.detail")}
          tabIndex={-1}
          ref={sideRef}
          // in the desktop overlay Esc hides the overlay unless what has the focus asks for it
          // first (desktop/client.ts)
          data-esc-first="focus"
          onFocusCapture={(e) => {
            lastFocus.current = e.target;
          }}
          onKeyDown={escape}
          onClickCapture={dropSecondClick}
        >
          <EntryHead
            node={sideNode}
            nodes={nodes}
            akte={projectName(current!, t)}
            trail={[projects?.find((x) => x.id === current!.parent_id), current!]
              .filter((x) => x !== undefined)
              .map((x) => projectName(x, t))}
            place={place}
            order={order}
            onBack={() => void leave(closeSide)}
            onOpen={(id) => void leave(() => setNodeId(id))}
          />
          {notices}
          <NodeDetail
            key={sideNode.id}
            api={api}
            node={sideNode}
            nodes={nodes}
            projects={projects}
            planning={planning}
            isAdmin={isAdmin}
            zone={zone}
            onRun={(n) => void runNode(n)}
            onSave={(patch, saved) =>
              write(
                async () => {
                  await api.updateProjectNode(sideNode.id, {
                    revision: sideNode.revision,
                    ...patch,
                  });
                  saved?.();
                },
                t("project.saved"),
                sideNode.id,
              )
            }
            onStatus={(status) => void setStatus(sideNode, status, sideNode.id)}
            saveNotice={
              saveNotice?.node === sideNode.id ? saveNotice : undefined
            }
            onMove={(parentId) =>
              write(
                () =>
                  api.moveProjectNode(sideNode.id, {
                    revision: sideNode.revision,
                    parent_id: parentId,
                  }),
                t("project.moved"),
              )
            }
            onAnswer={(answer) =>
              write(
                () => api.answerProjectQuestion(sideNode.id, answer),
                t("project.saved"),
              )
            }
            onComplete={(n) => void complete(n, n.id)}
            onTrash={() =>
              write(async () => {
                await api.trashProjectNode(sideNode.id);
                // its row is gone with it: the focus goes back to the tree, not to the page
                returnTo.current = sideNode.id;
                setNodeId(null);
              }, t("project.trashed"))
            }
            onChanged={() => void (selected && loadDetail(selected))}
            onRestored={() => {
              setMessage(t("project.versionRestored"));
              void (selected && loadDetail(selected));
              bump();
            }}
            onError={fail}
            onTyped={onTyped}
          />
        </aside>
      )}
    </div>
  );
}
