import type { IssueFix, ProjectChangeSet, ProjectNode } from "../project/types";
import type { AgentProposal, CoreProposal, InboxItem, MemoryQuestion } from "../types";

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

/** One thing that waits for the person (hub GET /api/overview). `title` says what the click does,
 *  in the person's language; the thing itself stands under the field of its `kind`. */
export interface WaitingItem {
  kind:
    | "proposal"
    | "release"
    | "change_set"
    | "fix"
    | "question"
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

export interface OverviewData {
  waiting: WaitingItem[];
  done: InboxItem[];
  reports: ReportTopic[];
}
