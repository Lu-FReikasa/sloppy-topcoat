import { afterEach, describe, expect, it, vi } from "vitest";
import type { ToolResult } from "../types";
import type { ApiClient } from "./client";
import { runLongStep } from "./longStep";

const JOB = "a".repeat(24);
const RUNNING = {
  ok: true,
  output: { running: true, job_id: JOB },
} as ToolResult;
const DONE = { ok: true, output: { built: true } } as ToolResult;
const failed = (code: string) =>
  ({ ok: false, error: { code, message: code } }) as ToolResult;

function step(answers: ToolResult[]) {
  const last = answers[answers.length - 1]!;
  const runCapability = vi.fn(async () => answers.shift() ?? last);
  const api = { runCapability } as unknown as ApiClient;
  return {
    runCapability,
    result: runLongStep(
      api,
      "n1",
      "repo.build_node",
      { repo: "app" },
      () => true,
    ),
  };
}

describe("runLongStep", () => {
  afterEach(() => vi.useRealTimers());

  it("asks on when the connection was away for a moment", async () => {
    vi.useFakeTimers();
    const s = step([
      RUNNING,
      failed("node_offline"),
      failed("network"),
      RUNNING,
      DONE,
    ]);
    await vi.runAllTimersAsync();
    expect(await s.result).toBe(DONE);
    expect(s.runCapability).toHaveBeenLastCalledWith("n1", "repo.build_node", {
      repo: "app",
      wait_seconds: 10,
      job_id: JOB,
    });
  });

  it("says so when the node stays away, and at once when the step was refused", async () => {
    vi.useFakeTimers();
    const away = step([RUNNING, failed("node_offline")]);
    await vi.runAllTimersAsync();
    expect((await away.result)?.error?.code).toBe("node_offline");
    expect(away.runCapability).toHaveBeenCalledTimes(12);
    const never = step([failed("node_offline")]);
    expect((await never.result)?.ok).toBe(false);
    expect(never.runCapability).toHaveBeenCalledTimes(1);
    const refused = step([RUNNING, failed("invalid_args")]);
    await vi.runAllTimersAsync();
    expect(refused.runCapability).toHaveBeenCalledTimes(2);
  });
});
