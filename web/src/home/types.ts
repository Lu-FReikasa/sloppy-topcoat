import type { IssueFix, ProjectChangeSet, ProjectNode } from "../project/types";
import type { AgentProposal, CoreProposal, InboxItem, MemoryQuestion, NodeState } from "../types";

/** A fix that passed the workshop and can be rolled out on the code that runs. */
export interface WaitingFix extends IssueFix {
  current: boolean;
  issue?: {
    id?: string | null;
    project_id?: string | null;
    number: string;
    title: string;
  } | null;
}

/** A page to show, with what it opens on. */
export interface Target {
  module: string;
  props: Record<string, string>;
}

/** One thing that is open for the person (hub GET /api/overview). `title` says what the click does,
 *  in the person's language; the thing itself stands under the field of its `kind`. */
export interface WaitingItem {
  kind:
    | "proposal"
    | "release"
    | "change_set"
    | "fix"
    | "question"
    | "review"
    | "memory_question"
    | "memory_proposal"
    | "notice";
  ref_id: string;
  title: string;
  summary: string;
  application: string;
  created_at: string | null;
  expires_at: string | null;
  akte: { id: string; title: string } | null;
  /** The page that owns the thing; empty when there is none. */
  open: { module?: string; props?: Record<string, string> };
  proposal?: AgentProposal;
  node?: ProjectNode;
  change_set?: ProjectChangeSet;
  fix?: WaitingFix;
  question?: MemoryQuestion;
  memory_proposal?: CoreProposal;
  item?: InboxItem;
}

/** A finding of the machines' digests; `times`: in how many unread digests it stands. */
export interface ReportLine {
  node: string;
  text: string;
  params: Record<string, string | number>;
  times: number;
  /** The digest's item: "look into it" is asked for the item. */
  item: string;
  at: string | null;
}

export interface ReportTopic {
  topic: string;
  nodes: string[];
  items: string[];
  findings: ReportLine[];
}

/** For what a piece of work waits: a place on one machine, the first free of several, or any that can
 *  take it. `ahead`: how many are served before it. */
export interface RunningReason {
  code: "node" | "pool" | "machine";
  node?: string | null;
  nodes?: string[] | null;
  ahead?: number | null;
  /** The title of the work that has the machine now. */
  before?: string | null;
}

/** What the machines do for it now; `working` without a node is a tool or the hub itself. */
export interface RunningStep {
  code: "working" | "loading" | "waking" | "queued";
  node?: string | null;
}

/** One piece of work that goes on now (hub GET /api/overview/running). */
export interface RunningItem {
  /** answer: in a chat; chore: the hub's own work; node: what a node runs on its own. */
  kind: "answer" | "task" | "program" | "fix" | "digest" | "chore" | "node";
  ref_id: string;
  title: string;
  /** Empty for work that belongs to none. */
  application: string;
  since: string | null;
  /** The machines it works on now. */
  nodes: string[];
  reason: RunningReason | null;
  akte: { id: string; title: string } | null;
  open: { module?: string; props?: Record<string, string> };
  /** What ends it; null when it cannot be ended from here. */
  stop: { kind: "task" | "program" | "answer"; id: string } | null;
  step: RunningStep | null;
  /** Who it is for; `hub`: nobody waits for it. */
  origin: "chat" | "person" | "hub";
  /** How it ended; it stands there for half a minute more. */
  ended: "done" | "failed" | "stopped" | null;
  percent: number | null;
  /** The raw names behind the line: a model. */
  detail: string | null;
}

/** A compute node; the hub names them to an admin only. */
export interface MachineLine {
  name: string;
  state: NodeState;
  /** The models it holds now. */
  models: string[];
  busy: boolean;
}

export interface RunningData {
  running: RunningItem[];
  machines: MachineLine[];
}

/** The marks beside "Overview" (hub GET /api/overview/count): the lengths of two of its groups. */
export interface OverviewCount {
  waiting: number;
  /** Shown as a dot, never as a number. */
  notices: number;
}

export interface OverviewData {
  /** What holds work up: a card, a question back, a finished change. The only group with a number. */
  waiting: WaitingItem[];
  /** Failures and reminders, until they were seen. */
  notices: WaitingItem[];
  /** The offer of a new case, what the memory asks: nothing waits for an answer. */
  suggestions: WaitingItem[];
  done: InboxItem[];
  reports: ReportTopic[];
}
