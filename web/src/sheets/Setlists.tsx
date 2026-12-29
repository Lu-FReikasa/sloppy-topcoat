import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Dialog } from "../components/Dialog";
import type { ApiClient } from "../api/client";
import { sheetsHref } from "../route";
import { markDirections } from "../shell/directionMarks";
import { typing } from "../typing";
import { groupSheets, inUse, matchesSearch } from "./group";
import { inFront, shellPopupOpen } from "./pageKeys";
import { canReorder, moveItem, resolveSetlist, SETLIST_VIEWS, viewOrder, type SetlistView } from "./setlist";
import type { Setlist, SetlistItem, SheetSummary } from "./types";

const SETLIST_KEY = "topcoat.sheets.setlist";
// the view chosen per setlist (setlist order, by title, by artist): { [setlist id]: view }
const VIEW_KEY = "topcoat.sheets.setlistView";

function views(): Record<string, SetlistView> {
  try {
    const v: unknown = JSON.parse(window.localStorage.getItem(VIEW_KEY) ?? "{}");
    return v && typeof v === "object" ? (v as Record<string, SetlistView>) : {};
  } catch {
    return {};
  }
}

function rememberedView(id: string): SetlistView {
  const v = views()[id];
  return v && SETLIST_VIEWS.includes(v) ? v : "setlist";
}

function rememberView(id: string, view: SetlistView) {
  try {
    const all = views();
    if (view === "setlist") delete all[id];
    else all[id] = view;
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(all));
  } catch {
    /* not remembered; the view still holds for this page */
  }
}

// a deleted setlist's chosen view goes with it (#598)
function forgetView(id: string) {
  try {
    const all = views();
    if (!(id in all)) return;
    delete all[id];
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(all));
  } catch {
    /* nothing stored, or storage refused: nothing to forget */
  }
}

function rememberedSetlist(): string {
  try {
    return window.localStorage.getItem(SETLIST_KEY) ?? "";
  } catch {
    return "";
  }
}

function rememberSetlist(id: string) {
  try {
    window.localStorage.setItem(SETLIST_KEY, id);
  } catch {
    /* not remembered; the choice still holds for this page */
  }
}

interface Props {
  api: ApiClient;
  list: SheetSummary[];
  /** The open sheet, which "add" puts into the setlist. */
  openId?: string;
  /** A song of the setlist is opened in the normal view (the setlist then stays beside it). */
  onOpen: () => void;
  /** Play the setlist on the stage, from the item at this index. */
  onPlay: (setlist: Setlist, from: number) => void;
  /** Print the setlist or save it as a PDF, in its order. */
  onPrint: (setlist: Setlist) => void;
  onError: (e: unknown) => void;
  /** The library's song list. With it, this is the library's body: the setlists are a choice beside
   *  the list, and a chosen one takes the list's place. Without it, the narrow list beside a sheet. */
  library?: ReactNode;
  /** The library's search field ("/" finds it): the chosen setlist's search takes it over. */
  search?: React.RefObject<HTMLInputElement | null>;
}

/** The person's setlists: pick one, create, rename, delete; add the open song (each item plays
 *  the version in use of its song, #159), reorder by drag or Alt+↑/↓, open a song (the setlist then stays
 *  beside it), play it on the stage from the start or from a song, print it. Every change
 *  is saved at once; a refused one reloads the setlists from the hub. A setlist can also be looked
 *  at sorted by title or artist and searched (#149): only the view changes, each row keeps its
 *  position number, reordering works only in setlist order, and the stage and print go in setlist order. */
