import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { ChatPolicyPanel } from "./ChatPolicyPanel";
import { formatDateTime } from "../format";
import type { ParamChange, ParamView, ParamsView } from "../types";

/** The parameters an admin changes while the hub runs (E7-03): what each does, its value and its
 *  default, a change that applies at once, a way back, the history and a preset to keep. */

/** A value as the person edits it: numbers and words as text, a structure as JSON. */
export function asText(value: unknown): string {
  if (value !== null && typeof value === "object")
    return JSON.stringify(value, null, 1);
  return String(value ?? "");
}

type Parsed =
  { ok: true; value: unknown } | { ok: false; why: "notNumber" | "notJson" };

export function parseInput(p: ParamView, text: string): Parsed {
  if (p.kind === "bool") return { ok: true, value: text === "true" };
  if (p.kind === "int" || p.kind === "float") {
    const n = Number(text);
    return text.trim() === "" || Number.isNaN(n)
      ? { ok: false, why: "notNumber" }
      : { ok: true, value: n };
  }
  if (p.kind === "json") {
    try {
      return { ok: true, value: JSON.parse(text) as unknown };
    } catch {
      return { ok: false, why: "notJson" };
    }
  }
  return { ok: true, value: text };
}

function rangeText(p: ParamView): string | null {
  return p.low !== null && p.high !== null ? `${p.low} – ${p.high}` : null;
}

function History({ api, name }: { api: ApiClient; name: string }) {
  const { t, i18n } = useTranslation();
  const [rows, setRows] = useState<ParamChange[] | null>(null);
  const load = () => {
    if (rows === null) api.paramHistory(name).then(setRows, () => setRows([]));
  };
  return (
    <details
      onToggle={(e) => (e.currentTarget as HTMLDetailsElement).open && load()}
    >
      <summary className="small muted">{t("params.history")}</summary>
      {rows !== null && rows.length === 0 && (
        <p className="small muted">{t("params.historyNone")}</p>
      )}
      <ul className="small">
        {(rows ?? []).map((r) => (
          <li key={r.id}>
            <span className="muted">
              {formatDateTime(r.at, i18n.language)}{" "}
            </span>
            {r.reset
              ? t("params.historyReset")
              : t("params.historyChange", {
                  old: asText(r.old),
                  new: asText(r.new),
                })}
          </li>
        ))}
      </ul>
    </details>
  );
}

type Note = { ok: boolean; text: string };

/** One parameter. Its field only keeps a draft: the page's save bar sends every changed value at
 *  once (2026-12-18d section 4: one bar, not a button per field). The way back to the default
 *  applies at once, as before. */
function Row({
  api,
  p,
  draft: edit,
  note,
  busy,
  onDraft,
  onNote,
  onChanged,
}: {
  api: ApiClient;
  p: ParamView;
  /** What the person typed, or undefined while the field shows the hub's value. */
  draft: string | undefined;
  note: Note | undefined;
  busy: boolean;
  onDraft: (text: string | null) => void;
  onNote: (note: Note | null) => void;
  onChanged: () => void;
}) {
  const { t, i18n } = useTranslation();
  const draft = edit ?? asText(p.value);
  const [resetting, setResetting] = useState(false);
  const off = busy || resetting;

  async function reset() {
    setResetting(true);
    try {
      await api.resetParam(p.key);
      onDraft(null);
      onNote(null);
      onChanged();
    } catch (err) {
      onNote({ ok: false, text: describeError(toActionError(err), t, i18n) });
    } finally {
      setResetting(false);
    }
  }

  const range = rangeText(p);
  return (
    <li
      className={`param-row${edit !== undefined ? " is-changed" : ""}`}
      data-testid={`param-${p.key}`}
    >
      <div className="param-head">
        <code>{p.key}</code>
        {p.overridden && (
          <span className="badge">{t("params.overridden")}</span>
        )}
      </div>
      <p className="small muted">
        {t(`params.text.${p.key}`, { defaultValue: p.text })}
      </p>
      <div className="param-edit">
        {p.kind === "bool" ? (
          <label>
            <input
              type="checkbox"
              checked={draft === "true"}
              disabled={off}
              onChange={(e) => onDraft(String(e.target.checked))}
            />{" "}
            <span className="small">
              {draft === "true" ? t("params.on") : t("params.off")}
            </span>
          </label>
        ) : p.kind === "enum" ? (
          <select
            value={draft}
            disabled={off}
            aria-label={p.key}
            onChange={(e) => onDraft(e.target.value)}
          >
            {p.choices.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        ) : p.kind === "json" ? (
          <textarea
            rows={4}
            value={draft}
            disabled={off}
            aria-label={p.key}
            spellCheck={false}
            onChange={(e) => onDraft(e.target.value)}
          />
        ) : (
          <input
            type="text"
            inputMode="decimal"
            value={draft}
            disabled={off}
            aria-label={p.key}
            onChange={(e) => onDraft(e.target.value)}
          />
        )}
        {p.unit && <span className="small muted">{p.unit}</span>}
        {p.overridden && (
          <button type="button" disabled={off} onClick={() => void reset()}>
            {t("params.reset")}
          </button>
        )}
      </div>
      <p className="small muted">
        {t("params.default", { value: asText(p.default) })}
        {range ? ` · ${t("params.range", { low: p.low, high: p.high })}` : ""}
      </p>
      {note && (
        <p
          className={note.ok ? "small" : "error small"}
          role={note.ok ? "status" : "alert"}
        >
          {note.text}
        </p>
      )}
      <History api={api} name={p.key} />
    </li>
  );
}

function Preset({ api, onApplied }: { api: ApiClient; onApplied: () => void }) {
  const { t, i18n } = useTranslation();
  const [text, setText] = useState("");
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);

  async function show() {
    try {
      setText(JSON.stringify(await api.exportParams(), null, 2));
      setNote(null);
    } catch (err) {
      setNote({ ok: false, text: describeError(toActionError(err), t, i18n) });
    }
  }

  async function apply() {
    let doc: unknown;
    try {
      doc = JSON.parse(text);
    } catch {
      return setNote({ ok: false, text: t("params.preset.invalid") });
    }
    const values = (doc as { values?: unknown } | null)?.values;
    if (!values || typeof values !== "object" || Array.isArray(values)) {
      return setNote({ ok: false, text: t("params.preset.invalid") });
    }
    try {
      const done = await api.importParams({
        version: 1,
        values: values as Record<string, unknown>,
      });
      setNote({
        ok: true,
        text: t("params.preset.applied", { count: done.applied.length }),
      });
      onApplied();
    } catch (err) {
      setNote({ ok: false, text: describeError(toActionError(err), t, i18n) });
    }
  }

  return (
    <section className="param-preset" aria-label={t("params.preset.title")}>
      <h3>{t("params.preset.title")}</h3>
      <p className="small muted">{t("params.preset.hint")}</p>
      <textarea
        rows={5}
        value={text}
        spellCheck={false}
        aria-label={t("params.preset.label")}
        onChange={(e) => setText(e.target.value)}
      />
      <p>
        <button type="button" onClick={() => void show()}>
          {t("params.preset.export")}
        </button>{" "}
        <button
          type="button"
          disabled={text.trim() === ""}
          onClick={() => void apply()}
        >
          {t("params.preset.apply")}
        </button>
      </p>
      {note && (
        <p
          className={note.ok ? "small" : "error small"}
          role={note.ok ? "status" : "alert"}
        >
          {note.text}
        </p>
      )}
    </section>
  );
}

