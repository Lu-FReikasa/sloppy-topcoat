// The theme workshop (2026-11-17): a theme talked into shape with the house model while the
// desktop draws it live. Each message is one patch the hub applied and checked
// (api/theme_workshop.py); the controls change colours and motion at once, without a model. Every
// state is kept (back steps); saving is the person's click: it stores the theme and, when the
// workshop was opened from a task, files it there as the next iteration (project_iterations.py).
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { askConfirm } from "../components/askConfirm";
import { describeError, toActionError } from "../errors";
import { previewTheme } from "./preview";
import { BAR_POSITIONS, BASES, LAYOUT_KINDS, MOTION_STYLES, themeProblems, type ThemeManifest } from "./theme";
import { COLOUR_VARS, asHex, playOn, readVars, setVar } from "./workshop";

interface Line {
  role: "person" | "workshop" | "hub";
  text: string;
  changed?: string[];
}
interface Step {
  message: string;
  reply: string;
}
interface Draft {
  theme: ThemeManifest;
  lines: Line[];
  steps: Step[];
  /** What the hub last found on the theme; drafts of an earlier version have none. */
  lint?: string[];
}
/** What "Back" returns to: the theme and the history as they were before a step. */
interface Before {
  theme: ThemeManifest;
  steps: Step[];
}

const MAX_UNDO = 60;

function storageKey(task?: string, base?: string, key?: string): string {
  return `topcoat.workshop.${task || key || base || "new"}`;
}

function loadDraft(k: string): Draft | null {
  try {
    const raw = window.localStorage.getItem(k);
    return raw ? (JSON.parse(raw) as Draft) : null;
  } catch {
    return null;
  }
}

function keepDraft(k: string, d: Draft | null): void {
  try {
    if (d) window.localStorage.setItem(k, JSON.stringify(d));
    else window.localStorage.removeItem(k);
  } catch {
    /* a private window: the draft lives only as long as the page */
  }
}

/** Remove the kept draft of this theme. A second window may keep another new theme in the same place
 *  by now: that one stays. */
function forgetDraft(k: string, themeKey: string): void {
  if (loadDraft(k)?.theme?.key === themeKey) keepDraft(k, null);
}

/** The draft of this workshop the browser kept. The one of a new theme is not taken when the hub
 *  has a theme with its key by now: it belongs to that theme and moves there, so that a new theme
 *  begins empty and saving it cannot replace the other. */
async function draftFor(api: ApiClient, place: string, isNew: boolean): Promise<Draft | null> {
  const kept = loadDraft(place);
  if (!kept?.theme) return null;
  const own = storageKey(undefined, undefined, kept.theme.key);
  if (!isNew || own === place) return kept;
  const stored = await api.uiThemes().then(
    (all) => all.some((th) => th.key === kept.theme.key),
    () => false, // the hub does not answer: better an old draft than a lost one
  );
  if (!stored) return kept;
  if (!loadDraft(own)) keepDraft(own, kept);
  keepDraft(place, null);
  return null;
}

