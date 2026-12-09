import { useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { askConfirm } from "./askConfirm";

/** The admin's stop for a running benchmark (#831): the whitelisted action node.benchmark_cancel
 *  with the benchmark's id, after a yes. The node keeps what it measured so far. */
export function CancelBenchmark({
  api,
  nodeId,
  benchmarkId,
  onDone,
}: {
  api: ApiClient;
  nodeId: string;
  benchmarkId: string | null;
  onDone?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cancel = async () => {
    if (!(await askConfirm(t("benchmark.cancelConfirm")))) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.runAction(
        nodeId,
        "node.benchmark_cancel",
        benchmarkId ? { benchmark_id: benchmarkId } : {},
      );
      if (!res.ok) setError(describeError(res.error ?? { code: "unknown", message: "" }, t, i18n));
      else onDone?.();
    } catch (err) {
      if (err instanceof UnauthorizedError) throw err;
      setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button
        type="button"
        className="small danger"
        disabled={busy}
        onClick={() => void cancel()}
        data-testid="benchmark-cancel"
      >
        {t("benchmark.cancel")}
      </button>
      {error && (
        <span className="error" role="alert">
          {" "}
          {t("benchmark.cancelFailed", { message: error })}
        </span>
      )}
    </>
  );
}