export function Setlists({ api, list, openId, onOpen, onPlay, onPrint, onError, library, search }: Props) {
  const { t } = useTranslation();
  const [setlists, setSetlists] = useState<Setlist[] | null>(null);
  const [selected, setSelectedState] = useState(rememberedSetlist);
  const [creating, setCreating] = useState(false);
  const [loads, setLoads] = useState(0);
  const reload = useCallback(() => setLoads((n) => n + 1), []);
  const setSelected = (id: string) => {
    setSelectedState(id);
    rememberSetlist(id);
  };

  // changes go to the hub one after the other: each one sends the whole order, so two quick moves
  // must not overtake each other on the way
  const sending = useRef<Promise<void>>(Promise.resolve());

  // read again with the sheets: deleting, taking back or adding one moves setlist items on the hub.
  // Only once the changes on their way have landed, or the answer would show an order that a later
  // change is still about to replace
  useEffect(() => {
    let live = true;
    const load = async () => {
      let last: Promise<void>;
      let got: Setlist[];
      do {
        last = sending.current;
        await last;
        got = await api.setlists().then((r) => r.setlists, () => []);
      } while (live && last !== sending.current);
      if (live) setSetlists(got);
    };
    void load();
    return () => {
      live = false;
    };
  }, [api, loads, list]);

  const current = setlists?.find((s) => s.id === selected) ?? null;
  const replace = (s: Setlist) => setSetlists((all) => (all ?? []).map((x) => (x.id === s.id ? s : x)));
  const failed = (e: unknown) => {
    onError(e);
    reload();
  };

  /** Answers whether the hub took the change. */
  const change = (s: Setlist, patch: { name?: string; items?: SetlistItem[] }): Promise<boolean> => {
    replace({ ...s, ...patch });
    const before = sending.current;
    const send = async (): Promise<boolean> => {
      await before;
      try {
        await api.setlistUpdate(s.id, patch);
        return true;
      } catch (e) {
        failed(e);
        return false;
      }
    };
    const sent = send();
    sending.current = sent.then(() => undefined);
    return sent;
  };
  const remove = async (s: Setlist) => {
    if (!window.confirm(markDirections(t("sheets.setlists.deleteConfirm", { name: s.name })))) return;
    try {
      await api.setlistDelete(s.id);
      forgetView(s.id);
      setSetlists((all) => (all ?? []).filter((x) => x.id !== s.id));
      setFocusAsk((n) => n + 1);
      setSelected("");
    } catch (e) {
      failed(e);
    }
  };

  const create = async (name: string) => {
    try {
      const s = await api.setlistCreate({ name });
      setSetlists((all) => [s, ...(all ?? [])]);
      setFocusAsk((n) => n + 1);
      setSelected(s.id);
      setCreating(false);
    } catch (e) {
      onError(e);
    }
  };

  const root = useRef<HTMLElement>(null);
  // the control that was used goes with the view it led out of: the focus moves on to the choice
  const [focusAsk, setFocusAsk] = useState(0);
  const backToAll = useCallback(() => {
    setFocusAsk((n) => n + 1);
    setSelectedState("");
    rememberSetlist("");
  }, []);
  useEffect(() => {
    if (focusAsk) root.current?.querySelector<HTMLElement>('.setlist-picker [aria-pressed="true"]')?.focus();
  }, [focusAsk]);

  // in the library Esc leads from a setlist back to all songs (a field or a dialog keeps its Esc).
  // The desktop client gives its overlay's Esc to the page only inside data-esc-first; the form for
  // a new setlist is outside of it, so what is typed there stays
  const wide = library !== undefined;
  const chosen = current !== null;
  const escFirst = chosen ? "focus" : undefined;
  useEffect(() => {
    if (!wide || !chosen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || typing(e) || !inFront(root.current) || shellPopupOpen(root.current)) return;
      e.preventDefault();
      backToAll();
    };
    // capture: before the desktop shell's own Esc (minimise the window)
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [wide, chosen, backToAll]);

  // the chosen setlist's place: it holds the focus when nothing in it does, so Esc still leads back
  // (and does not hide the desktop overlay). Opened or back from the stage, it takes a free focus only
  const place = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (wide && chosen && document.activeElement === document.body && inFront(root.current)) place.current?.focus({ preventScroll: true });
  }, [wide, chosen]);

  const editor = current && (
    <SetlistEditor
      key={current.id}
      setlist={current}
      list={list}
      openId={openId}
      wide={wide}
      place={place}
      search={search}
      onChange={(patch) => change(current, patch)}
      onDelete={() => void remove(current)}
      onLeave={backToAll}
      onOpen={onOpen}
      onPlay={(from) => onPlay(current, from)}
      onPrint={() => onPrint(current)}
    />
  );
  const newForm = creating && <NewSetlist onCancel={() => setCreating(false)} onCreate={(name) => void create(name)} />;
  const newButton = !creating && (
    <button type="button" onClick={() => setCreating(true)}>
      {t("sheets.setlists.new")}
    </button>
  );

  if (wide) {
    // a remembered setlist not read yet: nothing rather than the song list flashing up
    const loading = setlists === null && selected !== "";
    return (
      <section ref={root} className="sheets-setlists sheets-library-body" aria-label={t("sheets.setlists.title")} data-testid="setlists">
        <aside className="sheets-library-side">
          <h2>{t("sheets.setlists.title")}</h2>
          <ul className="setlist-picker" data-esc-first={escFirst}>
            <li>
              <button type="button" aria-pressed={!current} onClick={() => setSelected("")}>
                {t("sheets.setlists.all")} <span className="muted">({groupSheets(list).length})</span>
              </button>
            </li>
            {(setlists ?? []).map((s) => (
              <li key={s.id}>
                <button type="button" aria-pressed={current?.id === s.id} onClick={() => setSelected(s.id)}>
                  {s.name} <span className="muted">({s.items.length})</span>
                </button>
              </li>
            ))}
          </ul>
          {newButton}
          {newForm}
        </aside>
        <div ref={place} className="sheets-library-main" tabIndex={chosen ? -1 : undefined} data-esc-first={escFirst}>
          {loading ? null : (editor ?? library)}
        </div>
      </section>
    );
  }

  return (
    <section ref={root} className="sheets-setlists" aria-label={t("sheets.setlists.title")} data-testid="setlists">
      <h2>{t("sheets.setlists.title")}</h2>
      <div className="sheets-row">
        <select value={current ? current.id : ""} onChange={(e) => setSelected(e.target.value)} aria-label={t("sheets.setlists.choose")}>
          <option value="">{t("sheets.setlists.choose")}</option>
          {(setlists ?? []).map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        {newButton}
      </div>
      {newForm}
      {editor}
    </section>
  );
}

