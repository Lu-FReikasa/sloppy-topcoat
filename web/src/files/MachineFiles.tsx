import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { requestOpen } from "../layout/intent";
import type { NodeSummary } from "../types";
import {
  linesOf,
  locate,
  PLACE_EVENT,
  takePlace,
  type MachinePlace,
} from "./place";

/** Entries per `files.list` call (the node allows 500). */
const PAGE = 500;
/** How far a card's place is looked for: as many pages of the file as the hub reads for the card. */
const PLACE_PAGES = 12;
/** Bytes per page then (the most the node returns). */
const PLACE_BYTES = 49_152;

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
  // the place a card of Administration opened (D139 item 4), with its suggestion
  const [place, setPlace] = useState<MachinePlace | null>(null);
  // why the place could not be read: apart from `error`, which the answer of files.list clears
  const [placeError, setPlaceError] = useState<string | null>(null);
  const markRef = useRef<HTMLDivElement | null>(null);
  // the place that was read: a machine that comes back must not take the person there again
  const placeRead = useRef<MachinePlace | null>(null);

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

  useEffect(() => {
    const take = () => {
      const next = takePlace();
      if (!next) return;
      latest.current++;
      setBusy(false);
      setNodeId(next.nodeId);
      setFolder(null);
      setReader(null);
      setHits(null);
      setError(null);
      setPlaceError(null);
      setPlace(next);
    };
    take();
    window.addEventListener(PLACE_EVENT, take);
    return () => window.removeEventListener(PLACE_EVENT, take);
  }, []);
  // the machine is not this one when it is gone or reads no files any more: never its neighbour
  const placeAway = place !== null && id !== place.nodeId;
  useEffect(() => {
    if (!place || placeAway || placeRead.current === place) return;
    const wanted = place;
    const ticket = ++latest.current;
    async function load(): Promise<void> {
      setBusy(true);
      setPlaceError(null);
      let text = "";
      let next: number | null = 0;
      for (let page = 0; page < PLACE_PAGES && next !== null; page++) {
        const a = await run("files.read", {
          path: wanted.path,
          offset: next,
          limit: PLACE_BYTES,
        });
        if (ticket !== latest.current) return;
        if (!a.ok) {
          setBusy(false);
          setPlaceError(a.message);
          return;
        }
        if (typeof a.out.content === "string") text += a.out.content;
        next = typeof a.out.next_offset === "number" ? a.out.next_offset : null;
        if (locate(linesOf(text), wanted)) break;
      }
      setBusy(false);
      placeRead.current = wanted;
      setReader({ path: wanted.path, text, next, from: 0 });
    }
    void load();
  }, [place, placeAway, run]);

  // the lines of the open file while it is the place's, with its lines looked up in what is loaded
  const placeLines = useMemo(
    () =>
      place && reader && reader.path === place.path && reader.from === 0
        ? linesOf(reader.text)
        : null,
    [place, reader],
  );
  const mark = useMemo(
    () => (place && placeLines ? locate(placeLines, place) : null),
    [place, placeLines],
  );
  useEffect(() => {
    markRef.current?.scrollIntoView?.({ block: "center" });
  }, [place, mark?.from]);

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
    setPlaceError(null);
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
              setPlace(null);
              setPlaceError(null);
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
      {placeError && !placeAway && (
        <p className="error" role="alert">
          {placeError}
        </p>
      )}
      {placeAway && (
        <p className="error" role="alert">
          {t("machineFiles.placeAway", { path: place.path })}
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
              {place && placeLines ? (
                <div className="machine-place">
                  <div
                    className="files-code machine-place-text"
                    role="region"
                    aria-label={reader.path}
                  >
                    {placeLines.map((text, i) => {
                      const n = i + 1;
                      const marked =
                        mark !== null && n >= mark.from && n <= mark.to;
                      return (
                        <div
                          key={n}
                          ref={marked && n === mark.from ? markRef : undefined}
                          className={`files-line${marked ? " files-marked" : ""}`}
                          data-testid={marked ? "machine-marked" : undefined}
                        >
                          <span className="files-ln" aria-hidden="true">
                            {n}
                          </span>
                          <span className="files-tx">
                            {text === "" ? " " : text}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                  <Suggestion
                    place={place}
                    moved={mark === null}
                    onClose={() => setPlace(null)}
                  />
                </div>
              ) : (
                <pre
                  className="files-code machine-text"
                  role="region"
                  aria-label={reader.path}
                >
                  {reader.text}
                </pre>
              )}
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

/** The suggestion of the card beside the file: the lines as they are and the lines instead, as plain
 *  text. The person makes the change in their own editor (D139 items 3 and 4). */
function Suggestion({
  place,
  moved,
  onClose,
}: {
  place: MachinePlace;
  /** The old lines are not in what is loaded of the file: it changed since the card was made. */
  moved: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <aside
      className="machine-suggestion"
      aria-label={t("machineFiles.suggestion")}
      data-testid="machine-suggestion"
    >
      <h2>{t("machineFiles.suggestion")}</h2>
      {moved && (
        <p className="warn-text small" role="status">
          {t("machineFiles.placeMoved", {
            where:
              place.from === place.to
                ? t("openPlace.line", { from: place.from })
                : t("openPlace.lines", { from: place.from, to: place.to }),
          })}
        </p>
      )}
      <h3>
        {t(
          moved
            ? "machineFiles.suggestionOldGone"
            : "machineFiles.suggestionOld",
        )}
      </h3>
      <pre className="files-code machine-text">{place.old}</pre>
      <h3>{t("machineFiles.suggestionNew")}</h3>
      {place.new ? (
        <pre className="files-code machine-text">{place.new}</pre>
      ) : (
        <p className="muted small">{t("machineFiles.suggestionRemove")}</p>
      )}
      <p className="muted small">{t("machineFiles.suggestionNote")}</p>
      <div className="dialog-actions">
        {place.new && (
          <button
            type="button"
            onClick={() => void navigator.clipboard?.writeText(place.new)}
          >
            {t("machineFiles.suggestionCopy")}
          </button>
        )}
        <button type="button" onClick={onClose}>
          {t("machineFiles.suggestionClose")}
        </button>
      </div>
    </aside>
  );
}
