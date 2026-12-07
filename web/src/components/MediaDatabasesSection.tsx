import { useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import {
  MEDIA_SOURCES,
  mediaDatabaseProblem,
  mediaDatabasesOf,
  withMediaDatabases,
  type MediaSource,
} from "../hostRead";
import type { NodeDetail } from "../types";

interface Props {
  api: ApiClient;
  node: NodeDetail;
  onSaved: () => void;
}

/**
 * The media servers' database files that media.history reads with fixed queries (#400, #755). A
 * file here is an entry of its own, not a released folder: the file tools never see it or its
 * folder. Saving a file switches media.history on; emptying both switches it off.
 */
export function MediaDatabasesSection({ api, node, onSaved }: Props) {
  const { t, i18n } = useTranslation();
  const config = node.config;
  const saved = mediaDatabasesOf(config);
  const savedKey = MEDIA_SOURCES.map((s) => saved[s]).join("\n");
  const [dbs, setDbs] = useState<Record<MediaSource, string>>(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  // another admin or a refetch changed the stored entries: show them (state derived while rendering)
  const [seenKey, setSeenKey] = useState(savedKey);
  if (seenKey !== savedKey) {
    setSeenKey(savedKey);
    setDbs(saved);
  }

  if (!config) return null;
  const problems = MEDIA_SOURCES.map((s) => {
    const v = dbs[s].trim();
    return v === "" ? null : mediaDatabaseProblem(v);
  });
  const dirty = MEDIA_SOURCES.map((s) => dbs[s].trim()).join("\n") !== savedKey;

  async function save() {
    if (!config) return;
    setBusy(true);
    setError(null);
    setDone(false);
    try {
      await api.putNodeConfig(node.id, withMediaDatabases(config, dbs));
      setDone(true);
      onSaved();
    } catch (err) {
      if (!(err instanceof UnauthorizedError)) setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="media-databases">
      <h3>{t("hostRead.media.heading")}</h3>
      <p className="muted small">{t("hostRead.media.hint")}</p>
      {MEDIA_SOURCES.map((s, i) => (
        <div key={s}>
          <label>
            {t(`hostRead.media.${s}Label`)}{" "}
            <input
              type="text"
              value={dbs[s]}
              spellCheck={false}
              disabled={busy}
              placeholder={t(`hostRead.media.${s}Placeholder`)}
              onChange={(e) => {
                setDone(false);
                setDbs({ ...dbs, [s]: e.target.value });
              }}
            />
          </label>
          {problems[i] && (
            <p className="error" role="alert">
              {t(`hostRead.media.problem.${problems[i]}`)}
            </p>
          )}
        </div>
      ))}
      <p className="muted small">{t("hostRead.media.saveNote")}</p>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={busy || !dirty || problems.some((p) => p !== null)}
          onClick={() => void save()}
        >
          {t("hostRead.media.save")}
        </button>
      </div>
      {done && (
        <p className="notice" role="status">
          {t("hostRead.saved")}
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