export function ParamsPage({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const [view, setView] = useState<ParamsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, Note>>({});
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    api.params().then(
      (v) => {
        setView(v);
        setError(null);
      },
      (err: unknown) => {
        if (!(err instanceof UnauthorizedError))
          setError(toActionError(err).message);
      },
    );
  }, [api]);
  useEffect(load, [load]);

  if (error)
    return (
      <p className="error" role="alert">
        {error}
      </p>
    );
  if (!view) return <p className="muted">{t("params.loading")}</p>;

  // a draft that is the hub's value again is no change
  const changed = view.params.filter(
    (p) => drafts[p.key] !== undefined && drafts[p.key] !== asText(p.value),
  );
  const setDraft = (key: string, text: string | null) =>
    setDrafts((d) => {
      const { [key]: _, ...rest } = d;
      return text === null ? rest : { ...rest, [key]: text };
    });
  const setNote = (key: string, note: Note | null) =>
    setNotes((n) => {
      const { [key]: _, ...rest } = n;
      return note === null ? rest : { ...rest, [key]: note };
    });

  /** Every changed value, one after the other; nothing is sent while one of them does not parse. */
  async function saveAll() {
    const parsed = changed.map(
      (p) => [p, parseInput(p, drafts[p.key] ?? "")] as const,
    );
    const bad = parsed.filter(([, r]) => !r.ok);
    if (bad.length) {
      for (const [p, r] of bad)
        if (!r.ok) setNote(p.key, { ok: false, text: t(`params.${r.why}`) });
      return;
    }
    setSaving(true);
    for (const [p, r] of parsed) {
      if (!r.ok) continue;
      try {
        await api.setParam(p.key, r.value);
        setDraft(p.key, null);
        setNote(p.key, { ok: true, text: t("params.saved") });
      } catch (err) {
        if (err instanceof UnauthorizedError) break;
        setNote(p.key, {
          ok: false,
          text: describeError(toActionError(err), t, i18n),
        });
      }
    }
    setSaving(false);
    load();
  }
  return (
    <div className="params-page">
      <ChatPolicyPanel api={api} />
      <h2>{t("params.title")}</h2>
      <p className="muted">{t("params.intro")}</p>
      {view.groups.map((g) => (
        <section key={g} aria-label={t(`params.group.${g}`)}>
          <h3>{t(`params.group.${g}`, { defaultValue: g })}</h3>
          <ul className="param-list">
            {view.params
              .filter((p) => p.group === g)
              .map((p) => (
                <Row
                  key={p.key}
                  api={api}
                  p={p}
                  draft={drafts[p.key]}
                  note={notes[p.key]}
                  busy={saving}
                  onDraft={(text) => setDraft(p.key, text)}
                  onNote={(note) => setNote(p.key, note)}
                  onChanged={load}
                />
              ))}
          </ul>
        </section>
      ))}
      <Preset api={api} onApplied={load} />
      {changed.length > 0 && (
        <div
          className="param-savebar"
          role="region"
          aria-label={t("params.saveBar")}
        >
          <span>{t("params.changedCount", { count: changed.length })}</span>
          <button
            type="button"
            className="primary"
            disabled={saving}
            onClick={() => void saveAll()}
          >
            {t("params.save")}
          </button>
          <button type="button" disabled={saving} onClick={() => setDrafts({})}>
            {t("params.discard")}
          </button>
        </div>
      )}
    </div>
  );
}