export function ThemeWorkshop({
  api,
  task,
  base,
  themeKey,
}: {
  api: ApiClient;
  task?: string;
  base?: string;
  themeKey?: string;
}) {
  const { t, i18n } = useTranslation();
  const store = storageKey(task, base, themeKey);
  const isNew = !task && !base && !themeKey;
  // where the draft is kept: a new theme that was saved goes on under its own key
  const [place, setPlace] = useState(store);
  // only what is not saved yet is a draft; looking at a stored theme leaves none
  const [unsaved, setUnsaved] = useState(false);
  const [restored, setRestored] = useState(false);
  const [theme, setTheme] = useState<ThemeManifest | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [steps, setSteps] = useState<Step[]>([]);
  const [undo, setUndo] = useState<Before[]>([]);
  // the control of the last step: moving it on belongs to that step
  const lastControl = useRef<string | null>(null);
  const [lint, setLint] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const [keepAsRequirement, setKeepAsRequirement] = useState(false);
  const [requirements, setRequirements] = useState<string[]>([]);
  const [taskInfo, setTaskInfo] = useState<{ title?: string; number?: string; revision?: number } | null>(null);
  const [live, setLive] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const nameField = useRef<HTMLInputElement>(null);

  const fail = (err: unknown) => {
    if (!(err instanceof UnauthorizedError)) setError(describeError(toActionError(err), t, i18n));
  };

  /** A new theme is named by the hub in one language; the person reads theirs. */
  const named = (th: ThemeManifest): ThemeManifest => (isNew ? { ...th, name: t("themeWorkshop.newName") } : th);

  // the start: a draft of this workshop the browser kept, else the theme of the result / stored
  // theme it was opened with, else an empty one
  useEffect(() => {
    let gone = false;
    const begin = async () => {
      const kept = await draftFor(api, store, isNew);
      if (gone) return;
      if (kept) {
        setTheme(kept.theme);
        setLines(kept.lines ?? []);
        setSteps(kept.steps ?? []);
        setLint(kept.lint ?? []);
        setUnsaved(true);
        setRestored(true);
        return;
      }
      const s = await api.workshopStart({ base, key: themeKey });
      if (gone) return;
      setTheme(named(s.theme));
      setLint(s.lint);
    };
    begin().catch(fail);
    if (task) {
      api
        .projectIterations(task)
        .then((d) => {
          if (gone) return;
          setRequirements(d.requirements.map((r) => r.text));
          setTaskInfo({ title: d.title, number: d.number, revision: d.revision });
        })
        .catch(fail);
    }
    return () => {
      gone = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store]);

  const problems = useMemo(() => (theme ? themeProblems(theme) : []), [theme]);

  // the desktop draws the draft while the workshop is open (nothing is stored)
  useEffect(() => {
    previewTheme(live && theme && problems.length === 0 ? theme : null);
  }, [theme, live, problems.length]);
  useEffect(() => () => previewTheme(null), []);

  const latest = useRef(theme);
  useEffect(() => {
    latest.current = theme;
    if (theme && unsaved) keepDraft(place, { theme, lines: lines.slice(-80), steps, lint });
  }, [place, theme, lines, steps, lint, unsaved]);

  /** One step: "Back" takes it back whole, and it is one line of the filed history. Moving the
   *  same `control` on (a letter of the name, a dragged colour) stays in its step. */
  const change = (next: ThemeManifest, step: Step, control?: string) => {
    if (!theme) return;
    const goesOn = control !== undefined && control === lastControl.current;
    lastControl.current = control ?? null;
    if (!goesOn) setUndo((u) => [...u, { theme, steps }].slice(-MAX_UNDO));
    setSteps((s) => [...(goesOn ? s.slice(0, -1) : s), step]);
    setTheme(next);
    setUnsaved(true);
  };
  /** A step made with a control: what it is called and what it says now. */
  const set = (next: ThemeManifest, control: string, value: string) =>
    change(next, { message: `${t("themeWorkshop.control")}: ${control} = ${value}`, reply: "" }, control);

  function back() {
    const before = undo.at(-1);
    if (!before) return;
    lastControl.current = null;
    setUndo((u) => u.slice(0, -1));
    setTheme(before.theme);
    setSteps(before.steps);
    setUnsaved(true);
  }

  async function send() {
    // Enter comes here too: a second turn would build on the theme the first one is changing
    if (busy || !theme || !message.trim()) return;
    const text = message.trim();
    setBusy(true);
    setError(null);
    setLines((l) => [...l, { role: "person", text }]);
    setUnsaved(true);
    setMessage("");
    try {
      const history = lines
        .filter((l) => l.role !== "hub")
        .slice(-12)
        .map((l) => ({ role: l.role as "person" | "workshop", text: l.text }));
      const out = await api.workshopTurn({ theme, message: text, history, requirements });
      if (out.applied) change(out.theme, { message: text, reply: out.reply });
      setLint(out.lint);
      const extra: Line[] = [];
      if (!out.applied && out.problems.length > 0)
        extra.push({ role: "hub", text: t("themeWorkshop.notApplied", { list: out.problems.join("; ") }) });
      setLines((l) => [
        ...l,
        { role: "workshop", text: out.reply || t("themeWorkshop.noReply"), changed: out.changed },
        ...extra,
      ]);
      if (keepAsRequirement && task && taskInfo?.revision !== undefined) {
        const items = [...requirements, text];
        const node = await api.putProjectRequirements(task, { revision: taskInfo.revision, items });
        setRequirements((node.requirements ?? []).map((r) => r.text));
        setTaskInfo((i) => ({ ...i, revision: node.revision }));
        setKeepAsRequirement(false);
      }
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function fixContrast() {
    if (!theme) return;
    setBusy(true);
    setError(null);
    try {
      const out = await api.workshopFixContrast(theme);
      if (out.changed.length > 0) {
        change(out.theme, { message: t("themeWorkshop.fixContrast"), reply: out.changed.join(", ") });
        setLines((l) => [...l, { role: "hub", text: t("themeWorkshop.contrastFixed"), changed: out.changed }]);
      }
      setLint(out.lint);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!theme) return;
    setBusy(true);
    setError(null);
    try {
      const out = await api.workshopSave({ theme, task_id: task ?? null, based_on: base ?? null, steps, store: true });
      const own = isNew ? storageKey(undefined, undefined, theme.key) : place;
      // a change made while the save ran is not in it: it stays a draft (written here, the person
      // may have left the page by now)
      const newer = latest.current !== theme ? latest.current : null;
      if (own !== place) forgetDraft(place, theme.key);
      keepDraft(own, newer && { theme: newer, lines: lines.slice(-80), steps: [], lint });
      setPlace(own);
      setUnsaved(newer !== null);
      setRestored(false);
      setNotice(
        out.iteration
          ? t("themeWorkshop.savedIteration", { name: theme.name, n: out.iteration, number: out.number })
          : t("themeWorkshop.saved", { name: theme.name }),
      );
      // what is filed is not filed again, also not after "Back"
      setSteps([]);
      setUndo((u) => u.map((b) => ({ ...b, steps: [] })));
      lastControl.current = null;
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  /** Drop the kept draft and begin again with what the hub has. The draft goes only once that is
   *  here: a theme that was deleted meanwhile lives on in the draft alone. */
  async function dropDraft() {
    if (!theme || !(await askConfirm(t("themeWorkshop.confirmDrop")))) return;
    setBusy(true);
    setError(null);
    try {
      const s = await api.workshopStart({ base, key: themeKey });
      forgetDraft(place, theme.key);
      setUnsaved(false);
      setRestored(false);
      setTheme(named(s.theme));
      setLint(s.lint);
      setLines([]);
      setSteps([]);
      setUndo([]);
      lastControl.current = null;
      nameField.current?.focus(); // the pressed button goes with the draft
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  if (!theme) {
    return (
      <div className="workshop" ref={root}>
        {error ? <p className="error">{error}</p> : <p className="muted">{t("themeWorkshop.loading")}</p>}
      </div>
    );
  }

  const vars = new Map(readVars(theme.css));
  const colourNames = [...new Set([...COLOUR_VARS, ...[...vars.keys()].filter((k) => asHex(vars.get(k)))])];
  const windowEl = () => root.current?.closest<HTMLElement>(".dt-program") ?? null;
  const setMotion = (patch: Partial<ThemeManifest["motion"]>, control: string, value: string) =>
    set({ ...theme, motion: { ...theme.motion, ...patch } }, control, value);

  return (
    <div className="workshop" ref={root} data-testid="theme-workshop">
      <header className="workshop-head">
        <input
          ref={nameField}
          aria-label={t("themeWorkshop.name")}
          value={theme.name}
          maxLength={60}
          onChange={(e) => set({ ...theme, name: e.target.value }, t("themeWorkshop.name"), e.target.value)}
        />
        <code>{theme.key}</code>
        {taskInfo?.number && (
          <span className="muted small">
            {t("themeWorkshop.forTask", { number: taskInfo.number, title: taskInfo.title ?? "" })}
          </span>
        )}
        <label className="small">
          <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> {t("themeWorkshop.live")}
        </label>
        <button
          type="button"
          disabled={undo.length === 0}
          onClick={back}
        >
          {t("themeWorkshop.undo")}
        </button>
        <button type="button" className="primary" disabled={busy || problems.length > 0} onClick={() => void save()}>
          {task ? t("themeWorkshop.saveIteration") : t("themeWorkshop.save")}
        </button>
      </header>
      {restored && (
        <p role="status" className="small">
          {t("themeWorkshop.restored")}{" "}
          <button type="button" disabled={busy} onClick={() => void dropDraft()}>
            {t("themeWorkshop.drop")}
          </button>
        </p>
      )}
      {notice && <p role="status" className="small">{notice}</p>}
      {error && (
        <p className="error small" role="alert">
          {error}
        </p>
      )}

      <div className="workshop-cols">
        <section className="workshop-chat" aria-label={t("themeWorkshop.chat")}>
          <ol className="workshop-lines">
            {lines.length === 0 && <li className="muted">{t("themeWorkshop.hello")}</li>}
            {lines.map((l, i) => (
              <li key={i} className={`workshop-line workshop-${l.role}`}>
                {l.text}
                {l.changed && l.changed.length > 0 && <span className="muted small"> ({l.changed.join(", ")})</span>}
              </li>
            ))}
            {busy && <li className="muted">{t("themeWorkshop.working")}</li>}
          </ol>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void send();
            }}
          >
            <textarea
              aria-label={t("themeWorkshop.message")}
              rows={3}
              value={message}
              placeholder={t("themeWorkshop.placeholder")}
              maxLength={4000}
              onChange={(e) => setMessage(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send();
                }
              }}
            />
            <div className="workshop-send">
              {task && (
                <label className="small">
                  <input
                    type="checkbox"
                    checked={keepAsRequirement}
                    onChange={(e) => setKeepAsRequirement(e.target.checked)}
                  />{" "}
                  {t("themeWorkshop.keep")}
                </label>
              )}
              <button type="submit" disabled={busy || !message.trim()}>
                {t("themeWorkshop.send")}
              </button>
            </div>
          </form>
        </section>

        <aside className="workshop-controls" aria-label={t("themeWorkshop.controls")}>
          {requirements.length > 0 && (
            <details open>
              <summary>{t("themeWorkshop.requirements")}</summary>
              <ul className="small">
                {requirements.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </details>
          )}
          <details open>
            <summary>{t("themeWorkshop.colours")}</summary>
            <div className="workshop-colours">
              {colourNames.map((name) => {
                const value = vars.get(name);
                return (
                  <label key={name} className="small">
                    <input
                      type="color"
                      aria-label={name}
                      value={asHex(value) ?? "#000000"}
                      onChange={(e) => set({ ...theme, css: setVar(theme.css, name, e.target.value) }, name, e.target.value)}
                    />{" "}
                    <code>{name}</code> {value && !asHex(value) ? <span className="muted">{value}</span> : null}
                  </label>
                );
              })}
            </div>
          </details>
          <details open>
            <summary>{t("themeWorkshop.motion")}</summary>
            {(["style", "close", "overlay"] as const).map((field) => (
              <label key={field} className="small">
                {t(`themeWorkshop.motionField.${field}`)}{" "}
                <select
                  value={theme.motion[field] ?? "none"}
                  onChange={(e) =>
                    setMotion(
                      { [field]: e.target.value },
                      t(`themeWorkshop.motionField.${field}`),
                      t(`themes.motions.${e.target.value}`),
                    )
                  }
                >
                  {MOTION_STYLES.map((m) => (
                    <option key={m} value={m}>
                      {t(`themes.motions.${m}`)}
                    </option>
                  ))}
                </select>
              </label>
            ))}
            <label className="small">
              {t("themeWorkshop.ms", { ms: theme.motion.ms })}
              <input
                type="range"
                min={0}
                max={1200}
                step={10}
                value={theme.motion.ms}
                onChange={(e) => setMotion({ ms: Number(e.target.value) }, t("themes.motionMs"), e.target.value)}
              />
            </label>
            <div className="workshop-play">
              {(["open", "close", "focus"] as const).map((what) => (
                <button key={what} type="button" onClick={() => playOn(windowEl(), what, theme.motion.ms)}>
                  {t(`themeWorkshop.play.${what}`)}
                </button>
              ))}
            </div>
          </details>
          <details>
            <summary>{t("themeWorkshop.shape")}</summary>
            <label className="small">
              {t("themeWorkshop.base")}{" "}
              <select
                value={theme.base ?? ""}
                onChange={(e) =>
                  set(
                    { ...theme, base: (e.target.value || undefined) as ThemeManifest["base"] },
                    t("themeWorkshop.base"),
                    e.target.selectedOptions[0]?.text ?? "",
                  )
                }
              >
                <option value="">{t("themeWorkshop.baseNone")}</option>
                {BASES.map((b) => (
                  <option key={b} value={b}>
                    {t(`desktop.looks.${b}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className="small">
              {t("themeWorkshop.layout")}{" "}
              <select
                value={theme.layout.kind}
                onChange={(e) =>
                  set(
                    { ...theme, layout: { kind: e.target.value as ThemeManifest["layout"]["kind"] } },
                    t("themeWorkshop.layout"),
                    t(`themes.layouts.${e.target.value}`),
                  )
                }
              >
                {LAYOUT_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {t(`themes.layouts.${k}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className="small">
              {t("themeWorkshop.bar")}{" "}
              <select
                value={theme.bar.position}
                onChange={(e) =>
                  set(
                    { ...theme, bar: { ...theme.bar, position: e.target.value as ThemeManifest["bar"]["position"] } },
                    t("themeWorkshop.bar"),
                    t(`themes.positions.${e.target.value}`),
                  )
                }
              >
                {BAR_POSITIONS.map((p) => (
                  <option key={p} value={p}>
                    {t(`themes.positions.${p}`)}
                  </option>
                ))}
              </select>
            </label>
          </details>
          {(problems.length > 0 || lint.length > 0) && (
            <details open>
              <summary>{t("themeWorkshop.findings")}</summary>
              <ul className="small">
                {problems.map((p) => (
                  <li key={p} className="error">
                    {p}
                  </li>
                ))}
                {lint.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
              {lint.some((p) => p.includes("light background") || p.includes("dark text")) && (
                <button type="button" disabled={busy} onClick={() => void fixContrast()}>
                  {t("themeWorkshop.fixContrast")}
                </button>
              )}
            </details>
          )}
          <details>
            <summary>{t("themeWorkshop.css")}</summary>
            <textarea
              aria-label={t("themeWorkshop.css")}
              className="workshop-css"
              rows={12}
              defaultValue={theme.css ?? ""}
              key={theme.css ?? ""}
              onBlur={(e) => {
                if (e.target.value !== (theme.css ?? ""))
                  change({ ...theme, css: e.target.value }, { message: t("themeWorkshop.cssByHand"), reply: "" });
              }}
            />
          </details>
        </aside>
      </div>
    </div>
  );
}
