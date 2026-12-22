import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { requestOpen } from "../layout/intent";
import type { NodeSummary } from "../types";

/** Entries per `files.list` call (the node allows 500). */
const PAGE = 500;

interface Entry {
  name: string;
  kind: string;
  size?: number;
}

interface Folder {
  path: string;
  /** The saved folder this one lies in ("↑" never goes above it). */
  root: string;
  entries: Entry[];
  /** `next_after` of the last page, when the folder holds more. */
  after: string | null;
}

interface Reader {
  path: string;
  text: string;
  /** Where the next page starts, or null at the end of the file. */
  next: number | null;
  /** The page did not start at the beginning of the file (opened at a search hit). */
  from: number;
}

interface Hit {
  file: string;
  line: number;
  offset: number;
  text: string;
}

type Answer =
  | { ok: true; out: Record<string, unknown> }
  | { ok: false; message: string };

/** A node the person can browse: it offers `files.list` (a folder is saved for it, D89). */
export function browsable(node: NodeSummary): boolean {
  return (node.capabilities ?? []).includes("files.list");
}

interface Root {
  path: string;
  /** false: the node cannot open it now (gone, or not readable by its service account). */
  available: boolean;
}

/** The child path of a folder, with the folder's own separator (Windows or POSIX). */
export function childPath(folder: string, name: string): string {
  const sep = folder.includes("\\") ? "\\" : "/";
  return folder.endsWith(sep) ? folder + name : `${folder}${sep}${name}`;
}

/** The folder above a path ("D:\\Logs\\plex" -> "D:\\Logs"), or null when there is none. */
export function parentPath(path: string): string | null {
  const sep = path.includes("\\") ? "\\" : "/";
  const trimmed =
    path.length > 1 && path.endsWith(sep) ? path.slice(0, -1) : path;
  const at = trimmed.lastIndexOf(sep);
  if (at < 0) return null;
  // keep the separator of a drive or the file system root ("D:\\", "/")
  const parent = trimmed.slice(0, at);
  return parent === "" || parent.endsWith(":") ? parent + sep : parent;
}

/** The path inside a folder, or the whole path when it does not lie there in this form. */
export function inside(folder: string, path: string): string {
  const sep = folder.includes("\\") ? "\\" : "/";
  const base = folder.endsWith(sep) ? folder : folder + sep;
  return path.startsWith(base) && path.length > base.length
    ? path.slice(base.length)
    : path;
}

function asEntries(value: unknown): Entry[] {
  return Array.isArray(value)
    ? value.filter(
        (e): e is Entry =>
          typeof e === "object" &&
          e !== null &&
          typeof (e as Entry).name === "string",
      )
    : [];
}

function asHits(value: unknown): Hit[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((f: unknown) => {
    const file = f as { path?: unknown; shown?: unknown };
    if (typeof file.path !== "string" || !Array.isArray(file.shown)) return [];
    const path = file.path;
    return (
      file.shown as { line?: unknown; offset?: unknown; text?: unknown }[]
    ).map((h) => ({
      file: path,
      line: Number(h.line ?? 0),
      offset: Number(h.offset ?? 0),
      text: typeof h.text === "string" ? h.text : "",
    }));
  });
}

/**
 * Homelab › Files on nodes (D139 item 1): the folders saved for a node (`tools.read_roots`), browsed read
 * only through the node's own `files.list`, `files.read` and `files.search`, with the person's own
 * grants on the existing capability route. No new node action; never a D137 release (item 2: a
 * release belongs to an agent task). Nothing here writes.
 */
