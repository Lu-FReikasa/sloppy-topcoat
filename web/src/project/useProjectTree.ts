import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, type ApiClient } from "../api/client";
import { filterNamesDone, storedShowDone, storeShowDone, withoutDone } from "./done";
import { onProjectChanged } from "./liveProject";
import { askedTasks, isForYou, type CaseTurns } from "./turns";
import type {
  Project,
  ProjectDetail,
  ProjectNode,
  ProjectSavedView,
} from "./types";
import { usePoll } from "../data/usePoll";

// changes that come in a burst (three new tasks) are one reload
const LIVE_RELOAD_MS = 300;
// how often the page reloads while a task runs
const RUNNING_POLL_MS = 4000;
// a node with this many children starts folded
const FOLD_FROM_CHILDREN = 3;
// the most nodes a filter answer shows
const SEARCH_LIMIT = 200;
const UNPROCESSABLE = 422;

export const TODAY = "today";
export const WAITING = "waiting";
export const TRASH = "trash";
export const TEMPLATES = "templates";
export const SETTINGS = "settings";

type Layout = "list" | "table" | "board" | "calendar" | "gantt";
const LAYOUTS: readonly Layout[] = ["list", "table", "board"];
/** The layouts of the planning functions, behind the person's switch. */
const PLANNING_LAYOUTS: readonly Layout[] = ["calendar", "gantt"];

interface TreeRow {
  node: ProjectNode;
  depth: number;
  hasChildren: boolean;
  childCount: number;
}

/** The left column and the selected project's tree: the project list, which entry is selected
 *  (a project, or Today/Templates/Trash/Settings), the loaded project with its nodes, which nodes
 *  are folded, the layout, the filter and sort rule with the hub's answer, saved views and, for the
 *  board, whose turn it is. Without `planning` the calendar and Gantt are not offered (a saved view
 *  of one opens as a list). Keeps the loaded project current (live changes, a
 *  running task, pending change sets). `inboxTick` moves when something new waits for the person or
 *  was decided. `fail` shows an error on the page. */
