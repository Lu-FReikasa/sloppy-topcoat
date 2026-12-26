import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { askConfirm } from "../components/askConfirm";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import type { PolicyChange } from "../types";
import { announcePolicyReplaced, onPolicyReplaced } from "./policyReplaced";

/** The class of one diff line: an added or removed setting, or context. */
export function lineClass(line: string): string | undefined {
  if (line.startsWith("+")) return "diff-add";
  if (line.startsWith("-")) return "diff-del";
  return undefined;
}

/**
 * The node policy's history, like a git log: every change with when, who, what kind and why,
 * its diff on demand, and a button that puts that state back (which is a new change itself).
 * Pauses of background work are changes too, hidden unless asked for.
 */
export function PolicyHistoryPanel({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const [changes, setChanges] = useState<PolicyChange[] | null>(null);
  const [pauses, setPauses] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // bumped to read the history again (opening the panel, after a restore)
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let live = true;
    api.getPolicyHistory(pauses).then(
      (v) => {
        if (live) {
          setChanges(v.changes);
          setError(null);
        }
      },
      (err: unknown) =>
        live && setError(describeError(toActionError(err), t, i18n)),
    );
    return () => {
      live = false;
    };
  }, [api, pauses, tick, t, i18n]);

  useEffect(() => onPolicyReplaced(() => setTick((n) => n + 1)), []);

  async function restore(change: PolicyChange) {
    if (
      !(await askConfirm(
        t("scheduling.policyHistory.confirmRestore", { id: change.id }),
      ))
    )
      return;
    setBusy(true);
    try {
      await api.restorePolicy(change.id, reason.trim());
      setReason("");
      announcePolicyReplaced();
    } catch (err) {
      setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details
      className="card"
      data-testid="policy-history"
      onToggle={() => setTick((n) => n + 1)}
    >
      <summary>
        <strong>{t("scheduling.policyHistory.heading")}</strong>
      </summary>
      <p className="muted small">{t("scheduling.policyHistory.hint")}</p>
      <div className="row-actions">
        <label>
          <input
            type="checkbox"
            checked={pauses}
            onChange={(e) => setPauses(e.target.checked)}
          />{" "}
          {t("scheduling.policyHistory.showPauses")}
        </label>
        <input
          type="text"
          value={reason}
          maxLength={500}
          placeholder={t("scheduling.policyHistory.reasonPlaceholder")}
          aria-label={t("scheduling.policyHistory.reasonPlaceholder")}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
      {error && <p className="warn-text">{error}</p>}
      {changes?.length === 0 && (
        <p className="muted small">{t("scheduling.policyHistory.empty")}</p>
      )}
      <ul className="history-list">
        {(changes ?? []).map((c, i) => (
          <li key={c.id} data-testid="policy-change">
            <details>
              <summary>
                <code>#{c.id}</code>{" "}
                {c.at && (
                  <time dateTime={c.at}>
                    {formatDateTime(c.at, i18n.language) ?? c.at}
                  </time>
                )}{" "}
                <strong>
                  {t(`scheduling.policyHistory.kind.${c.kind}`, {
                    defaultValue: c.kind,
                  })}
                </strong>{" "}
                {t("scheduling.policyHistory.by", {
                  name: c.by ?? t("scheduling.policyHistory.hub"),
                })}
                {c.reason && <span className="muted"> – {c.reason}</span>}
              </summary>
              <pre className="report-diff">
                {c.diff.map((line, n) => (
                  <div key={n} className={lineClass(line)}>
                    {line}
                  </div>
                ))}
              </pre>
              {i > 0 && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void restore(c)}
                >
                  {t("scheduling.policyHistory.restore")}
                </button>
              )}
            </details>
          </li>
        ))}
      </ul>
    </details>
  );
}
