import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ImageViewer } from "../chat/ChatImages";
import { useImageUrl } from "../chat/images";
import { describeError, toActionError } from "../errors";
import type { HandbookIssue, HandbookPage, HandbookPicture } from "../types";
import { Contents } from "./Contents";

const headingId = (i: number): string => `app-group-${i}`;

/** A picture of the window; a click shows it large. */
function Picture({ picture, load }: { picture: HandbookPicture; load: (p: HandbookPicture) => Promise<string> }) {
  const { t } = useTranslation();
  const [large, setLarge] = useState(false);
  const close = useCallback(() => setLarge(false), []);
  const url = useImageUrl(useCallback(() => load(picture), [load, picture]));
  if (url === "failed") return <p className="muted small">{t("wiki.app.picture.missing")}</p>;
  return (
    <figure className="wiki-app-picture">
      <button
        type="button"
        style={{ aspectRatio: `${picture.width} / ${picture.height}` }}
        aria-label={t("wiki.app.picture.open", { shows: picture.shows })}
        disabled={!url}
        onClick={() => setLarge(true)}
      >
        {url && <img src={url} alt="" />}
      </button>
      <figcaption>
        {picture.shows}
        {!picture.current && ` ${t("wiki.app.picture.old")}`}
      </figcaption>
      {large && url && <ImageViewer src={url} alt={picture.shows} onClose={close} />}
    </figure>
  );
}

/** The missing texts of a page, drafted by the hub's agent on an admin's click. It works in an issue
 *  of its own, where its draft waits for the person like every fix. */
function Describe({ api, view, language, issue: before }: { api: ApiClient; view: string; language: "en" | "de"; issue: HandbookIssue | null }) {
  const { t, i18n } = useTranslation();
  const [issue, setIssue] = useState(before);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const button = useRef<HTMLButtonElement>(null);
  const link = useRef<HTMLAnchorElement>(null);
  const held = useRef(false);
  // the button goes when the run is on: the focus it had goes to the issue
  useEffect(() => {
    if (held.current) link.current?.focus();
    held.current = false;
  }, [issue]);
  const start = () => {
    if (busy) return;
    setBusy(true);
    setError("");
    api
      .describeWindow(view, language)
      .then(
        (started) => {
          held.current = document.activeElement === button.current;
          setIssue(started);
        },
        (e: unknown) => setError(describeError(toActionError(e), t, i18n)),
      )
      .finally(() => setBusy(false));
  };
  const waits = issue !== null && issue.state !== "open";
  return (
    <div className="wiki-describe">
      <p className="muted small">{t("wiki.app.describe.help")}</p>
      {!waits && (
        <button type="button" ref={button} aria-disabled={busy} onClick={start}>
          {t("wiki.app.describe.start")}
        </button>
      )}
      <p role="status">
        {waits && `${t(`wiki.app.describe.${issue.state}`)} `}
        {issue && <a ref={link} href={`#/project/${issue.project}/${issue.task}`}>{t("wiki.app.describe.issue", { number: issue.number })}</a>}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** The handbook page of one window of the GUI: what it is for, how to open it and what its
 *  controls do. The hub puts it together from the GUI map and the texts that come with it, so
 *  there is nothing to edit, no version and no place to choose here. */
export function AppPage({ api, view }: { api: ApiClient; view: string }) {
  const { t, i18n } = useTranslation();
  const language = i18n.language.startsWith("de") ? "de" : "en";
  const [page, setPage] = useState<HandbookPage | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    api.handbookPage(view, language).then(
      (p) => {
        if (!current) return;
        setPage(p);
        setError("");
      },
      (e) => current && setError(describeError(toActionError(e), t, i18n)),
    );
    return () => {
      current = false;
    };
  }, [api, view, language, t, i18n]);

  const load = useCallback((p: HandbookPicture) => api.handbookPicture(view, p.name, language, p.version), [api, view, language]);

  if (error)
    return (
      <article className="wiki-doc">
        <p className="error" role="alert">
          {error}
        </p>
      </article>
    );
  if (!page)
    return (
      <article className="wiki-doc">
        <p className="muted">{t("app.loading")}</p>
      </article>
    );
  return (
    <>
      <article className="wiki-doc" data-testid="wiki-app">
        <header className="wiki-head">
          <h1>{page.title}</h1>
          <p className="wiki-meta">
            {t("wiki.app.comes")}
            {page.admin && ` ${t("wiki.app.admin")}`}
          </p>
        </header>
        <p>{page.about}</p>
        {page.link && (
          <p>
            <a className="button" href={page.link}>
              {t("wiki.app.open")}
            </a>
          </p>
        )}
        {page.picture && <Picture picture={page.picture} load={load} />}
        {page.groups.map((g, i) => (
          <section key={g.title} className="wiki-app-group" aria-labelledby={headingId(i)}>
            <h2 id={headingId(i)}>{g.title}</h2>
            {g.picture && <Picture picture={g.picture} load={load} />}
            <dl>
              {g.controls.map((c) => (
                <div key={c.key}>
                  <dt>{c.name}</dt>
                  <dd>{c.text}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
        {page.undescribed.length > 0 && (
          <details className="wiki-removed">
            <summary>{t("wiki.app.undescribed", { count: page.undescribed.length })}</summary>
            <p>{page.undescribed.join(" · ")}</p>
            {page.can_describe && <Describe api={api} view={view} language={language} issue={page.issue} />}
          </details>
        )}
      </article>
      <Contents items={page.groups.map((g, i) => ({ id: headingId(i), text: g.title }))} />
    </>
  );
}
