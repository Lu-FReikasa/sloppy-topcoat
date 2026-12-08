import { useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { useFolderReleases } from "../data/useFolderReleases";
import { formatDateTime } from "../format";
import type { NodeDetail } from "../types";

interface Props {
  api: ApiClient;
  node: NodeDetail;
}

/**
 * The person's live one-off folder releases on this node (D137): which folder, why, how much of
 * it was read, until when, and a button that ends one now. A release is only ever made by a click
 * on the agent's card; nothing here makes or widens one.
 */
export function FolderReleasesSection({ api, node }: Props) {
  const { t, i18n } = useTranslation();
  const all = useFolderReleases(api);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // the hub's sweep ends one by itself and says so on the stream, which reloads the list
  const releases = (all.data ?? []).filter((r) => r.node_id === node.id);

  async function end(id: string) {
    setBusy(id);
    setError(null);
    try {
      await api.revokeFolderRelease(id);
      await all.reload();
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(null);
    }
  }

  if (releases.length === 0 && !error) return null;
  return (
    <section className="folder-releases" data-testid="folder-releases">
      <h2>{t("folderRelease.heading")}</h2>
      <p className="muted small">{t("folderRelease.intro")}</p>
      <ul className="host-roots">
        {releases.map((r) => (
          <li key={r.id}>
            <span className="badge badge-proposal-running">
              {t("folderRelease.badge")}
            </span>{" "}
            <code>{r.path}</code>
            <p className="muted small">{r.reason}</p>
            <p className="muted small">
              {t("folderRelease.state", {
                when: formatDateTime(r.expires_at, i18n.language),
                uses: r.uses,
                reads: r.max_reads,
              })}
            </p>
            {r.task_id === null && (
              <p className="muted small">{t("folderRelease.waiting")}</p>
            )}
            <button
              type="button"
              disabled={busy === r.id}
              onClick={() => void end(r.id)}
            >
              {t("folderRelease.end")}
            </button>
          </li>
        ))}
      </ul>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
