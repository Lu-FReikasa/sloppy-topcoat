import type { ProjectChange, ProjectChangeSet } from "../project/types";

/** A single change as the hub keeps it since X4: a change set of one `call` operation. */
export function setOfChange(c: ProjectChange): ProjectChangeSet {
  return {
    id: c.id,
    project_id: "p",
    task_id: c.task_id,
    title: "",
    summary: "",
    operations: [{ op: "call", capability: c.capability, input: c.input }],
    preview: [
      { index: 0, op: "call", target: null, lines: [], capability: c.capability, call: c.preview },
    ],
    dependants: {},
    status: c.status,
    applied: c.status === "applied" ? [0] : [],
    result: c.result,
    created_at: c.created_at,
    decided_at: c.decided_at,
  };
}
