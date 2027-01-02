import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import { libraryHref, wikiHref } from "../route";
import type { Dossier } from "../types";
import { dossierPageId } from "./library";

interface Props {
  api: ApiClient;
  dossier: Dossier;
  dossiers: Dossier[];
  onChanged: (dossiers: Dossier[]) => void;
}

/** A research dossier in the wiki: where it stands, what is near it and the way to its text with
 *  sources and quotes in the library. No wiki page: assistants do not read it here. */
export function DossierPage({ api, dossier, dossiers, onChanged }: Props) {
  const { t, i18n } = useTranslation();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const topics = [...new Set(dossiers.map((d) => d.topic).filter(Boolean))].sort();
  const near = dossier.related.flatMap((id) => dossiers.filter((d) => d.report_id === id));

  const change = (patch: { topic?: string; hidden?: boolean }) => {
    setBusy(true);
    setError("");
    api
      .wikiPlaceDossier(dossier.report_id, patch)
      .then(
        (r) => onChanged(r.dossiers),
        (e: unknown) => setError(t("wiki.failed", { error: describeError(toActionError(e), t, i18n) })),
      )
      .finally(() => setBusy(false));
  };

  return (
    <article className="wiki-doc" data-testid="wiki-dossier">
      <header className="wiki-head">
        <h1>{dossier.title}</h1>
        <p className="wiki-meta">
          {t(`reports.status.${dossier.status}`)}
          {" · "}
          {formatDateTime(dossier.updated_at, i18n.language) ?? ""}
          {" · "}
          {dossier.topic || t("wiki.library.unsorted")}
        </p>
        {dossier.keywords.length > 0 && (
          <p className="wiki-cats">
            {dossier.keywords.map((k) => (
              <span key={k} className="wiki-cat">
                {k}
              </span>
            ))}
          </p>
        )}
      </header>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="wiki-body">
        {dossier.question && dossier.question !== dossier.title && <p>{dossier.question}</p>}
        <p className="muted small">{t("wiki.library.note")}</p>
        <p>
          <a href={libraryHref(dossier.report_id)}>{t("wiki.library.open")}</a>
        </p>
        {near.length > 0 && (
          <>
            <h2>{t("wiki.library.seeAlso")}</h2>
            <ul>
              {near.map((d) => (
                <li key={d.report_id}>
                  <a href={wikiHref(dossierPageId(d.report_id))}>{d.title}</a>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      <form
        className="wiki-order"
        onSubmit={(e) => {
          e.preventDefault();
          change({ topic: String(new FormData(e.currentTarget).get("topic") ?? "") });
        }}
      >
        <label>
          {t("wiki.library.topic")}
          <input name="topic" list="wiki-topics" defaultValue={dossier.topic} maxLength={130} required />
          <datalist id="wiki-topics">
            {topics.map((x) => (
              <option key={x} value={x} />
            ))}
          </datalist>
        </label>
        <div className="wiki-order-buttons">
          <button type="submit" className="primary" disabled={busy}>
            {t("wiki.library.move")}
          </button>
          <button type="button" disabled={busy} onClick={() => change({ hidden: !dossier.hidden })}>
            {t(dossier.hidden ? "wiki.library.unhide" : "wiki.library.hide")}
          </button>
        </div>
      </form>
    </article>
  );
}
