import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { sheetsHref } from "../route";
import type { Instrument, SheetResearchJob } from "./types";

export function ResearchForm({
  api,
  onStarted,
  onError,
}: {
  api: ApiClient;
  onStarted: () => void;
  onError: (e: unknown) => void;
}) {
  const { t } = useTranslation();
  const [song, setSong] = useState("");
  const [artist, setArtist] = useState("");
  const [instrument, setInstrument] = useState<Instrument>("guitar");
  const [wish, setWish] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!song.trim()) return;
    setBusy(true);
    api
      .sheetResearchStart({ song: song.trim(), artist: artist.trim(), instrument, wish: wish.trim() })
      .then(() => {
        setSong("");
        setWish("");
        onStarted();
      }, onError)
      .finally(() => setBusy(false));
  };
  return (
    <form className="sheets-form" onSubmit={submit} aria-label={t("sheets.research.title")}>
      <h2>{t("sheets.research.title")}</h2>
      <input value={song} onChange={(e) => setSong(e.target.value)} placeholder={t("sheets.research.song")} aria-label={t("sheets.research.song")} />
      <input value={artist} onChange={(e) => setArtist(e.target.value)} placeholder={t("sheets.research.artist")} aria-label={t("sheets.research.artist")} />
      <div className="sheets-row">
        <select value={instrument} onChange={(e) => setInstrument(e.target.value as Instrument)} aria-label={t("sheets.instrumentLabel")}>
          <option value="guitar">{t("sheets.instrument.guitar")}</option>
          <option value="piano">{t("sheets.instrument.piano")}</option>
        </select>
        <input value={wish} onChange={(e) => setWish(e.target.value)} placeholder={t("sheets.research.wish")} aria-label={t("sheets.research.wish")} />
      </div>
      <button type="submit" disabled={busy || !song.trim()}>
        {t("sheets.research.start")}
      </button>
    </form>
  );
}

export function Jobs({ jobs }: { jobs: SheetResearchJob[] }) {
  const { t } = useTranslation();
  return (
    <ul className="sheets-jobs" data-testid="sheets-jobs">
      {jobs.slice(0, 5).map((j) => (
        <li key={j.id} className={`sheets-job sheets-job-${j.status}`}>
          <div>
            <strong>{j.song}</strong> {j.artist && <span className="muted">– {j.artist}</span>}{" "}
            <span className="sheets-badge">{t(`sheets.research.status.${j.status}`)}</span>
          </div>
          {j.status === "running" && j.steps.length > 0 && <div className="muted small">{j.steps[j.steps.length - 1]}</div>}
          {j.status === "failed" && <div className="error small">{j.error}</div>}
          {j.status === "done" && (
            <div className="small">
              {j.sheet_id ? <a href={sheetsHref(j.sheet_id)}>{t("sheets.research.openSheet")}</a> : <span className="muted">{t("sheets.research.noSheet")}</span>}
              {j.report_id && (
                <>
                  {" · "}
                  <a href={`#/library/report:${j.report_id}`}>{t("sheets.research.openReport")}</a>
                </>
              )}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export function PasteForm({ api, onSaved, onError }: { api: ApiClient; onSaved: () => void; onError: (e: unknown) => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [format, setFormat] = useState<"plain" | "chordpro">("plain");
  const [instrument, setInstrument] = useState<Instrument>("guitar");
  if (!open)
    return (
      <button type="button" className="link-button small" onClick={() => setOpen(true)}>
        {t("sheets.paste.open")}
      </button>
    );
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    api.sheetCreate({ text, format, instrument, title: title.trim() }).then((s) => {
      setOpen(false);
      setText("");
      onSaved();
      window.location.hash = sheetsHref(s.id);
    }, onError);
  };
  return (
    <form className="sheets-form" onSubmit={submit} aria-label={t("sheets.paste.title")}>
      <h2>{t("sheets.paste.title")}</h2>
      <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("sheets.paste.songTitle")} aria-label={t("sheets.paste.songTitle")} />
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={8} placeholder={t("sheets.paste.text")} aria-label={t("sheets.paste.text")} />
      <div className="sheets-row">
        <select value={format} onChange={(e) => setFormat(e.target.value as "plain" | "chordpro")} aria-label={t("sheets.paste.format")}>
          <option value="plain">{t("sheets.paste.plain")}</option>
          <option value="chordpro">ChordPro</option>
        </select>
        <select value={instrument} onChange={(e) => setInstrument(e.target.value as Instrument)} aria-label={t("sheets.instrumentLabel")}>
          <option value="guitar">{t("sheets.instrument.guitar")}</option>
          <option value="piano">{t("sheets.instrument.piano")}</option>
        </select>
      </div>
      <div className="sheets-row">
        <button type="submit" disabled={!text.trim()}>
          {t("sheets.paste.save")}
        </button>
        <button type="button" className="link-button" onClick={() => setOpen(false)}>
          {t("sheets.cancel")}
        </button>
      </div>
    </form>
  );
}
