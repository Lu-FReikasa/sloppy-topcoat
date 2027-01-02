import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { formatBytes } from "../format";
import { childPath } from "../files/MachineFiles";
import { asDuplicates, type Duplicates as Found } from "./scan";

const POLL_MS = 1000;

/**
 * The files of the same content below one folder (D161). The node reads the files to compare them;
 * only paths, sizes and times come back. Leaving the view leaves the comparison running.
 */
export function Duplicates({
  call,
  path,
  onFound,
}: {
  call: (input: Record<string, unknown>) => Promise<Record<string, unknown>>;
  path: string;
  onFound: (found: Found) => void;
}) {
  const { t, i18n } = useTranslation();
  const [found, setFound] = useState<Found | null>(null);
  const [progress, setProgress] = useState<{
    read: number;
    total: number;
  } | null>({
    read: 0,
    total: 0,
  });
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);
  const bytes = (n: number) => formatBytes(n, i18n.language);

  // a higher number compares again instead of asking for the last result
  const [round, setRound] = useState(0);

  useEffect(() => {
    const ticket = ++latest.current;
    const current = () => ticket === latest.current;
    async function compare() {
      const input = { path, duplicates: true };
      let out = await call(round > 0 ? { ...input, refresh: true } : input);
      while (out.state === "running" && current()) {
        setProgress({ read: Number(out.bytes_read ?? 0), total: Number(out.bytes_total ?? 0) });
        await new Promise((done) => setTimeout(done, POLL_MS));
        if (!current()) return;
        out = await call(input);
      }
      if (!current()) return;
      const result = asDuplicates(out);
      setFound(result);
      onFound(result);
      setProgress(null);
    }
    const tickets = latest;
    compare().catch((err: unknown) => {
      if (!current()) return;
      setError(err instanceof Error ? err.message : String(err));
      setProgress(null);
    });
    return () => {
      tickets.current++;
    };
  }, [call, path, round, onFound]);

  function again() {
    setError(null);
    setFound(null);
    setProgress({ read: 0, total: 0 });
    setRound((n) => n + 1);
  }

  function stop() {
    latest.current++;
    setProgress(null);
    call({ stop: true }).catch((err: unknown) =>
      setError(err instanceof Error ? err.message : String(err)),
    );
  }

  return (
    <section className="storage-dups" aria-label={t("storage.dup.title")}>
      <h2>{t("storage.dup.title")}</h2>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {progress && (
        <p role="status">
          {t("storage.dup.comparing", {
            read: bytes(progress.read),
            total: bytes(progress.total),
          })}{" "}
          <button type="button" className="link" onClick={stop}>
            {t("storage.dup.stop")}
          </button>
        </p>
      )}
      {!progress && (
        <button type="button" onClick={again}>
          {t("storage.dup.again")}
        </button>
      )}
      {found && (
        <>
          <p>
            {found.groups.length === 0
              ? t("storage.dup.none")
              : t("storage.dup.summary", { size: bytes(found.redundant) })}
          </p>
          {(found.unreadable > 0 || found.onlineOnly > 0 || found.capped || found.stopped) && (
            <p className="muted small">
              {t("storage.dup.leftOut", {
                unreadable: found.unreadable,
                online: found.onlineOnly,
              })}
              {(found.capped || found.stopped) && ` ${t("storage.dup.partial")}`}
            </p>
          )}
          <ol className="storage-groups">
            {found.groups.map((g) => (
              <li key={g.files[0]?.path}>
                <strong>{bytes(g.size)}</strong>{" "}
                <span className="muted small">
                  {t("storage.dup.copies", { n: g.files.length + g.more })}
                </span>
                {g.files.map((f) => (
                  <div key={f.path} className="storage-copy">
                    <code>{f.path}</code>
                    <button
                      type="button"
                      className="link"
                      onClick={() => void navigator.clipboard?.writeText(childPath(path, f.path))}
                    >
                      {t("files.copyPath")}
                    </button>
                  </div>
                ))}
              </li>
            ))}
          </ol>
          {found.moreGroups > 0 && (
            <p className="muted small">{t("storage.dup.moreGroups", { n: found.moreGroups })}</p>
          )}
        </>
      )}
    </section>
  );
}
