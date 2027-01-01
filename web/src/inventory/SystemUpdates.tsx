import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { usePoll } from "../data/usePoll";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import type { NodeUpdates } from "../types";

const POLL_MS = 60_000;

/** Pending updates per node (D159). "Check" starts a research about one update; nothing is ever
 *  installed from here. Admins only: for anybody else the list stays empty. */
export function SystemUpdates({ api, nodeId }: { api: ApiClient; nodeId?: string }) {
  const { t, i18n } = useTranslation();
  const [nodes, setNodes] = useState<NodeUpdates[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const locale = i18n.resolvedLanguage === "de" ? "de" : "en";

  const load = useCallback(() => {
    // a refusal (no admin) or an older hub: no section, the rest of the page is unaffected
    api.systemUpdates().then(
      (r) => setNodes(r.nodes ?? []),
      () => undefined,
    );
  }, [api]);
  useEffect(() => {
    load();
  }, [load]);
  usePoll(load, POLL_MS);

  async function act(key: string, run: () => Promise<void>) {
    setBusy(key);
    setError(null);
    try {
      await run();
    } catch (err) {
      setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(null);
    }
  }

  const shown = nodeId ? nodes.filter((n) => n.node_id === nodeId) : nodes;
  if (shown.length === 0) return null;

  return (
    <div data-testid="system-updates">
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {shown.map((n) => (
        <article className="card" key={n.node_id}>
          <div className="card-head">
            <h2>{t("systemUpdates.heading", { name: n.node })}</h2>
            {n.reboot_required && <span className="badge badge-degraded">{t("systemUpdates.reboot")}</span>}
            <span className="spacer" />
            <button
              type="button"
              disabled={!n.online || !n.enabled || busy !== null}
              onClick={() =>
                void act(n.node_id, async () => setNodes((await api.refreshSystemUpdates(n.node_id)).nodes))
              }
            >
              {t("inventory.refresh")}
            </button>
          </div>
          <p className="muted small">
            {n.distro ? `${n.distro} · ` : ""}
            {n.lists_updated_at
              ? t("systemUpdates.listsAt", { at: formatDateTime(n.lists_updated_at, locale) })
              : t("systemUpdates.listsUnknown")}
          </p>
          {n.drivers.map((d) => (
            <p key={d.gpu} className="small">
              {t("systemUpdates.driver", { gpu: d.gpu, version: d.version })}
            </p>
          ))}
          {n.error && <p className="notice">{t("systemUpdates.failed", { reason: n.error })}</p>}
          {Object.values(n.section_errors).map((reason) => (
            <p key={reason} className="notice">
              {t("systemUpdates.failed", { reason })}
            </p>
          ))}
          {n.held.length > 0 && <p className="small">{t("systemUpdates.held", { names: n.held.join(", ") })}</p>}
          {n.collected_at === null ? (
            <p className="muted">{t("systemUpdates.never")}</p>
          ) : n.section_errors.packages ? null : n.packages.length === 0 ? (
            <p className="muted">{t("systemUpdates.none")}</p>
          ) : (
            <details>
              <summary>{t("systemUpdates.count", { count: n.packages.length })}</summary>
              <div className="table-wrap">
                <table className="models">
                  <tbody>
                    {n.packages.map((p) => (
                      <tr key={p.name}>
                        <td>{p.name}</td>
                        <td className="muted small">
                          {p.old} → {p.version}
                        </td>
                        <td className="actions-cell">
                          {p.research_task_id && (
                            <a href={`#/tasks/${encodeURIComponent(p.research_task_id)}`}>
                              {t("systemUpdates.report")}
                            </a>
                          )}{" "}
                          <button
                            type="button"
                            className="small"
                            disabled={busy !== null}
                            title={t("systemUpdates.checkHint")}
                            onClick={() =>
                              void act(`${n.node_id}:${p.name}`, async () => {
                                await api.researchUpdate(n.node_id, p.name, locale);
                                load();
                              })
                            }
                          >
                            {t("systemUpdates.check")}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {n.truncated && <p className="muted small">{t("systemUpdates.truncated")}</p>}
            </details>
          )}
        </article>
      ))}
    </div>
  );
}