function NewSetlist({ onCreate, onCancel }: { onCreate: (name: string) => void; onCancel: () => void }) {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (name.trim()) onCreate(name.trim());
  };
  return (
    <form className="sheets-form" onSubmit={submit} aria-label={t("sheets.setlists.new")}>
      <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("sheets.setlists.name")} aria-label={t("sheets.setlists.name")} maxLength={200} autoFocus />
      <div className="sheets-row">
        <button type="submit" disabled={!name.trim()}>
          {t("sheets.setlists.create")}
        </button>
        <button type="button" className="link-button" onClick={onCancel}>
          {t("sheets.cancel")}
        </button>
      </div>
    </form>
  );
}

function SetlistEditor({
  setlist,
  list,
  openId,
  wide,
  place,
  search,
  onChange,
  onDelete,
  onLeave,
  onOpen,
  onPlay,
  onPrint,
}: {
  setlist: Setlist;
  list: SheetSummary[];
  openId?: string;
  /** In the library's main column: a table of the songs, renaming by button, adding from here. */
  wide: boolean;
  /** What takes the focus in the library when the control that had it is gone. */
  place: React.RefObject<HTMLElement | null>;
  search?: React.RefObject<HTMLInputElement | null>;
  onChange: (patch: { name?: string; items?: SetlistItem[] }) => Promise<boolean>;
  onDelete: () => void;
  /** Back to all songs (in the library). */
  onLeave: () => void;
  onOpen: () => void;
  onPlay: (from: number) => void;
  onPrint: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(setlist.name);
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const focusAt = useRef<{ row: number; byKey?: boolean } | null>(null);
  const rows = useRef<(HTMLLIElement | null)[]>([]);
  const entries = useMemo(() => resolveSetlist(setlist.items, list), [setlist.items, list]);
  const items = setlist.items;
  const [view, setViewState] = useState<SetlistView>(() => rememberedView(setlist.id));
  const setView = (v: SetlistView) => {
    setViewState(v);
    rememberView(setlist.id, v);
  };
  const [query, setQuery] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [picking, setPicking] = useState(false);
  const shown = useMemo(() => viewOrder(entries, view, query), [entries, view, query]);
  const reorder = canReorder(view, query);

  // a moved row keeps the focus, so it can be moved again; a removed one leaves it to the next
  useEffect(() => {
    if (focusAt.current === null) return;
    const { row: at, byKey } = focusAt.current;
    const row = rows.current[at];
    focusAt.current = null;
    // after a click nothing scrolls: the next click must meet the row that is under the pointer
    if (row) row.focus({ preventScroll: !byKey });
    else if (wide) place.current?.focus({ preventScroll: true });
  }, [items, wide, place]);

  // a name the hub refused, offered again by the next "Rename"
  const refused = useRef("");
  const rename = () => {
    setRenaming(false);
    refused.current = "";
    const n = name.trim();
    if (n && n !== setlist.name)
      void onChange({ name: n }).then((ok) => {
        if (!ok) refused.current = n;
      });
    else setName(setlist.name);
  };
  // the name field goes on Enter and Esc: the focus returns to the button that opened it
  const renameButton = useRef<HTMLButtonElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const byKey = useRef(false);
  useEffect(() => {
    if (renaming || !byKey.current) return;
    byKey.current = false;
    renameButton.current?.focus();
  }, [renaming]);
  const move = (from: number, to: number, byKey = false) => {
    if (!reorder) return;
    const next = moveItem(items, from, to);
    if (next === items) return;
    void onChange({ items: next });
    focusAt.current = { row: Math.max(0, Math.min(items.length - 1, to)), byKey };
  };
  const drop = (i: number) => {
    void onChange({ items: items.filter((_, k) => k !== i) });
    focusAt.current = { row: Math.min(i, items.length - 2) };
  };

  const open = openId ? list.find((s) => s.id === openId) : undefined;
  const playable = entries.some((e) => e.sheet);

  // a new item plays the version in use of its song; newest: true keeps the stored item honest for
  // a hub or an older page that still reads it
  const add = (sheetId: string) => void onChange({ items: [...items, { sheet_id: sheetId, newest: true }] });
  const nameField = (
    <input
      value={name}
      onChange={(e) => setName(e.target.value)}
      onBlur={rename}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          // the key's own click would go to the button that takes the focus, and open the field again
          if (wide) e.preventDefault();
          byKey.current = wide;
          rename();
        } else if (e.key === "Escape" && wide) {
          e.preventDefault();
          byKey.current = true;
          refused.current = "";
          setName(setlist.name);
          setRenaming(false);
        }
      }}
      aria-label={t("sheets.setlists.name")}
      maxLength={200}
      autoFocus={wide}
    />
  );
  const closePicking = () => {
    setPicking(false);
    addButton.current?.focus();
  };
  const keyOf = (s: SheetSummary) => [s.key, s.capo ? t("sheets.capoN", { n: s.capo }) : ""].filter(Boolean).join(" · ");

  return (
    <div className={`setlist${wide ? " setlist-wide" : ""}`}>
      {wide ? (
        <div className="setlist-head">
          {renaming ? nameField : <h2>{setlist.name}</h2>}
        </div>
      ) : (
        <div className="sheets-row">{nameField}</div>
      )}
      <div className="sheets-row">
        <button type="button" onClick={() => onPlay(0)} disabled={!playable} data-testid="setlist-play">
          {t("sheets.setlists.play")}
        </button>
        <button type="button" onClick={onPrint} disabled={!playable} data-testid="setlist-print">
          {t("sheets.setlists.print")}
        </button>
        {wide && (
          <>
            <button ref={addButton} type="button" onClick={() => setPicking(true)} data-testid="setlist-add-songs">
              {t("sheets.setlists.addSongs")}
            </button>
            <button
              ref={renameButton}
              type="button"
              className="link-button small"
              onClick={() => {
                setName(refused.current || setlist.name);
                setRenaming(true);
              }}
            >
              {t("sheets.setlists.rename")}
            </button>
          </>
        )}
        <button type="button" className="link-button small" onClick={onDelete}>
          {t("sheets.setlists.delete")}
        </button>
      </div>
      {items.length === 0 ? (
        <p className="muted small">{t("sheets.setlists.empty")}</p>
      ) : (
        <>
          <div
            className="sheets-row setlist-view"
            onKeyDown={(e) => {
              // Esc empties the search first, then leads back like everywhere else in the setlist
              if (!wide || e.key !== "Escape") return;
              e.preventDefault();
              if (query) setQuery("");
              else onLeave();
            }}
          >
            <input
              ref={search}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("sheets.setlists.search")}
              aria-label={t("sheets.setlists.search")}
              data-testid="setlist-search"
            />
            <select value={view} onChange={(e) => setView(e.target.value as SetlistView)} aria-label={t("sheets.setlists.view")} data-testid="setlist-view">
              {SETLIST_VIEWS.map((v) => (
                <option key={v} value={v}>
                  {t(`sheets.setlists.views.${v}`)}
                </option>
              ))}
            </select>
          </div>
          <p className="muted small">{reorder ? t("sheets.setlists.keys") : t("sheets.setlists.sortedHint")}</p>
          {shown.length === 0 && <p className="muted small">{t("sheets.setlists.noMatch")}</p>}
          {wide && shown.length > 0 && (
            <div className="setlist-item setlist-columns" aria-hidden="true">
              <span className="setlist-n">#</span>
              <span>{t("sheets.paste.songTitle")}</span>
              <span className="setlist-col-artist">{t("sheets.filter.artist")}</span>
              <span className="setlist-col-key">{t("sheets.key")}</span>
              <span />
            </div>
          )}
          <ol className="setlist-items" data-testid="setlist-items">
            {shown.map((i) => {
              const e = entries[i]!;
              return (
              <li
                key={`${i}-${e.item.sheet_id}`}
                ref={(el) => {
                  rows.current[i] = el;
                }}
                className={`setlist-item${dragFrom === i ? " is-dragged" : ""}${reorder ? "" : " is-fixed"}`}
                tabIndex={0}
                draggable={reorder}
                aria-label={e.sheet ? e.sheet.title : t("sheets.setlists.missing")}
                onDragStart={(ev) => {
                  if (!reorder) return;
                  setDragFrom(i);
                  ev.dataTransfer.setData("text/plain", String(i));
                }}
                onDragOver={(ev) => ev.preventDefault()}
                onDrop={(ev) => {
                  ev.preventDefault();
                  const from = dragFrom ?? Number(ev.dataTransfer.getData("text/plain"));
                  setDragFrom(null);
                  if (Number.isInteger(from)) move(from, i);
                }}
                onDragEnd={() => setDragFrom(null)}
                onKeyDown={(ev) => {
                  if (ev.target !== ev.currentTarget || !ev.altKey) return;
                  if (ev.key === "ArrowUp") move(i, i - 1, true);
                  else if (ev.key === "ArrowDown") move(i, i + 1, true);
                  else return;
                  ev.preventDefault();
                }}
              >
                <span className="setlist-n">{i + 1}</span>
                <span className="setlist-song">
                  {e.sheet ? (
                    <a className="setlist-title" href={sheetsHref(e.sheet.id)} onClick={onOpen} aria-current={e.sheet.id === openId ? "page" : undefined}>
                      {e.sheet.title}
                    </a>
                  ) : (
                    <span className="muted">{t("sheets.setlists.missing")}</span>
                  )}
                  {!wide && view === "artist" && e.sheet?.artist && <span className="muted small setlist-artist">{e.sheet.artist}</span>}
                </span>
                {wide && (
                  <>
                    <span className="setlist-col-artist">{e.sheet?.artist}</span>
                    <span className="setlist-col-key">{e.sheet ? keyOf(e.sheet) : ""}</span>
                  </>
                )}
                <span className="setlist-tools">
                  <button type="button" onClick={() => onPlay(i)} disabled={!e.sheet} aria-label={t("sheets.setlists.playFrom")} title={t("sheets.setlists.playFrom")}>
                    ▶
                  </button>
                  {reorder && (
                    <>
                      <button type="button" onClick={() => move(i, i - 1)} disabled={i === 0} className="setlist-edit" aria-label={t("sheets.setlists.up")} title={t("sheets.setlists.up")}>
                        ↑
                      </button>
                      <button type="button" onClick={() => move(i, i + 1)} disabled={i === items.length - 1} className="setlist-edit" aria-label={t("sheets.setlists.down")} title={t("sheets.setlists.down")}>
                        ↓
                      </button>
                    </>
                  )}
                  <button type="button" onClick={() => drop(i)} className="setlist-edit" aria-label={t("sheets.setlists.remove")} title={t("sheets.setlists.remove")}>
                    ×
                  </button>
                </span>
              </li>
              );
            })}
          </ol>
        </>
      )}
      {!wide &&
        (open ? (
          <div className="sheets-form setlist-add">
            <button type="button" onClick={() => add(open.id)} data-testid="setlist-add">
              {t("sheets.setlists.add", { title: open.title })}
            </button>
          </div>
        ) : (
          <p className="muted small">{t("sheets.setlists.addHint")}</p>
        ))}
      {picking && <AddSongs list={list} items={items} onAdd={add} onClose={closePicking} />}
    </div>
  );
}

