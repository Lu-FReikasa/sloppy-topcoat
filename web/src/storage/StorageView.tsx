import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { formatBytes } from "../format";
import type { NodeSummary } from "../types";
import { requestCompose } from "../desktop/compose";
import { childPath, parentPath } from "../files/MachineFiles";
import { Duplicates } from "./Duplicates";
import { ScanRoots } from "./ScanRoots";
import {
  asScan,
  STORAGE_CAPABILITY,
  type Duplicates as Found,
  type Entry,
  type Scan,
} from "./scan";
import { isDenied, report } from "./share";
import { treemap } from "./treemap";
import "./storage.css";

const MAP = { x: 0, y: 0, w: 1000, h: 360 };
/** Boxes of the map smaller than this show no name. */
const LABEL = { w: 90, h: 50 };
const POLL_MS = 500;

interface Root {
  path: string;
  available: boolean;
}

/**
 * Homelab › Files on nodes › Disk usage (D161): what takes up the space on a machine, from the
 * node's `storage.scan`. Nothing here changes a file, and no file content is shown.
 */
export function StorageView({
  api,
  nodes,
  refreshNodes,
}: {
  api: ApiClient;
  nodes: NodeSummary[];
  refreshNodes?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [nodeId, setNodeId] = useState("");
  const node =
    nodes.find((n) => n.id === nodeId) ??
    nodes.find((n) => n.connected && n.capabilities?.includes(STORAGE_CAPABILITY)) ??
    nodes.find((n) => n.connected) ??
    nodes[0];
  const id = node?.connected ? node.id : null;
  const [choosing, setChoosing] = useState(false);
  const [roots, setRoots] = useState<Root[] | null>(null);
  const [root, setRoot] = useState("");
  const [scan, setScan] = useState<Scan | null>(null);
  const [walking, setWalking] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0);
  const [reload, setReload] = useState(0);
  // the folder whose duplicates are asked for
  const [comparing, setComparing] = useState<string | null>(null);
  const [found, setFound] = useState<{ path: string; result: Found } | null>(null);
  // only the newest request may change what is shown
  const latest = useRef(0);
  const bytes = (n: number) => formatBytes(n, i18n.language);

  const call = useCallback(
    async (input: Record<string, unknown>) => {
      if (!id) throw new Error(t("files.offline"));
      const r = await api.runCapability(id, STORAGE_CAPABILITY, input);
      if (!r.ok) throw new Error(r.error?.message ?? r.error?.code ?? t("files.failed"));
      return (r.output ?? {}) as Record<string, unknown>;
    },
    [api, id, t],
  );

  const reset = useCallback(() => {
    latest.current++;
    setScan(null);
    setWalking(null);
    setError(null);
    setRoot("");
    setComparing(null);
    setFound(null);
  }, []);

  const keepFound = useCallback(
    (result: Found) => comparing && setFound({ path: comparing, result }),
    [comparing],
  );

  // into the draft of the Administration chat: the person reads it there and sends it, or not
  function hand(shown: Scan) {
    const words = {
      intro: t("storage.share.intro", { node: node?.name }),
      total: t("storage.share.total"),
      contents: t("storage.share.contents"),
      largest: t("storage.largest"),
      duplicates: t("storage.share.duplicates"),
      withheld: (n: number, size: string) => t("storage.share.withheld", { n, size }),
    };
    const result = found?.path === shown.path ? found.result : null;
    requestCompose("admin", report(words, shown, result, bytes));
  }

  useEffect(() => {
    if (!id || !node?.capabilities?.includes(STORAGE_CAPABILITY)) return;
    let live = true;
    call({}).then(
      (out) => live && setRoots(Array.isArray(out.roots) ? (out.roots as Root[]) : []),
      (err: unknown) => live && setError(err instanceof Error ? err.message : String(err)),
    );
    return () => {
      live = false;
    };
  }, [id, call, reload, node?.capabilities]);

  async function open(path: string, refresh = false) {
    const ticket = ++latest.current;
    setError(null);
    setWalking(0);
    try {
      let out = await call(refresh ? { path, refresh: true } : { path });
      while (out.state === "running" && ticket === latest.current) {
        setWalking(Number(out.files_seen ?? 0));
        await new Promise((done) => setTimeout(done, POLL_MS));
        if (ticket !== latest.current) return;
        out = await call({ path });
      }
      if (ticket !== latest.current) return;
      setScan(asScan(out));
      setCursor(0);
    } catch (err) {
      if (ticket === latest.current) setError(err instanceof Error ? err.message : String(err));
    }
    if (ticket === latest.current) setWalking(null);
  }
  // a walk that is still polled ends with the view
  useEffect(
    () => () => {
      latest.current++;
    },
    [],
  );

  function enter(e: Entry) {
    if (scan && e.kind === "dir") void open(childPath(scan.path, e.name));
  }

  function up() {
    if (!scan) return;
    const parent = parentPath(scan.path);
    if (scan.path === root || parent === null) reset();
    else void open(parent.length < root.length ? root : parent);
  }

  function keys(e: KeyboardEvent) {
    if (!scan) return;
    const last = scan.entries.length - 1;
    const step: Record<string, () => void> = {
      ArrowDown: () => setCursor((c) => Math.min(c + 1, last)),
      ArrowUp: () => setCursor((c) => Math.max(c - 1, 0)),
      ArrowRight: () => scan.entries[cursor] && enter(scan.entries[cursor]),
      Enter: () => scan.entries[cursor] && enter(scan.entries[cursor]),
      ArrowLeft: up,
      Backspace: up,
    };
    const vi: Record<string, string> = {
      j: "ArrowDown",
      k: "ArrowUp",
      l: "ArrowRight",
      h: "ArrowLeft",
    };
    const run = step[vi[e.key] ?? e.key];
    if (run) {
      e.preventDefault();
      run();
    }
  }

  const age = (iso?: string) =>
    iso
      ? new Date(iso).toLocaleDateString(i18n.language, { year: "numeric", month: "2-digit" })
      : "";
  const boxes = scan
    ? treemap(
        scan.entries.map((e) => e.size),
        MAP,
      )
    : [];
  const ready = node?.capabilities?.includes(STORAGE_CAPABILITY) ?? false;

  if (!node) return <p className="muted">{t("storage.noNodes")}</p>;
  return (
    <div className="storage" data-testid="storage">
      <div className="storage-bar">
        <select
          aria-label={t("machineFiles.node")}
          value={node.id}
          onChange={(e) => {
            reset();
            setRoots(null);
            setChoosing(false);
            setNodeId(e.target.value);
          }}
        >
          {nodes.map((n) => (
            <option key={n.id} value={n.id}>
              {n.name}
              {n.connected ? "" : ` (${t("files.offline")})`}
            </option>
          ))}
        </select>
        <button type="button" aria-expanded={choosing} onClick={() => setChoosing(!choosing)}>
          {t("storage.choose")}
        </button>
        <span className="muted small">{t("storage.readOnly")}</span>
      </div>
      {(choosing || !ready) && (
        <ScanRoots
          key={node.id}
          api={api}
          nodeId={node.id}
          onSaved={() => {
            reset();
            refreshNodes?.();
            setReload((n) => n + 1);
          }}
        />
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {ready && !scan && walking === null && (
        <ul className="storage-drives">
          {roots?.map((r) => (
            <li key={r.path}>
              <button
                type="button"
                disabled={!r.available}
                onClick={() => {
                  setRoot(r.path);
                  void open(r.path);
                }}
              >
                {r.path}
                {r.available ? "" : ` (${t("machineFiles.unavailable")})`}
              </button>
            </li>
          ))}
        </ul>
      )}
      {walking !== null && (
        <p role="status">
          {t("storage.walking", { files: walking.toLocaleString(i18n.language) })}{" "}
          <button type="button" className="link" onClick={reset}>
            {t("storage.stopWaiting")}
          </button>
        </p>
      )}
      {scan && walking === null && (
        <>
          <div className="storage-bar">
            <button type="button" onClick={up}>
              ↑ {t("storage.up")}
            </button>
            <code>{scan.path}</code>
            <strong>{bytes(scan.size)}</strong>
            <span className="muted small">
              {t("storage.files", { n: scan.files.toLocaleString(i18n.language) })}
            </span>
            <button type="button" onClick={() => void open(scan.path, true)}>
              {t("storage.rescan")}
            </button>
            <button type="button" onClick={() => void navigator.clipboard?.writeText(scan.path)}>
              {t("files.copyPath")}
            </button>
            <button type="button" onClick={() => setComparing(scan.path)}>
              {t("storage.dup.find")}
            </button>
            <button type="button" disabled={isDenied(scan.path)} onClick={() => hand(scan)}>
              {t("storage.share.hand")}
            </button>
          </div>
          {comparing === scan.path && (
            <Duplicates key={comparing} call={call} path={comparing} onFound={keepFound} />
          )}
          {(scan.unreadable > 0 || scan.otherFileSystems > 0) && (
            <p className="muted small">
              {t("storage.leftOut", {
                unreadable: scan.unreadable,
                other: scan.otherFileSystems,
              })}
            </p>
          )}
          <div className="storage-map" aria-hidden="true">
            {scan.entries.map((e, i) => {
              const b = boxes[i]!;
              return b.w > 0 ? (
                <div
                  key={e.name}
                  className={`storage-box storage-${e.kind}${i === cursor ? " storage-at" : ""}`}
                  style={{
                    left: `${(100 * b.x) / MAP.w}%`,
                    top: `${(100 * b.y) / MAP.h}%`,
                    width: `${(100 * b.w) / MAP.w}%`,
                    height: `${(100 * b.h) / MAP.h}%`,
                  }}
                  title={`${e.name} · ${bytes(e.size)}`}
                  onClick={() => enter(e)}
                >
                  {b.w > LABEL.w && b.h > LABEL.h && (
                    <>
                      {e.name}
                      <br />
                      <span className="muted">{bytes(e.size)}</span>
                    </>
                  )}
                </div>
              ) : null;
            })}
          </div>
          <div className="storage-columns">
            <div
              className="storage-list"
              role="listbox"
              tabIndex={0}
              aria-label={scan.path}
              aria-activedescendant={scan.entries.length ? `storage-${cursor}` : undefined}
              onKeyDown={keys}
            >
              {scan.entries.map((e, i) => (
                <div
                  key={e.name}
                  id={`storage-${i}`}
                  role="option"
                  aria-selected={i === cursor}
                  className="storage-row"
                  onClick={() => {
                    setCursor(i);
                    enter(e);
                  }}
                >
                  <span
                    className="storage-share"
                    style={{ width: `${scan.size ? (100 * e.size) / scan.size : 0}%` }}
                  />
                  <span className="storage-name">
                    {e.name}
                    {e.kind === "dir" ? "/" : e.kind === "link" ? " →" : ""}
                  </span>
                  <span className="muted small">{age(e.newest)}</span>
                  <span className="storage-size">{bytes(e.size)}</span>
                </div>
              ))}
              {scan.entries.length === 0 && <p className="muted">{t("files.empty")}</p>}
              {scan.moreEntries > 0 && (
                <p className="muted small">
                  {t("storage.more", { n: scan.moreEntries, size: bytes(scan.moreSize) })}
                </p>
              )}
            </div>
            <div className="storage-largest">
              <h2>{t("storage.largest")}</h2>
              {scan.largest.length === 0 && <p className="muted small">{t("storage.noLargest")}</p>}
              <ol>
                {scan.largest.map((f) => (
                  <li key={f.name}>
                    <span className="storage-size">{bytes(f.size)}</span>{" "}
                    <span className="muted small">{age(f.newest)}</span>
                    <br />
                    <code>{f.name}</code>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
