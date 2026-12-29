import { useId, useState, type FormEvent, type ReactNode } from "react";
import { isForYou } from "./turns";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { ProjectSavedView } from "./types";

/** The sort presets of the menu: the value is the hub's sort rule ("" = the order of the numbers). */
export const SORTS = [
  "",
  "dueDate",
  "priority:desc",
  "status",
  "title",
  "updated:desc",
  "done:asc",
  "percent:desc",
] as const;

/** What the search box sends: a filter goes to the hub as it is, plain words look for an entry with
 *  them in its title or text (a number like 2.1 for that entry). Pure. */
export function searchFilter(text: string): string {
  const typed = text.trim();
  if (!typed || /[=<>!&|()]|\slike\s/.test(typed)) return typed;
  const words = typed.replace(/["\\*\s]+/g, " ").trim();
  if (!words) return "";
  return /^\d+(\.\d+)+$/.test(words) ? `q = "${words}"` : `q like "*${words}*"`;
}

/** The name a saved view is shown under: the built-in ones in the person's language. */
function viewName(view: ProjectSavedView, t: TFunction): string {
  if (!view.builtin) return view.title;
  const slug = view.title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_|_$/g, "");
  return t(`project.builtinViews.${slug}`, { defaultValue: view.title });
}

export function FilterBar({
  api,
  filter,
  sort,
  views,
  error,
  onApply,
  onPickView,
  onSaveView,
  onDeleteView,
  leading,
  layouts,
  menuBottom,
}: {
  api: ApiClient;
  filter: string;
  sort: string;
  views: ProjectSavedView[];
  /** The hub's reason when the last filter was refused. */
  error: string | null;
  onApply: (filter: string, sort: string) => void;
  onPickView: (view: ProjectSavedView) => void;
  onSaveView: (title: string) => void;
  onDeleteView: (view: ProjectSavedView) => void;
  /** A2: what stands before the search in the one row (the "+ New" of the Akte). */
  leading?: ReactNode;
  /** The switch between list, table and board, in sight between the search and "View". */
  layouts?: ReactNode;
  /** The end of the "View" options (what the chosen layout adds). */
  menuBottom?: ReactNode;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState(filter);
  const [open, setOpen] = useState(false);
  const optionsId = useId();
  const [help, setHelp] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [picked, setPicked] = useState("");
  const chosen = views.find((v) => v.id === picked);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onApply(searchFilter(text), sort);
  };
  const showHelp = async () => {
    if (help !== null) return setHelp(null);
    try {
      setHelp((await api.projectFilterHelp()).help);
    } catch {
      setHelp("");
    }
  };
  // A2 (2026-12-18d): one row: "+ New" · search · layouts · "View ▾". The view's
  // options (sort, saved views, save) open as a line below the row: as a popup they covered two
  // columns of the board
  return (
    <div className="project-filterbar">
      <div className="project-headrow">
        {leading}
        <form onSubmit={submit} className="project-search">
          <input
            type="search"
            aria-label={t("project.filterLabel")}
            placeholder={t("project.filterPlaceholder")}
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={1000}
          />
          {/* Enter applies; the button stays for screen readers and the keyboard */}
          <button type="submit" className="sr-only">
            {t("project.filterApply")}
          </button>
          {(filter || text || sort) && (
            <button
              type="button"
              className="project-search-clear"
              aria-label={t("project.filterClear")}
              title={t("project.filterClear")}
              onClick={() => {
                setText("");
                setPicked("");
                onApply("", "");
              }}
            >
              ×
            </button>
          )}
          <button
            type="button"
            className="project-search-help"
            onClick={showHelp}
            aria-expanded={help !== null}
            aria-label={t("project.filterHelp")}
            title={t("project.filterHelp")}
          >
            ?
          </button>
        </form>
        {layouts}
        <button
          type="button"
          className="project-viewmenu-button"
          aria-expanded={open}
          aria-controls={optionsId}
          onClick={() => setOpen((v) => !v)}
        >
          {t("project.viewMenu")}
        </button>
      </div>
      {open && (
        <div id={optionsId} className="project-viewmenu-body">
          <label>
            {t("project.sortLabel")}
            <select
              value={
                SORTS.includes(sort as (typeof SORTS)[number]) ? sort : ""
              }
              onChange={(e) => onApply(filter, e.target.value)}
            >
              {SORTS.map((s) => (
                <option key={s || "default"} value={s}>
                  {t(`project.sorts.${s || "default"}`)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t("project.savedViews")}
            <select
              value={picked}
              onChange={(e) => {
                setPicked(e.target.value);
                const v = views.find((x) => x.id === e.target.value);
                if (v) {
                  setText(isForYou(v) ? "" : v.filter);
                  onPickView(v);
                }
              }}
            >
              <option value="">{t("project.noSavedView")}</option>
              {views.map((v) => (
                <option key={v.id} value={v.id}>
                  {viewName(v, t)}
                </option>
              ))}
            </select>
          </label>
          {chosen && !chosen.builtin && (
            <button type="button" onClick={() => onDeleteView(chosen)}>
              {t("project.deleteView")}
            </button>
          )}
          <form
            className="project-bar"
            onSubmit={(e) => {
              e.preventDefault();
              if (!title.trim()) return;
              onSaveView(title.trim());
              setTitle("");
            }}
          >
            <input
              aria-label={t("project.viewName")}
              placeholder={t("project.viewName")}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={80}
            />
            <button type="submit" disabled={!title.trim()}>
              {t("project.saveView")}
            </button>
          </form>
          {menuBottom}
        </div>
      )}
      {error && (
        <p role="alert" className="project-error">
          {t("project.filterError", { message: error })}
        </p>
      )}
      {help !== null && <pre className="project-help">{help}</pre>}
    </div>
  );
}
