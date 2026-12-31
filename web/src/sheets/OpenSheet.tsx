import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { sheetsHref } from "../route";
import { Checks } from "./Checks";
import { Corrections } from "./Corrections";
import type { Instrument, SheetComparison, SheetDetail, SheetSummary } from "./types";
import { PrintDialog } from "./PrintSheets";
import { asWritten, collapseRepeats } from "./collapse";
import { useTabList } from "../components/useTabList";
import { History } from "./History";
import { Body, Flow } from "./SheetBody";
import { TransposeControl, TransposedFrom, transposeSaved, useRememberedTranspose } from "./transpose";

/** The open sheet. `versions` are the versions of its song, oldest first: with more than one, a
 *  "Versions" tab compares the open one with the others (read-only, #159). */
export function OpenSheet({
  api,
  id,
  at = "sheet",
  versions,
  onChanged,
  onDeleted,
  onStage,
}: {
  api: ApiClient;
  id: string;
  /** The tab it opens at. */
  at?: "sheet" | "history";
  versions: SheetSummary[];
  onChanged: () => void;
  onDeleted: (title: string) => void;
  onStage: () => void;
}) {
  const tabList = useTabList();
  const { t, i18n } = useTranslation();
  const [sheet, setSheet] = useState<SheetDetail | null>(null);
  const [instrument, setInstrument] = useState<Instrument | null>(null);
  // null: the sheet's remembered transposition, as the hub names it in the view
  const [transpose, setTranspose] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<"sheet" | "sources" | "versions" | "history" | "chordpro">(at);
  const [printing, setPrinting] = useState(false);
  const [collapse, setCollapse] = useState(false);
  const [keeping, setKeeping] = useState(false);
  const fail = useCallback((e: unknown) => setError(describeError(toActionError(e), t, i18n)), [t, i18n]);

  const saveTranspose = useRememberedTranspose(api, fail);

  useEffect(() => {
    // quick clicks on − / +: only the answer for the last one is shown
    let current = true;
    // left out, the hub names the remembered key: after a save still on its way
    const read = () => api.sheet(id, { instrument: instrument ?? undefined, transpose: transpose ?? undefined });
    (transpose === null ? transposeSaved(id).then(read) : read()).then((s) => {
      if (current) setSheet(s);
    }, fail);
    return () => {
      current = false;
    };
  }, [api, id, instrument, transpose, fail]);

  if (!sheet) return error ? <p className="error">{error}</p> : <p className="muted">{t("sheets.loading")}</p>;
  const v = sheet.view;
  // the version in use of the song; an older one is still opened by an old link (a research's)
  const current = versions[versions.length - 1];
  const older = versions.length > 1 && !!current && current.id !== id;
  const tabs = versions.length > 1 ? (["sheet", "sources", "versions", "history", "chordpro"] as const) : (["sheet", "sources", "history", "chordpro"] as const);
  const shownInstrument = instrument ?? sheet.instrument;
  const toggleCapo = () =>
    api.sheetUpdate(id, { capo_view: !sheet.capo_view }).then(() => {
      // the stored choice changed; the view is read again with the same instrument and transposition
      api.sheet(id, { instrument: instrument ?? undefined, transpose: transpose ?? undefined }).then(setSheet, fail);
      onChanged();
    }, fail);
  const keepVerses = (sections: number[]) => {
    setError("");
    setKeeping(true);
    // read again after a refusal too: it was made on a version that is no longer the newest
    api.sheetKeepVerses(id, sections, sheet.version).then(onChanged, fail)
      .then(() => api.sheet(id, { instrument: instrument ?? undefined, transpose: transpose ?? undefined }))
      .then(setSheet, fail)
      .finally(() => setKeeping(false));
  };
  const changeTranspose = (n: number) => {
    setTranspose(n);
    saveTranspose(id, n);
  };
  const remove = () => {
    // no question first: the sheet goes to the trash and the library offers the undo
    api.sheetDelete(id).then(() => {
      onDeleted(sheet.title);
      window.location.hash = sheetsHref();
      onChanged();
    }, fail);
  };
  return (
    <article className="sheet" data-testid="sheet">
      <header className="sheet-head">
        <h2 className="sheet-name">{v.title}</h2>
        {v.artist && <div className="sheet-artist">{v.artist}</div>}
        <div className="sheet-facts" data-testid="sheet-facts">
          <span>
            {t("sheets.key")}: <strong>{v.shown_key ?? "?"}</strong>
            {v.key_estimated && <span className="muted"> ({t("sheets.estimated")})</span>}
            <TransposedFrom view={v} />
          </span>
          {v.capo > 0 && (
            <span>
              {t("sheets.capoN", { n: v.capo })}
              {!v.capo_view && <span className="muted"> · {t("sheets.soundingIn", { key: v.key })}</span>}
            </span>
          )}
          {v.capo_view && v.key && <span className="muted">{t("sheets.soundingIn", { key: v.key })}</span>}
          {sheet.version_note && <span className="muted">{sheet.version_note}</span>}
        </div>
        {older && (
          <p className="sheet-older small" data-testid="sheet-older">
            {t("sheets.versionsTab.older")} <a href={sheetsHref(current.id)}>{t("sheets.versionsTab.openInUse")}</a>
          </p>
        )}
        <div className="sheet-controls">
          <button type="button" onClick={onStage} data-testid="sheet-stage-open">
            {t("sheets.stage.open")}
          </button>
          <div className="sheet-switch" role="group" aria-label={t("sheets.instrumentLabel")}>
            {(["guitar", "piano"] as const).map((ins) => (
              <button key={ins} type="button" aria-pressed={shownInstrument === ins} onClick={() => setInstrument(ins)}>
                {t(`sheets.instrument.${ins}`)}
              </button>
            ))}
          </div>
          {shownInstrument === "guitar" && sheet.capo > 0 && (
            <button type="button" onClick={toggleCapo} aria-pressed={sheet.capo_view}>
              {sheet.capo_view ? t("sheets.showSounding") : t("sheets.showCapo")}
            </button>
          )}
          <TransposeControl value={transpose ?? v.transpose} original={v.original_key} onChange={changeTranspose} />
          <button type="button" aria-pressed={collapse} onClick={() => setCollapse(!collapse)}>
            {t("sheets.collapse")}
          </button>
          <button type="button" onClick={() => setPrinting(true)} data-testid="sheet-print-open">
            {t("sheets.print.open")}
          </button>
          {sheet.report_id && (
            <a className="small" href={`#/library/report:${sheet.report_id}`}>
              {t("sheets.research.openReport")}
            </a>
          )}
          <button type="button" className="link-button small" onClick={remove}>
            {t("sheets.delete")}
          </button>
        </div>
        <Flow sheet={sheet} />
        <div className="sheet-tabs" role="tablist" aria-label={t("sheets.tabs")} {...tabList}>
          {tabs.map((k) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>
              {t(`sheets.tab.${k}`, { n: k === "versions" ? versions.length : k === "history" ? sheet.version : sheet.sources })}
            </button>
          ))}
        </div>
      </header>
      {printing && (
        <PrintDialog
          api={api}
          songs={[{ id, title: v.title, artist: v.artist }]}
          view={{ instrument: instrument ?? undefined, transpose: transpose ?? undefined }}
          collapse={collapse}
          onClose={() => setPrinting(false)}
        />
      )}
      {error && <p className="error">{error}</p>}
      {tab === "sheet" && <Checks checks={sheet.checks} choice={sheet.verse_choice} onKeep={keepVerses} busy={keeping} />}
      {tab === "sheet" && <Corrections corrections={sheet.corrections} />}
      {tab === "sheet" && <Body items={collapse ? collapseRepeats(v.sections) : asWritten(v.sections)} />}
      {tab === "sources" && <Sources api={api} sheet={sheet} />}
      {tab === "versions" && <Versions api={api} id={id} versions={versions} />}
      {tab === "history" && (
        <History
          api={api}
          id={id}
          version={sheet.version}
          onRestored={() => {
            api.sheet(id, { instrument: instrument ?? undefined, transpose: transpose ?? undefined }).then(setSheet, fail);
            onChanged();
          }}
        />
      )}
      {tab === "chordpro" && <pre className="sheet-chordpro">{v.chordpro}</pre>}
    </article>
  );
}

