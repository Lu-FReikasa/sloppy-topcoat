import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import deny from "../../../proto/files/release-deny.json";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { useFolderReleases } from "../data/useFolderReleases";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import {
  readRootsOf,
  WINDOWS_CAPABILITIES,
  windowsChecksOn,
} from "../hostRead";
import { requestOpen } from "../layout/intent";
import type { NodeDetail, NodeSummary } from "../types";

/** What a node's own config adds to the deny list (`tools.release_deny`, D137): it only lengthens it. */
function nodeDenyOf(node: NodeDetail): string[] {
  const tools = node.config?.tools;
  if (tools === null || typeof tools !== "object") return [];
  const list = (tools as Record<string, unknown>).release_deny;
  return Array.isArray(list)
    ? list.filter((x): x is string => typeof x === "string")
    : [];
}

/** A node the agents can read files on at all: its folders or the Windows checks are switched on. */
function reads(node: NodeSummary): boolean {
  const caps = node.capabilities ?? [];
  return (
    caps.includes("files.list") ||
    WINDOWS_CAPABILITIES.some((c) => caps.includes(c))
  );
}

/**
 * Settings › Approvals (D139 item 5): one page for what the agents may read. The person's live folder
 * releases on every node with "end now" (D137), per node what agents read without a release (the
 * node's folders and the Windows checks), and what is never readable whatever a card says (the deny
 * list of `proto/files/release-deny.json`, the node's own additions, the places D137 never
 * releases). The page only shows and ends: nothing here makes or widens a release.
 */
export function AccessPage({
  api,
  nodes,
}: {
  api: ApiClient;
  nodes: NodeSummary[];
}) {
  const { t, i18n } = useTranslation();
  const releases = useFolderReleases(api);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, NodeDetail>>({});

  const readingIds = nodes
    .filter(reads)
    .map((n) => n.id)
    .sort()
    .join(",");
  useEffect(() => {
    if (readingIds === "") return;
    let gone = false;
    async function load(): Promise<void> {
      const found = await Promise.all(
        readingIds.split(",").map(async (id) => {
          try {
            return await api.getNode(id);
          } catch {
            return null; // a node that cannot be read now is left out, not an error of the page
          }
        }),
      );
      if (gone) return;
      setDetails(
        Object.fromEntries(
          found
            .filter((n): n is NodeDetail => n !== null)
            .map((n) => [n.id, n]),
        ),
      );
    }
    void load();
    return () => {
      gone = true;
    };
  }, [api, readingIds]);

  async function end(id: string) {
    setBusy(id);
    setError(null);
    try {
      await api.revokeFolderRelease(id);
      await releases.reload();
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(null);
    }
  }

  const live = releases.data ?? [];
  const reading = nodes.flatMap((n) => {
    const d = details[n.id];
    return d === undefined ? [] : [{ n, d }];
  });
  return (
    <div className="page file-access" data-testid="file-access">
      <h2>{t("fileAccess.title")}</h2>
      <p className="muted">{t("fileAccess.intro")}</p>

      <section aria-labelledby="fa-releases">
        <h3 id="fa-releases">{t("fileAccess.releases")}</h3>
        <p className="muted small">{t("folderRelease.intro")}</p>
        {releases.data !== undefined && live.length === 0 && (
          <p className="muted">{t("fileAccess.noReleases")}</p>
        )}
        {live.length > 0 && (
          <ul className="host-roots">
            {live.map((r) => (
              <li key={r.id}>
                <span className="badge badge-proposal-running">
                  {t("folderRelease.badge")}
                </span>{" "}
                <strong>{r.node}</strong> <code>{r.path}</code>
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
                {r.conversation_id !== null && (
                  <p className="small">
                    <button
                      type="button"
                      className="link"
                      onClick={() =>
                        requestOpen({
                          module: "page.chat",
                          props: { id: r.conversation_id as string },
                        })
                      }
                    >
                      {t("fileAccess.openConversation")}
                    </button>
                  </p>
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
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </section>

      <section aria-labelledby="fa-lasting">
        <h3 id="fa-lasting">{t("fileAccess.lasting")}</h3>
        <p className="muted small">{t("fileAccess.lastingIntro")}</p>
        {reading.length === 0 && (
          <p className="muted">{t("fileAccess.noLasting")}</p>
        )}
        {reading.map(({ n, d }) => {
          const roots = readRootsOf(d.config);
          const windows = windowsChecksOn(d.config);
          const extra = nodeDenyOf(d);
          return (
            <article key={n.id} className="file-access-node">
              <h4>
                <button
                  type="button"
                  className="link"
                  onClick={() =>
                    requestOpen({ module: "page.node", props: { id: n.id } })
                  }
                >
                  {n.name}
                </button>
              </h4>
              {roots.length > 0 ? (
                <ul className="host-roots">
                  {roots.map((p) => (
                    <li key={p}>
                      <code>{p}</code>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted small">{t("fileAccess.noFolders")}</p>
              )}
              {windows && <p className="small">{t("fileAccess.windowsOn")}</p>}
              {extra.length > 0 && (
                <p className="small">
                  {t("fileAccess.nodeDeny")} <code>{extra.join(", ")}</code>
                </p>
              )}
            </article>
          );
        })}
      </section>

      <section aria-labelledby="fa-never">
        <h3 id="fa-never">{t("fileAccess.never")}</h3>
        <p className="muted small">{t("fileAccess.neverIntro")}</p>
        <ul>
          <li>{t("fileAccess.neverPlaces")}</li>
          <li>{t("fileAccess.neverSecrets")}</li>
          <li>{t("fileAccess.neverLinux")}</li>
        </ul>
        <details>
          <summary>{t("fileAccess.denyList")}</summary>
          <h4 className="small">{t("fileAccess.denyFolders")}</h4>
          <p>
            <code>{deny.dir_names.join(", ")}</code>
          </p>
          <h4 className="small">{t("fileAccess.denyFiles")}</h4>
          <p>
            <code>{deny.file_globs.join(", ")}</code>
          </p>
          <h4 className="small">{t("fileAccess.denyLinux")}</h4>
          <p>
            <code>{deny.never_linux.join(", ")}</code>
          </p>
        </details>
      </section>
    </div>
  );
}
