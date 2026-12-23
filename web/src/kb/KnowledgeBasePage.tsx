import { Fragment, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { askConfirm } from "../components/askConfirm";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import { lineClass } from "../scheduling/PolicyHistoryPanel";
import type { KbChangeEntry, KbPageSummary, KbPageView } from "../types";

const KINDS = ["profile", "rule", "procedure", "decision"] as const;

/** The text a new page starts from: the header the hub reads (D145, kb_store). */
export function pageTemplate(today: string): string {
  return [
    "# Title",
    `name: new-page · kind: profile · aliases: · depends on: · verified: ${today} live · scope: open`,
    "check: `uptime`",
    "",
    "The current state only (history belongs in the changes, not on the page).",
    "",
  ].join("\n");
}

type Mode =
  | { kind: "view" }
  | { kind: "edit"; text: string; isNew: boolean }
  | { kind: "history" };

/**
 * The infrastructure knowledge base (D145): the one checked source Administration works from.
 * Pages by kind, each with how far it can be trusted; a page is edited as its whole Markdown
 * text with a reason, every change is kept like a commit (diff, restore).
 */
export function KnowledgeBasePage({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const [pages, setPages] = useState<KbPageSummary[] | null>(null);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<KbPageView | null>(null);
  const [mode, setMode] = useState<Mode>({ kind: "view" });
  const [history, setHistory] = useState<KbChangeEntry[] | null>(null);
  const [allHistory, setAllHistory] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [tick, setTick] = useState(0);

  const fail = (err: unknown) =>
    setError(describeError(toActionError(err), t, i18n));

  useEffect(() => {
    let live = true;
    api.listKbPages().then(
      (v) => live && setPages(v.pages),
      (err: unknown) => live && fail(err),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, tick]);

  useEffect(() => {
    if (mode.kind !== "history") return;
    let live = true;
    api.getKbHistory(allHistory ? undefined : selected?.name).then(
      (v) => live && setHistory(v.changes),
      (err: unknown) => live && fail(err),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, mode.kind, allHistory, selected?.name, tick]);

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return (pages ?? []).filter(
      (p) =>
        !q ||
        p.name.includes(q) ||
        p.title.toLowerCase().includes(q) ||
        p.aliases.some((a) => a.includes(q)),
    );
  }, [pages, filter]);

  async function open(name: string) {
    setError(null);
    setWarnings([]);
    try {
      setSelected(await api.getKbPage(name));
      setMode({ kind: "view" });
    } catch (err) {
      fail(err);
    }
  }

  async function save() {
    if (mode.kind !== "edit") return;
    if (!reason.trim()) {
      setError(t("kb.reasonNeeded"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const name = mode.isNew ? undefined : selected?.name;
      const r = await api.writeKbChange(reason.trim(), [
        { name, text: mode.text },
      ]);
      setWarnings(r.warnings);
      setReason("");
      setTick((n) => n + 1);
      const written = r.change?.pages[0]?.name ?? name;
      if (written) await open(written);
      else setMode({ kind: "view" });
      setWarnings(r.warnings);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!selected) return;
    if (!reason.trim()) {
      setError(t("kb.reasonNeeded"));
      return;
    }
    if (!(await askConfirm(t("kb.confirmDelete", { name: selected.name }))))
      return;
    setBusy(true);
    try {
      await api.writeKbChange(reason.trim(), [
        { name: selected.name, delete: true },
      ]);
      setReason("");
      setSelected(null);
      setMode({ kind: "view" });
      setTick((n) => n + 1);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function restore(change: KbChangeEntry) {
    if (!(await askConfirm(t("kb.confirmRestore", { id: change.id })))) return;
    setBusy(true);
    try {
      const r = await api.restoreKbChange(change.id);
      setWarnings(r.warnings);
      setTick((n) => n + 1);
      if (selected) {
        try {
          setSelected(await api.getKbPage(selected.name));
        } catch {
          setSelected(null);
        }
      }
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  const today = new Date().toISOString().slice(0, 10);

  return (
    <section className="kb-page" data-testid="kb-page">
      <h1>{t("kb.title")}</h1>
      <p className="muted small">{t("kb.hint")}</p>
      {pages && pages.length > 0 && (
        <input
          type="search"
          className="kb-filter"
          value={filter}
          placeholder={t("kb.filter")}
          aria-label={t("kb.filter")}
          onChange={(e) => setFilter(e.target.value)}
        />
      )}
      <div className="row-actions">
        <button
          type="button"
          onClick={() => {
            setSelected(null);
            setError(null);
            setMode({ kind: "edit", text: pageTemplate(today), isNew: true });
          }}
        >
          {t("kb.newPage")}
        </button>
        <button
          type="button"
          onClick={() => {
            setAllHistory(true);
            setMode({ kind: "history" });
          }}
        >
          {t("kb.allChanges")}
        </button>
      </div>
      {error && (
        <p className="warn-text" role="alert">
          {error}
        </p>
      )}
      {warnings.map((w) => (
        <p key={w} className="muted small" data-testid="kb-warning">
          {w}
        </p>
      ))}
      {pages?.length === 0 && mode.kind === "view" && (
        <p className="empty">{t("kb.empty")}</p>
      )}
      <div className="kb-layout">
        <nav className="kb-list" aria-label={t("kb.title")} hidden={!pages?.length}>
          {KINDS.map((kind) => {
            const ofKind = shown.filter((p) => p.kind === kind);
            if (!ofKind.length) return null;
            return (
              <div key={kind}>
                <h3>{t(`kb.kind.${kind}`)}</h3>
                <ul className="plain-list">
                  {ofKind.map((p) => (
                    <li key={p.name}>
                      <button
                        type="button"
                        className="link"
                        aria-current={
                          selected?.name === p.name ? "true" : undefined
                        }
                        onClick={() => void open(p.name)}
                        title={p.title}
                      >
                        {p.name}
                      </button>
                      {p.stale && (
                        <span className="muted small" title={t("kb.staleHint")}>
                          {" "}
                          · {t("kb.stale")}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
        </nav>
        <div className="kb-main">
          {mode.kind === "edit" && (
            <div data-testid="kb-editor">
              <textarea
                value={mode.text}
                rows={24}
                style={{ width: "100%", fontFamily: "monospace" }}
                aria-label={t("kb.text")}
                onChange={(e) => setMode({ ...mode, text: e.target.value })}
              />
              <div className="row-actions">
                <input
                  type="text"
                  value={reason}
                  maxLength={500}
                  placeholder={t("kb.reason")}
                  aria-label={t("kb.reason")}
                  onChange={(e) => setReason(e.target.value)}
                />
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void save()}
                >
                  {t("kb.save")}
                </button>
                <button type="button" onClick={() => setMode({ kind: "view" })}>
                  {t("kb.cancel")}
                </button>
                {!mode.isNew && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void remove()}
                  >
                    {t("kb.delete")}
                  </button>
                )}
              </div>
            </div>
          )}
          {mode.kind === "view" && selected && (
            <article data-testid="kb-view">
              <h2>{selected.title}</h2>
              <p className="muted small">
                {t(`kb.kind.${selected.kind}`, { defaultValue: selected.kind })}{" "}
                ·{" "}
                {t(`kb.verified.${selected.verified_how}`, {
                  defaultValue: selected.verified_how,
                  day: selected.verified_on ?? "",
                })}{" "}
                · v{selected.version}
                {selected.aliases.length > 0 && (
                  <>
                    {" "}
                    · {t("kb.aliases")}: {selected.aliases.join(", ")}
                  </>
                )}
              </p>
              {(selected.depends_on.length > 0 ||
                selected.dependents.length > 0) && (
                <p className="small">
                  {selected.depends_on.length > 0 && (
                    <>
                      {t("kb.dependsOn")}:{" "}
                      {selected.depends_on.map((d, i) => (
                        <Fragment key={d}>
                          {i > 0 && ", "}
                          <button
                            type="button"
                            className="link"
                            onClick={() => void open(d)}
                          >
                            {d}
                          </button>
                        </Fragment>
                      ))}{" "}
                    </>
                  )}
                  {selected.dependents.length > 0 && (
                    <>
                      {t("kb.dependents")}:{" "}
                      {selected.dependents.map((d, i) => (
                        <Fragment key={d}>
                          {i > 0 && ", "}
                          <button
                            type="button"
                            className="link"
                            onClick={() => void open(d)}
                          >
                            {d}
                          </button>
                        </Fragment>
                      ))}
                    </>
                  )}
                </p>
              )}
              <pre className="kb-text" style={{ whiteSpace: "pre-wrap" }}>
                {selected.text}
              </pre>
              <div className="row-actions">
                <button
                  type="button"
                  onClick={() =>
                    setMode({ kind: "edit", text: selected.text, isNew: false })
                  }
                >
                  {t("kb.edit")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAllHistory(false);
                    setMode({ kind: "history" });
                  }}
                >
                  {t("kb.history")}
                </button>
              </div>
            </article>
          )}
          {mode.kind === "view" && !selected && pages && pages.length > 0 && (
            <p className="muted small">{t("kb.pick")}</p>
          )}
          {mode.kind === "history" && (
            <div data-testid="kb-history">
              <h2>
                {allHistory || !selected
                  ? t("kb.allChanges")
                  : t("kb.historyOf", { name: selected.name })}
              </h2>
              <button type="button" onClick={() => setMode({ kind: "view" })}>
                {t("kb.back")}
              </button>
              {history?.length === 0 && (
                <p className="muted small">{t("kb.noChanges")}</p>
              )}
              <ul className="history-list">
                {(history ?? []).map((c) => (
                  <li key={c.id} data-testid="kb-change">
                    <details>
                      <summary>
                        <code>#{c.id}</code>{" "}
                        {c.at && (
                          <time dateTime={c.at}>
                            {formatDateTime(c.at, i18n.language) ?? c.at}
                          </time>
                        )}{" "}
                        <strong>
                          {t(`kb.changeKind.${c.kind}`, {
                            defaultValue: c.kind,
                          })}
                        </strong>{" "}
                        {t("kb.by", { name: c.author })}
                        <span className="muted"> – {c.reason}</span>{" "}
                        <span className="muted small">
                          ({c.pages.map((p) => p.name).join(", ")})
                        </span>
                      </summary>
                      {c.pages.map((p) => (
                        <div key={p.name}>
                          <h3>
                            {p.name} v{p.version}
                            {p.deleted && ` · ${t("kb.deleted")}`}
                            {p.created && ` · ${t("kb.created")}`}
                          </h3>
                          <pre className="report-diff">
                            {p.diff.map((line, n) => (
                              <div key={n} className={lineClass(line)}>
                                {line}
                              </div>
                            ))}
                          </pre>
                        </div>
                      ))}
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void restore(c)}
                      >
                        {t("kb.restore")}
                      </button>
                    </details>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
