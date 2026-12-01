import type { ProjectChange, ProjectChangeSet } from "./types";

/** A single change the chat prepared is a change set of one `call` operation (X4, D83): the
 *  exact tool call, applied by one click like any set. These helpers read it as the card it
 *  always was. */

export function isCallSet(set: ProjectChangeSet): boolean {
  return set.operations.length === 1 && set.operations[0]?.op === "call";
}

export function changeOfSet(set: ProjectChangeSet): ProjectChange {
  const op = set.operations[0] ?? {};
  const call = (set.preview[0]?.call ?? { fields: {} }) as ProjectChange["preview"];
  return {
    id: set.id,
    task_id: set.task_id,
    capability: typeof op.capability === "string" ? op.capability : "",
    input: (op.input ?? {}) as Record<string, unknown>,
    preview: { ...call, fields: call.fields ?? {} },
    status: set.status,
    result: set.result,
    created_at: set.created_at ?? null,
    decided_at: set.decided_at ?? null,
  };
}
