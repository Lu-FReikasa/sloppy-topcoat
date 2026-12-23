import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { Dialog } from "../components/Dialog";
import { describeError, toActionError } from "../errors";
import { sheetsHref } from "../route";
import type { Setlist, SheetResearchJob, SheetSummary, TrashedSheet } from "./types";
import { SORT_MODES, type SortMode, visibleGroups } from "./fit";
import { groupSheets, inUse, type SheetGroup, songOf } from "./group";
import { PrintDialog, type PrintSong } from "./PrintSheets";
import { setlistGroups } from "./setlist";
import { Setlists } from "./Setlists";
import { usePoll } from "../data/usePoll";
import { COLLAPSE_KEY, keepForSession, remember, remembered, session, SIDE_KEY, SORT_KEY, STAGE_KEY } from "./storage";
import { typing } from "../typing";
import { inFront, shellPopupOpen } from "./pageKeys";
import { SheetTable } from "./SheetTable";
import { Jobs, PasteForm, ResearchForm } from "./NewSheet";
import { OpenSheet } from "./OpenSheet";
import { ProposedSheet } from "./ProposedSheet";
import { Stage } from "./Stage";
import { type Deleted, lastDeleted, setLastDeleted, TrashDialog } from "./Trash";
import "./sheets.css";

export { artistsOf, groupSheets } from "./group";

interface Props {
  api: ApiClient;
  /** The id of the open sheet. */
  id?: string;
  /** `history`: it opens at its history. */
  tab?: string;
  /** A proposed change of that sheet, shown in it instead of the sheet as it is. */
  proposal?: string;
}

const POLL_MS = 3000;
/** Sheets: the person's chord sheets, a new research (the profile "sheets") and the open sheet as
 *  its instrument shows it. The view (instrument, capo, transposition) changes nothing stored
 *  except "capo shapes on/off", which the sheet keeps.
 *
 *  Two views (#148): with no sheet open, the library fills the page (search first, then sort and
 *  artist, then the songs as a table, the setlists beside it). An open sheet takes the whole width;
 *  only a song opened from a setlist keeps that setlist beside it as a narrow side list. */