function Sources({ api, sheet }: { api: ApiClient; sheet: SheetDetail }) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState<number | null>(null);
  // the comparison with the source it belongs to: a slow answer for another source is not shown
  const [cmp, setCmp] = useState<{ source: number; data: SheetComparison } | null>(null);
  const [error, setError] = useState("");
  const [full, setFull] = useState<number | null>(null);
  useEffect(() => {
    if (open === null) return;
    api.sheetCompare(sheet.id, { source: open }).then(
      (data) => setCmp({ source: open, data }),
      (e) => setError(describeError(toActionError(e), t, i18n)),
    );
  }, [api, sheet.id, open, t, i18n]);
  if (sheet.source_list.length === 0) return <p className="muted">{t("sheets.noSources")}</p>;
  return (
    <div className="sheet-sources">
      <ul>
        {sheet.source_list.map((s, i) => (
          <li key={i} className={open === i ? "is-open" : undefined}>
            <button type="button" className="link-button" onClick={() => setOpen(open === i ? null : i)}>
              {t("sheets.compare")}
            </button>{" "}
            <button type="button" className="link-button" aria-expanded={full === i} onClick={() => setFull(full === i ? null : i)}>
              {t("sheets.fullText")}
            </button>{" "}
            <span>[{i}]</span>{" "}
            {s.url ? (
              <a href={s.url} target="_blank" rel="noreferrer noopener">
                {s.title || s.url}
              </a>
            ) : (
              s.title
            )}
            {s.version && <span className="muted small"> · {s.version}</span>}
            {full === i && (
              <div>
                {!s.complete && <p className="muted small">{t("sheets.cleanedOnly")}</p>}
                <pre className="sheet-chordpro" data-testid="sheet-source-text">{s.text}</pre>
                {s.reference && (
                  <>
                    <p className="muted small">{t("sheets.reference", { artist: s.reference.artist, title: s.reference.title })}</p>
                    <pre className="sheet-chordpro" data-testid="sheet-reference">{s.reference.lyrics}</pre>
                  </>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {error && <p className="error">{error}</p>}
      {open !== null && cmp?.source === open && <Comparison cmp={cmp.data} />}
    </div>
  );
}

/** The versions of the open sheet's song, oldest first, each with when it was made, its key and
 *  its note. Comparing one shows what changed from it to the open sheet. Only to look at: the
 *  version in use is always the newest (#159). */
function Versions({ api, id, versions }: { api: ApiClient; id: string; versions: SheetSummary[] }) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState<string | null>(null);
  // the comparison with the version it belongs to: a slow answer for another one is not shown
  const [cmp, setCmp] = useState<{ other: string; data: SheetComparison } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (open === null) return;
    // the picked version first, the open one second: the differences read "then → now"
    api.sheetCompare(open, { other: id }).then(
      (data) => setCmp({ other: open, data }),
      (e) => setError(describeError(toActionError(e), t, i18n)),
    );
  }, [api, id, open, t, i18n]);
  const when = (s: SheetSummary) => {
    const at = s.created_at ?? s.updated_at;
    return at ? new Date(at).toLocaleString(i18n.language, { dateStyle: "medium", timeStyle: "short" }) : "";
  };
  const inUseId = versions[versions.length - 1]?.id;
  return (
    <div className="sheet-sources sheet-versions" data-testid="sheet-versions">
      <p className="muted small">{t("sheets.versionsTab.hint")}</p>
      <ul>
        {versions.map((s) => (
          <li key={s.id} className={open === s.id ? "is-open" : undefined}>
            {s.id === id ? (
              <span className="sheets-badge">{t("sheets.versionsTab.open")}</span>
            ) : (
              <button type="button" className="link-button" onClick={() => {
                  setError("");
                  setOpen(open === s.id ? null : s.id);
                }}
                aria-expanded={open === s.id}
              >
                {t("sheets.compare")}
              </button>
            )}{" "}
            <span className="sheet-version-when">{when(s)}</span>
            {s.key && <span className="muted small"> · {[s.key, s.capo ? t("sheets.capoN", { n: s.capo }) : ""].filter(Boolean).join(" · ")}</span>}
            {s.version_note && <span className="muted small"> · {s.version_note}</span>}
            {s.id === inUseId && (
              <>
                {" "}
                <span className="sheets-badge">{t("sheets.versionsTab.inUse")}</span>
              </>
            )}
          </li>
        ))}
      </ul>
      {error && <p className="error">{error}</p>}
      {open !== null && cmp?.other === open && (
        <>
          <p className="small">{t("sheets.versionsTab.from", { when: when(versions.find((s) => s.id === open) ?? versions[0]!) })}</p>
          <Comparison cmp={cmp.data} />
        </>
      )}
    </div>
  );
}

function Comparison({ cmp }: { cmp: SheetComparison }) {
  const { t } = useTranslation();
  const groups = useMemo(() => {
    const out = new Map<string, SheetComparison["differences"]>();
    for (const d of cmp.differences) out.set(d.kind, [...(out.get(d.kind) ?? []), d]);
    return [...out.entries()];
  }, [cmp]);
  return (
    <div className="sheet-compare" data-testid="sheet-compare">
      <p className="small">
        {t("sheets.similarity", {
          chords: Math.round(cmp.chords_similarity * 100),
          lyrics: Math.round(cmp.lyrics_similarity * 100),
        })}
        {cmp.shift !== 0 && <> · {t("sheets.shifted", { n: cmp.shift > 0 ? `+${cmp.shift}` : cmp.shift })}</>}
      </p>
      {groups.length === 0 && <p>{t("sheets.noDifference")}</p>}
      {groups.map(([kind, diffs]) => (
        <section key={kind} className={`sheet-diff sheet-diff-${kind}`}>
          <h4>
            {t(`sheets.diff.${kind}`, { defaultValue: kind })} ({diffs.length})
          </h4>
          <table>
            <tbody>
              {diffs.map((d, i) => (
                <tr key={i}>
                  <td className="muted small">{d.where}</td>
                  <td>
                    <code>{d.a || "–"}</code>
                  </td>
                  <td>→</td>
                  <td>
                    <code>{d.b || "–"}</code>
                  </td>
                  <td className="muted small">{d.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </div>
  );
}