export function MachineFiles({
  api,
  nodes,
}: {
  api: ApiClient;
  nodes: NodeSummary[];
}) {
  const { t } = useTranslation();
  const [nodeId, setNodeId] = useState<string>("");
  const choices = useMemo(() => nodes.filter(browsable), [nodes]);
  const node = useMemo(
    () =>
      choices.find((n) => n.id === nodeId) ??
      choices.find((n) => n.connected) ??
      choices[0],
    [choices, nodeId],
  );
  const id = node?.connected ? node.id : null;
  const [roots, setRoots] = useState<{ key: string; paths: Root[] } | null>(
    null,
  );
  const [folder, setFolder] = useState<Folder | null>(null);
  const [reader, setReader] = useState<Reader | null>(null);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // only the newest request may change what is shown: a slow answer for another folder, file or
  // machine must not replace a newer one (or append to it)
  const latest = useRef(0);

  const run = useCallback(
    async (
      capability: string,
      input: Record<string, unknown>,
    ): Promise<Answer> => {
      if (!id) return { ok: false, message: t("files.offline") };
      // runCapability answers a refusal of the hub or the node as ok: false (a lost sign-in throws)
      const r = await api.runCapability(id, capability, input);
      if (!r.ok)
        return {
          ok: false,
          message: r.error?.message ?? r.error?.code ?? t("files.failed"),
        };
      return { ok: true, out: (r.output ?? {}) as Record<string, unknown> };
    },
    [api, id, t],
  );

  // the node's saved folders: files.list without a path names them
  useEffect(() => {
    if (!id) return;
    let live = true;
    async function load(): Promise<void> {
      const a = await run("files.list", {});
      if (!live) return;
      if (!a.ok) {
        setError(a.message);
        return;
      }
      setError(null); // the node came back: what an earlier try said is over
      const listed = Array.isArray(a.out.roots)
        ? (a.out.roots as { path?: unknown; available?: unknown }[])
        : [];
      setRoots({
        key: id ?? "",
        paths: listed.flatMap((r) =>
          typeof r.path === "string"
            ? [{ path: r.path, available: r.available !== false }]
            : [],
        ),
      });
    }
    void load();
    return () => {
      live = false;
    };
  }, [id, run]);

  async function list(path: string, root: string, after: string | null = null) {
    const ticket = ++latest.current;
    setBusy(true);
    setError(null);
    const a = await run(
      "files.list",
      after ? { path, limit: PAGE, after } : { path, limit: PAGE },
    );
    if (ticket !== latest.current) return;
    setBusy(false);
    if (!a.ok) {
      setError(a.message);
      return;
    }
    const entries = asEntries(a.out.entries);
    const next =
      typeof a.out.next_after === "string" && a.out.next_after
        ? a.out.next_after
        : null;
    setFolder((prev) =>
      after && prev?.path === path
        ? { ...prev, entries: [...prev.entries, ...entries], after: next }
        : { path, root, entries, after: next },
    );
    if (!after) setHits(null);
  }

  async function read(path: string, offset = 0, append = false) {
    const ticket = ++latest.current;
    setBusy(true);
    setError(null);
    const a = await run("files.read", offset > 0 ? { path, offset } : { path });
    if (ticket !== latest.current) return;
    setBusy(false);
    if (!a.ok) {
      setError(a.message);
      return;
    }
    const text = typeof a.out.content === "string" ? a.out.content : "";
    const next =
      typeof a.out.next_offset === "number" ? a.out.next_offset : null;
    setReader((prev) =>
      append && prev?.path === path
        ? { ...prev, text: prev.text + text, next }
        : { path, text, next, from: offset },
    );
  }

  async function search(e: FormEvent) {
    e.preventDefault();
    if (!folder || query.trim() === "") return;
    const ticket = ++latest.current;
    setBusy(true);
    setError(null);
    const a = await run("files.search", {
      path: folder.path,
      pattern: query.trim(),
    });
    if (ticket !== latest.current) return;
    setBusy(false);
    if (!a.ok) {
      setError(a.message);
      return;
    }
    setHits(asHits(a.out.files));
  }

  function open(entry: Entry) {
    if (!folder) return;
    const path = childPath(folder.path, entry.name);
    if (entry.kind === "file") void read(path);
    else void list(path, folder.root);
  }

  function up() {
    if (!folder) return;
    if (folder.path === folder.root) {
      // up from a saved folder: the list of saved folders again
      latest.current++;
      setBusy(false);
      setFolder(null);
      setHits(null);
      return;
    }
    const parent = parentPath(folder.path);
    // never above the saved folder, also when it was written with a trailing separator
    const below = parent !== null && inside(folder.root, parent) !== parent;
    void list(below ? parent : folder.root, folder.root);
  }

  if (choices.length === 0)
    return (
      <section className="files" data-testid="machine-files">
        <h1>{t("machineFiles.heading")}</h1>
        <p className="muted">{t("machineFiles.none")}</p>
      </section>
    );

  const shownRoots = roots?.key === id ? roots.paths : null;
  return (
    <section className="files" data-testid="machine-files">
      <header className="files-head">
        <h1>{t("machineFiles.heading")}</h1>
        {choices.length > 1 ? (
          <select
            aria-label={t("machineFiles.node")}
            value={node?.id ?? ""}
            onChange={(e) => {
              latest.current++;
              setBusy(false);
              setNodeId(e.target.value);
              setFolder(null);
              setReader(null);
              setHits(null);
              setError(null);
            }}
          >
            {choices.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
                {n.connected ? "" : ` (${t("files.offline")})`}
              </option>
            ))}
          </select>
        ) : (
          <span className="muted small">
            {node?.name}
            {node?.connected ? "" : ` (${t("files.offline")})`}
          </span>
        )}
        <span className="muted small">{t("machineFiles.readOnly")}</span>
        <button
          type="button"
          className="link"
          onClick={() => requestOpen({ module: "page.file-access", props: {} })}
        >
          {t("settingsApp.section.approvals")}
        </button>
      </header>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="files-panes">
        <div className="files-treepane">
          {folder && (
            <form className="machine-search" onSubmit={(e) => void search(e)}>
              <input
                type="search"
                className="files-filter"
                placeholder={t("machineFiles.search")}
                aria-label={t("machineFiles.search")}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </form>
          )}
          <div className="files-tree" data-testid="machine-list">
            {folder === null && shownRoots === null && id && !error && (
              <p className="muted">{t("files.loading")}</p>
            )}
            {folder === null && shownRoots?.length === 0 && (
              <p className="muted">{t("machineFiles.noFolders")}</p>
            )}
            {folder === null &&
              shownRoots?.map((r) => (
                <button
                  key={r.path}
                  type="button"
                  className={`files-row machine-row${r.available ? " files-dir" : ""}`}
                  title={
                    r.available
                      ? r.path
                      : `${r.path} (${t("machineFiles.unavailable")})`
                  }
                  onClick={() => void list(r.path, r.path)}
                >
                  <span aria-hidden="true" className="files-mark">
                    ▸
                  </span>{" "}
                  {/* before the path: a long path is cut at its end */}
                  {r.available ? "" : `(${t("machineFiles.unavailable")}) `}
                  {r.path}
                </button>
              ))}
            {folder && (
              <>
                <button
                  type="button"
                  className="files-row machine-row"
                  title={folder.path}
                  onClick={up}
                >
                  <span aria-hidden="true" className="files-mark">
                    ↑
                  </span>{" "}
                  <code>{folder.path}</code>
                </button>
                {hits !== null && (
                  <>
                    {hits.length === 0 && (
                      <p className="muted">{t("machineFiles.noHits")}</p>
                    )}
                    {hits.map((h) => (
                      <button
                        key={`${h.file}:${h.offset}`}
                        type="button"
                        className="files-row machine-row"
                        data-testid="machine-hit"
                        title={h.text}
                        onClick={() => void read(h.file, h.offset)}
                      >
                        {inside(folder.path, h.file)}:{h.line} {h.text}
                      </button>
                    ))}
                    <button
                      type="button"
                      className="link"
                      onClick={() => setHits(null)}
                    >
                      {t("machineFiles.backToFolder")}
                    </button>
                  </>
                )}
                {hits === null &&
                  folder.entries.map((e) => (
                    <button
                      key={e.name}
                      type="button"
                      className={`files-row machine-row${e.kind === "file" ? "" : " files-dir"}${reader?.path === childPath(folder.path, e.name) ? " files-cursor" : ""}`}
                      data-testid="machine-entry"
                      title={e.name}
                      onClick={() => open(e)}
                    >
                      <span aria-hidden="true" className="files-mark">
                        {e.kind === "file" ? "·" : "▸"}
                      </span>{" "}
                      {e.name}
                      {e.kind === "dir" ? "/" : ""}
                    </button>
                  ))}
                {hits === null && folder.entries.length === 0 && (
                  <p className="muted">{t("files.empty")}</p>
                )}
                {hits === null && folder.after && (
                  <button
                    type="button"
                    onClick={() =>
                      void list(folder.path, folder.root, folder.after)
                    }
                  >
                    {t("machineFiles.moreEntries")}
                  </button>
                )}
              </>
            )}
          </div>
        </div>
        <div className="files-reader" data-testid="machine-reader">
          {!reader && (
            <p className="muted">
              {busy ? t("files.loading") : t("files.pick")}
            </p>
          )}
          {reader && (
            <>
              <div className="files-readerhead">
                <code>{reader.path}</code>
                {reader.from > 0 && (
                  <span className="muted small">
                    {t("machineFiles.fromHit")}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() =>
                    void navigator.clipboard?.writeText(reader.path)
                  }
                >
                  {t("files.copyPath")}
                </button>
              </div>
              <pre
                className="files-code machine-text"
                role="region"
                aria-label={reader.path}
              >
                {reader.text}
              </pre>
              {reader.next !== null && (
                <button
                  type="button"
                  onClick={() => void read(reader.path, reader.next ?? 0, true)}
                >
                  {t("machineFiles.readOn")}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