export function SheetsPage({ api, id, tab, proposal }: Props) {
  const { t, i18n } = useTranslation();
  const [list, setList] = useState<SheetSummary[] | null>(null);
  const [jobs, setJobs] = useState<SheetResearchJob[]>([]);
  const [error, setError] = useState("");
  const [trash, setTrash] = useState<TrashedSheet[]>([]);
  const [showTrash, setShowTrash] = useState(false);
  // the sheet just deleted, with its undo in the library
  const [deleted, setDeletedState] = useState(lastDeleted);
  const setDeleted = (d: Deleted | null) => {
    setLastDeleted(d);
    setDeletedState(d);
  };
  const [loads, setLoads] = useState(0);
  const reload = useCallback(() => setLoads((n) => n + 1), []);
  const fail = useCallback((e: unknown) => setError(describeError(toActionError(e), t, i18n)), [t, i18n]);
  const [query, setQuery] = useState("");
  const [artist, setArtist] = useState("");
  const [adding, setAdding] = useState(false);
  const [sort, setSortState] = useState<SortMode>(() => {
    const r = remembered(SORT_KEY) as SortMode | null;
    return r && SORT_MODES.includes(r) ? r : "title";
  });
  const setSort = (m: SortMode) => {
    setSortState(m);
    remember(SORT_KEY, m);
  };
  // the stage mode survives paging: a new address may mount this page afresh
  const [stage, setStageState] = useState(() => session(STAGE_KEY) === "1");
  const setStage = useCallback((on: boolean) => {
    setStageState(on);
    keepForSession(STAGE_KEY, on);
  }, []);
  // the setlist beside the open sheet: on when the song was opened from a setlist (or the person
  // asked for it), off when it was opened from the library. Kept per tab, like the stage mode.
  const [side, setSideState] = useState(() => session(SIDE_KEY) === "1");
  const setSide = useCallback((on: boolean) => {
    setSideState(on);
    keepForSession(SIDE_KEY, on);
  }, []);
  // the songs offered for printing: the shown list or a setlist (null: no print dialog)
  const [printSongs, setPrintSongs] = useState<PrintSong[] | null>(null);
  // a setlist played on the stage: its songs page instead of the list, from the song at `at`.
  // The address stays as it is (paging happens inside the stage), so the page is not remounted.
  const [playing, setPlaying] = useState<{ setlist: Setlist; at: number } | null>(null);
  const exitStage = useCallback(() => {
    setStage(false);
    setPlaying(null);
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => undefined);
  }, [setStage]);
  const groups = useMemo(() => visibleGroups(list ?? [], query, artist, sort), [list, query, artist, sort]);
  // the versions of the open sheet's song, oldest first (empty until the list is there)
  const versions = useMemo(() => (id && list ? (songOf(groupSheets(list), id)?.versions ?? []) : []), [id, list]);
  const playGroups = useMemo(() => (playing ? setlistGroups(playing.setlist.items, list ?? []) : null), [playing, list]);
  const play = (setlist: Setlist, from: number) => {
    const songs = setlistGroups(setlist.items, list ?? []);
    const at = Math.max(0, songs.findIndex((g) => Number(g.key) >= from));
    if (!songs[at]) return;
    setPlaying({ setlist, at });
    // not kept for the session: the setlist being played is not either, so a page mounted afresh
    // (the window minimised and restored) shows the library and the next song opens normally
    setStageState(true);
  };

  useEffect(() => {
    api.sheets().then((r) => setList(r.sheets), fail);
    api.sheetTrash().then((r) => setTrash(r.sheets), () => setTrash([]));
    api.sheetResearchJobs().then((r) => setJobs(r.jobs), () => setJobs([]));
  }, [api, fail, loads]);

  // while a research runs, its progress is read every few seconds; a finished one refreshes the list
  const running = jobs.some((j) => j.status === "running");
  const followJobs = useCallback(() => {
    api.sheetResearchJobs().then((r) => {
      setJobs(r.jobs);
      if (!r.jobs.some((j) => j.status === "running")) reload();
    }, () => undefined);
  }, [api, reload]);
  usePoll(followJobs, POLL_MS, running);

  // keys of the normal view: Esc goes back to the library; "/" or Ctrl+F finds the search
  const shell = useRef<HTMLElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const inStage = stage && ((!!id && !proposal) || !!playing);
  useEffect(() => {
    if (inStage) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || !inFront(shell.current)) return;
      const find = (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey) || ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "f");
      if (id && e.key === "Escape" && !typing(e) && !shellPopupOpen(shell.current)) {
        e.preventDefault();
        window.location.hash = sheetsHref();
      } else if (!id && find && (e.key !== "/" || !typing(e)) && search.current) {
        e.preventDefault();
        search.current.focus();
        search.current.select();
      }
    };
    // capture: before the desktop shell's own Esc (minimise the window), which then leaves it
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [id, inStage]);

  const first = playing && playGroups?.[playing.at]?.versions[0];
  if (stage && playing && playGroups && first)
    return (
      <Stage
        key={`setlist:${playing.setlist.id}:${playing.at}`}
        api={api}
        id={first.id}
        from={id}
        groups={playGroups}
        at={playing.at}
        setlistName={playing.setlist.name}
        onExit={exitStage}
      />
    );
  if (stage && id && !proposal) return <Stage api={api} id={id} groups={groups} onExit={exitStage} />;
  const undo = (d: Deleted) => {
    setError("");
    api.sheetUndelete(d.id).then(() => {
      setDeleted(null);
      reload();
    }, fail);
  };
  // taken back or deleted for good in the trash dialog: there is nothing left to undo
  const undoable = deleted && trash.some((s) => s.id === deleted.id) ? deleted : null;
  const setlists = list && list.length > 0 && (
    <Setlists
      api={api}
      list={list}
      openId={id}
      onOpen={() => setSide(true)}
      onPlay={play}
      onPrint={(s) => setPrintSongs(setlistSongs(s, list))}
      onError={fail}
    />
  );
  return (
    <section ref={shell} className="sheets-shell" data-testid="sheets">
      {id ? (
        <div className={`sheets-open${side ? " has-side" : ""}`}>
          <div className="sheets-bar">
            <a className="sheets-back" href={sheetsHref()} data-testid="sheets-back" aria-keyshortcuts="Escape">
              ← {t("sheets.back")}
            </a>
            {list && list.length > 0 && (
              <button type="button" className="sheets-side-toggle" aria-pressed={side} onClick={() => setSide(!side)}>
                {t("sheets.setlists.side")}
              </button>
            )}
          </div>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <div className="sheets-open-body">
            {side && setlists && (
              <aside className="sheets-side" aria-label={t("sheets.setlists.title")}>
                {setlists}
              </aside>
            )}
            {proposal ? (
              <ProposedSheet key={proposal} api={api} proposal={proposal} onChanged={reload} />
            ) : (
              <OpenSheet
                key={`${id}:${tab ?? ""}`}
                api={api}
                id={id}
                at={tab === "history" ? "history" : "sheet"}
                versions={versions}
                onChanged={reload}
                onDeleted={(title) => setDeleted({ id, title })}
                onStage={() => setStage(true)}
              />
            )}
          </div>
        </div>
      ) : (
        <div className="sheets-library" aria-label={t("sheets.list")} role="region">
          <header className="sheets-head">
            <h1 className="sheets-title">{t("sheets.title")}</h1>
            <button
              type="button"
              onClick={() => {
                setError("");
                setAdding(true);
              }}
              data-testid="sheets-new"
            >
              {t("sheets.new.open")}
            </button>
          </header>
          {error && !adding && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          {undoable && (
            <p className="sheets-undo" role="status" data-testid="sheets-undo">
              <span>{t("sheets.trash.moved", { title: undoable.title })}</span>
              <button type="button" onClick={() => undo(undoable)}>
                {t("sheets.trash.undo")}
              </button>
            </p>
          )}
          {/* a finished research shows as its sheet in the list; only running and failed ones here */}
          {jobs.some((j) => j.status !== "done") && <Jobs jobs={jobs.filter((j) => j.status !== "done")} />}
          {list !== null && list.length === 0 && <p className="muted">{t("sheets.empty")}</p>}
          {list && list.length > 0 && (
            <div className="sheets-library-body">
              {/* the print link stays with the table: on a phone the setlists stand below it */}
              <div className="sheets-library-main">
                <SheetTable
                  list={list}
                  groups={groups}
                  search={search}
                  onOpen={() => setSide(false)}
                  filter={{ query, setQuery, artist, setArtist, sort, setSort }}
                />
                {groups.length > 0 && (
                  <button type="button" className="link-button small" onClick={() => setPrintSongs(songsOf(groups))} data-testid="sheets-print-list">
                    {t("sheets.print.list")}
                  </button>
                )}
              </div>
              <aside className="sheets-library-side">{setlists}</aside>
            </div>
          )}
          {trash.length > 0 && (
            <button type="button" className="link-button small sheets-trash-open" onClick={() => setShowTrash(true)} data-testid="sheets-trash-open">
              {t("sheets.trash.open", { n: trash.length })}
            </button>
          )}
        </div>
      )}
      {showTrash && <TrashDialog api={api} sheets={trash} onChanged={reload} onClose={() => setShowTrash(false)} />}
      {printSongs && (
        <PrintDialog
          api={api}
          songs={printSongs}
          collapse={remembered(COLLAPSE_KEY) !== "0"}
          onClose={() => setPrintSongs(null)}
        />
      )}
      {adding && (
        <Dialog title={t("sheets.new.title")} onClose={() => setAdding(false)}>
          <div className="sheets-new">
            {/* a refused research or paste shows here: the library's own line is behind the dialog */}
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <ResearchForm
              api={api}
              onStarted={() => {
                setAdding(false);
                reload();
              }}
              onError={fail}
            />
            <PasteForm api={api} onSaved={() => setAdding(false)} onError={fail} />
            <div className="dialog-actions">
              <button type="button" className="link-button" onClick={() => setAdding(false)}>
                {t("sheets.close")}
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </section>
  );
}

/** The songs to print, in the given order: the version in use of each (a setlist's songs hold
 *  only the sheet it plays). A song's key tells apart a sheet that is in a setlist twice. */
function songsOf(groups: SheetGroup[]): PrintSong[] {
  return groups.flatMap((g) => {
    const s = inUse(g);
    return s ? [{ key: g.key, id: s.id, title: g.title, artist: g.artist }] : [];
  });
}

/** A setlist's songs to print, in its order; sheets deleted meanwhile are left out. */
function setlistSongs(setlist: Setlist, list: SheetSummary[]): PrintSong[] {
  return songsOf(setlistGroups(setlist.items, list));
}
