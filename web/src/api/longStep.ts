import type { ToolResult } from "../types";
import type { ApiClient } from "./client";

/** What a workshop step answers while it goes on in the node (node/internal/workshop/longsteps.go):
 *  the same capability with the job id waits for the rest. */
export interface StepRunning {
  running?: boolean;
  job_id?: string;
  elapsed_ms?: number;
  log?: string;
}

/** Between two questions about a running step (each one already waits for news). */
export const POLL_PAUSE_MS = 500;
const WAIT_SECONDS = 10;

export function stepRunning(r: ToolResult): StepRunning | null {
  const o = (r.output ?? {}) as StepRunning;
  return r.ok && o.running === true && o.job_id ? o : null;
}

/** Runs a workshop step that may take minutes (a build, a first fetch): one call is cut off after
 *  seconds, so it is started and asked for until it ends. `onRunning` gets every answer on the
 *  way; `null` = the caller was gone (`alive` said no), the step goes on in the node. A node that
 *  does not know `wait_seconds` yet gets the plain call it knows. */
export async function runLongStep(
  api: ApiClient,
  nodeId: string,
  capability: string,
  input: Record<string, unknown>,
  alive: () => boolean,
  onRunning?: (state: StepRunning) => void,
): Promise<ToolResult | null> {
  const wait = { ...input, wait_seconds: WAIT_SECONDS };
  let result = await api.runCapability(nodeId, capability, wait);
  if (!result.ok && result.error?.code === "invalid_input")
    result = await api.runCapability(nodeId, capability, input);
  for (;;) {
    if (!alive()) return null;
    const state = stepRunning(result);
    if (!state) return result;
    onRunning?.(state);
    await new Promise((r) => setTimeout(r, POLL_PAUSE_MS));
    if (!alive()) return null;
    result = await api.runCapability(nodeId, capability, {
      ...wait,
      job_id: state.job_id,
    });
  }
}