export function useProjectTree(
  api: ApiClient,
  fail: (err: unknown) => void,
  planning: boolean,
  inboxTick = 0,
) {
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [chosenLayout, setLayout] = useState<Layout>("list");
  const layouts = planning ? [...LAYOUTS, ...PLANNING_LAYOUTS] : LAYOUTS;
  const layout = layouts.includes(chosenLayout) ? chosenLayout : "list";
  const [showReplaced, setShowReplaced] = useState(false);
  const [showDone, setShowDoneState] = useState(storedShowDone);
  const setShowDone = (on: boolean) => {
    storeShowDone(on);
    setShowDoneState(on);
  };
  const [pendingSets, setPendingSets] = useState(0);
  const [filter, setFilter] = useState("");
  const [sort, setSort] = useState("");
  const [filterError, setFilterError] = useState<string | null>(null);
  const [found, setFound] = useState<ProjectNode[] | null>(null);
  const [views, setViews] = useState<ProjectSavedView[]>([]);
  const [turns, setTurns] = useState<(CaseTurns & { project: string }) | null>(null);
  const [tick, setTick] = useState(0);
  const [now, setNow] = useState(() => new Date());

  /** Tell the parts of the page that load their own data (timeline, change sets, …) to reload. */
  const bump = useCallback(() => setTick((n) => n + 1), []);

  const loadList = useCallback(async () => {
    try {
      setProjects((await api.projectProjects()).projects);
    } catch (err) {
      fail(err);
    }
  }, [api, fail]);

  const isProject =
    selected !== null &&
    !([TODAY, TRASH, TEMPLATES, SETTINGS, WAITING] as string[]).includes(selected);

  const loadDetail = useCallback(
    async (id: string) => {
      try {
        setDetail(await api.projectProject(id));
        setNow(new Date());
      } catch (err) {
        fail(err);
      }
    },
    [api, fail],
  );

  useEffect(() => {
    let alive = true;
    api.projectProjects().then(
      (r) => {
        if (alive) setProjects(r.projects);
      },
      (err) => {
        if (alive) fail(err);
      },
    );
    return () => {
      alive = false;
    };
  }, [api, fail]);

  useEffect(() => {
    if (!selected || !isProject) return;
    let alive = true;
    api.projectProject(selected).then(
      (d) => {
        if (alive) {
          setDetail(d);
          setNow(new Date());
        }
      },
      (err) => {
        if (alive) fail(err);
      },
    );
    api.projectViews(selected).then(
      (r) => alive && setViews(r.views),
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, [api, fail, selected, isProject]);

  // a change made elsewhere (the agent, a batch, a click in the chat) shows at once: the open
  // project reloads, the list too (titles, counts); a burst of changes is one reload
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const off = onProjectChanged((projectId) => {
      if (timer !== undefined) clearTimeout(timer);
      timer = setTimeout(() => {
        void loadList();
        if (isProject && selected === projectId) {
          void loadDetail(projectId);
          bump();
        }
      }, LIVE_RELOAD_MS);
    });
    return () => {
      off();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [isProject, selected, loadDetail, loadList, bump]);

  // how many change sets wait for the person, shown on their tab
  useEffect(() => {
    if (!isProject || !selected) return;
    let alive = true;
    api.projectChangeSets({ project: selected }).then(
      (r) =>
        alive &&
        setPendingSets(
          r.change_sets.filter((c) => c.status === "pending").length,
        ),
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, [api, isProject, selected, tick]);

  // a filter or a sort rule is answered by the hub (its query language), the plain tree is not
  useEffect(() => {
    if (!isProject || (!filter && !sort)) return;
    let alive = true;
    api
      .searchProjectNodes({
        filter,
        sort,
        project: selected ?? undefined,
        limit: SEARCH_LIMIT,
      })
      .then(
        (r) => {
          if (!alive) return;
          setFound(r.nodes);
          setFilterError(null);
        },
        (err) => {
          if (!alive) return;
          if (err instanceof ApiError && err.status === UNPROCESSABLE)
            setFilterError(err.message);
          else fail(err);
        },
      );
    return () => {
      alive = false;
    };
  }, [api, fail, isProject, selected, filter, sort, tick]);

  const expandNode = (id: string) => {
    setClosed((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
    setOpened((prev) => new Set(prev).add(id));
  };

  const collapseNode = (id: string) => {
    setOpened((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
    setClosed((prev) => new Set(prev).add(id));
  };

  /** Select an entry of the left column; the tree starts afresh: a list, its folds, no filter. */
  const select = (id: string) => {
    setSelected(id);
    setLayout("list");
    setOpened(new Set());
    setClosed(new Set());
    setFilter("");
    setSort("");
    setFound(null);
    setFilterError(null);
  };

  /** Nothing selected any more (the project went to the trash). */
  const unselect = () => {
    setSelected(null);
    setDetail(null);
  };

  const applyFilter = (nextFilter: string, nextSort: string) => {
    setFilter(nextFilter);
    setSort(nextSort);
    setFilterError(null);
    if (!nextFilter && !nextSort) setFound(null);
  };

  const pickView = (view: ProjectSavedView) => {
    if (isForYou(view)) {
      setLayout("board");
      applyFilter("", "");
      return;
    }
    const known: readonly string[] = [...LAYOUTS, ...PLANNING_LAYOUTS];
    if (known.includes(view.type)) setLayout(view.type as Layout);
    applyFilter(view.filter, view.sort);
  };

  const nodes = useMemo(() => detail?.nodes ?? [], [detail]);

  // a node with three or more children starts folded, until the person opens it
  const collapsed = useMemo(() => {
    const out = new Set<string>();
    for (const n of nodes) {
      if (
        nodes.filter((c) => c.parent_id === n.id).length >=
          FOLD_FROM_CHILDREN &&
        !opened.has(n.id)
      )
        out.add(n.id);
    }
    for (const id of closed) out.add(id);
    return out;
  }, [nodes, opened, closed]);

  const toggleNode = (id: string) =>
    collapsed.has(id) ? expandNode(id) : collapseNode(id);

  // keep the page current while a run is in progress (the node's status and the batch change on
  // the hub)
  const running = nodes.some((n) => n.status === "in_progress");
  // only while a project is open: Today, Trash, Templates and Settings are no project address
  usePoll(
    () => selected && void loadDetail(selected),
    RUNNING_POLL_MS,
    running && !!selected && isProject,
  );

  // the board is ordered by whose turn it is; asked again whenever the entries were read again
  // or something waits that did not. Until the first answer the board goes by the status alone; a
  // later one that fails changes nothing, or every card would move
  useEffect(() => {
    if (!isProject || !selected || layout !== "board") return;
    let alive = true;
    api.projectTurns(selected).then(
      (r) => alive && setTurns({ ...r, project: selected }),
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, [api, isProject, selected, layout, nodes, tick, inboxTick]);

  // a report that was replaced by a newer one is greyed and left out unless asked for
  const currentNodes = useMemo(
    () => (showReplaced ? nodes : nodes.filter((n) => n.current !== false)),
    [nodes, showReplaced],
  );
  const hasReplaced = nodes.some((n) => n.current === false);
  const known = turns && turns.project === selected ? turns : null;
  // finished work is out of the way unless asked for (lu, 2026-12-28); on the board what waits for a
  // click stays, finished or not
  const asked = useMemo(
    () => (layout === "board" ? askedTasks(known) : undefined),
    [layout, known],
  );
  const listed = useMemo(
    () => (showDone ? currentNodes : withoutDone(currentNodes, asked)),
    [currentNodes, showDone, asked],
  );
  const visible = useMemo(
    () => visibleNodes(listed, collapsed),
    [listed, collapsed],
  );
  const project = isProject
    ? (projects?.find((p) => p.id === selected) ?? detail?.project ?? null)
    : null;
  const filtering = !!(filter || sort);
  // what the table and the board show: the hub's answer to a filter, else the tasks of the tree
  const shown = filtering ? (found ?? []) : currentNodes;
  // a filter that asks for finished work gets it, on the board in its own column
  const doneColumn = showDone || (filtering && filterNamesDone(filter));
  const hits = doneColumn ? (found ?? []) : withoutDone(found ?? [], asked);
  const tasks = (filtering ? hits : listed).filter((n) => n.kind === "task");
  // how many entries the switch keeps back, so an empty answer is not taken for "there is none"
  const hiddenDone = filtering
    ? (found?.length ?? 0) - hits.length
    : currentNodes.length - listed.length;
  const listRows: TreeRow[] = filtering
    ? hits.map((n) => ({
        node: n,
        depth: 0,
        hasChildren: false,
        childCount: 0,
      }))
    : visible;

  return {
    projects,
    selected,
    setSelected,
    isProject,
    project,
    nodes,
    loadList,
    loadDetail,
    select,
    unselect,
    tick,
    bump,
    now,
    collapsed,
    toggleNode,
    layouts,
    layout,
    setLayout,
    showReplaced,
    setShowReplaced,
    hasReplaced,
    showDone,
    setShowDone,
    doneColumn,
    pendingSets,
    filter,
    sort,
    filterError,
    applyFilter,
    views,
    setViews,
    pickView,
    hiddenDone,
    turns: known,
    shown,
    tasks,
    listRows,
  };
}

/** The nodes in their order, with the ones under a collapsed node left out. A message that
 * answers another one (`message.in_reply_to`) stands right under it, one level deeper: the store
 * keeps both side by side (a report has no children), so only the view moves it (issue 2.28). */
export function visibleNodes(
  nodes: ProjectNode[],
  collapsed: Set<string>,
): TreeRow[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const replyTo = (n: ProjectNode): string | undefined => {
    const to = n.message?.in_reply_to;
    return to && to !== n.id && byId.has(to) ? to : undefined;
  };
  const parentOf = (n: ProjectNode): string | undefined =>
    replyTo(n) ?? n.parent_id ?? undefined;
  // the ancestors of a node, nearest first; a loop of answers ends where it began
  const ancestors = (n: ProjectNode): string[] => {
    const out: string[] = [];
    const seen = new Set([n.id]);
    let id = parentOf(n);
    while (id && byId.has(id) && !seen.has(id)) {
      out.push(id);
      seen.add(id);
      const parent = byId.get(id);
      id = parent ? parentOf(parent) : undefined;
    }
    return out;
  };
  const replies = new Map<string, ProjectNode[]>();
  const children = new Map<string, number>();
  for (const n of nodes) {
    const to = replyTo(n);
    if (to) replies.set(to, [...(replies.get(to) ?? []), n]);
    const parent = parentOf(n);
    if (parent) children.set(parent, (children.get(parent) ?? 0) + 1);
  }
  const ordered: ProjectNode[] = [];
  const placed = new Set<string>();
  const place = (n: ProjectNode): void => {
    if (placed.has(n.id)) return;
    placed.add(n.id);
    ordered.push(n);
    for (const r of replies.get(n.id) ?? []) place(r);
  };
  for (const n of nodes) if (!replyTo(n)) place(n);
  for (const n of nodes) place(n); // answers that only answer each other still show
  return ordered
    .map((n) => ({ n, up: ancestors(n) }))
    .filter(({ up }) => !up.some((id) => collapsed.has(id)))
    .map(({ n, up }) => ({
      node: n,
      depth: up.length,
      hasChildren: (children.get(n.id) ?? 0) > 0,
      childCount: children.get(n.id) ?? 0,
    }));
}