/** The songs of the library, to put into the setlist one after the other. */
function AddSongs({ list, items, onAdd, onClose }: { list: SheetSummary[]; items: SetlistItem[]; onAdd: (sheetId: string) => void; onClose: () => void }) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const groups = useMemo(() => groupSheets(list), [list]);
  const found = groups.filter((g) => matchesSearch(g.title, g.artist, query));
  const inSetlist = new Set(items.map((i) => i.sheet_id));
  return (
    <Dialog title={t("sheets.setlists.addSongs")} onClose={onClose}>
      <div className="setlist-picking">
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("sheets.filter.search")} aria-label={t("sheets.filter.search")} autoFocus />
        <ul>
          {found.map((g) => (
            <li key={g.key}>
              <span>
                {g.title}
                {g.artist && <span className="muted small"> · {g.artist}</span>}
                {g.versions.some((v) => inSetlist.has(v.id)) && <span className="muted small"> · {t("sheets.setlists.contained")}</span>}
              </span>
              <button type="button" onClick={() => onAdd(inUse(g)!.id)} aria-label={t("sheets.setlists.add", { title: g.title })}>
                +
              </button>
            </li>
          ))}
        </ul>
        {found.length === 0 && <p className="muted small">{t("sheets.filter.none")}</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>
            {t("sheets.close")}
          </button>
        </div>
      </div>
    </Dialog>
  );
}
