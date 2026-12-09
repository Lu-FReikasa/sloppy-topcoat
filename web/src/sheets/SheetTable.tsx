import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { sheetsHref } from "../route";
import type { SheetSummary } from "./types";
import { SORT_MODES, type SortMode } from "./fit";
import { artistsOf, inUse, type SheetGroup } from "./group";

interface ListFilter {
  query: string;
  setQuery: (q: string) => void;
  artist: string;
  setArtist: (a: string) => void;
  sort: SortMode;
  setSort: (m: SortMode) => void;
}

export function SheetTable({
  list,
  groups,
  search,
  onOpen,
  filter,
}: {
  list: SheetSummary[];
  groups: SheetGroup[];
  search: React.RefObject<HTMLInputElement | null>;
  onOpen: () => void;
  filter: ListFilter;
}) {
  const { t } = useTranslation();
  const { query, setQuery, artist, setArtist, sort, setSort } = filter;
  const artists = useMemo(() => artistsOf(list), [list]);
  const keyOf = (s: SheetSummary) => [s.key, s.capo ? t("sheets.capoN", { n: s.capo }) : ""].filter(Boolean).join(" · ");
  const openFirst = (e: React.KeyboardEvent) => {
    if (e.key !== "Enter") return;
    const s = groups[0] && inUse(groups[0]);
    if (!s) return;
    e.preventDefault();
    onOpen();
    window.location.hash = sheetsHref(s.id);
  };
  return (
    <div className="sheets-library-main">
      <div className="sheets-filter">
        <input
          ref={search}
          type="search"
          className="sheets-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={openFirst}
          placeholder={t("sheets.filter.search")}
          aria-label={t("sheets.filter.search")}
          aria-keyshortcuts="/ Control+F"
          title={t("sheets.filter.keys")}
          data-testid="sheets-search"
        />
        <select value={sort} onChange={(e) => setSort(e.target.value as SortMode)} aria-label={t("sheets.sort.label")}>
          {SORT_MODES.map((m) => (
            <option key={m} value={m}>
              {t(`sheets.sort.${m}`)}
            </option>
          ))}
        </select>
        {artists.length > 1 && (
          <select value={artist} onChange={(e) => setArtist(e.target.value)} aria-label={t("sheets.filter.artist")}>
            <option value="">{t("sheets.filter.allArtists")}</option>
            {artists.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        )}
      </div>
      {groups.length === 0 ? (
        <p className="muted small">{t("sheets.filter.none")}</p>
      ) : (
        <table className="sheets-table" data-testid="sheets-list">
          <thead>
            <tr>
              <th scope="col">{t("sheets.paste.songTitle")}</th>
              <th scope="col" className="sheets-col-artist">
                {t("sheets.filter.artist")}
              </th>
              <th scope="col">{t("sheets.key")}</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => {
              // one row per song: the title opens the version in use, older ones are not offered here
              const s = inUse(g)!;
              return (
                <tr key={g.key}>
                  <td className="sheets-col-title">
                    <a href={sheetsHref(s.id)} onClick={onOpen}>
                      {g.title}
                    </a>
                    {g.artist && <span className="sheets-row-artist muted small">{g.artist}</span>}
                  </td>
                  <td className="sheets-col-artist">{g.artist}</td>
                  <td className="sheets-col-key">{keyOf(s)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
