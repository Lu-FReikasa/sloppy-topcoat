import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { formatDateTime } from "../format";
import type { CoreSystemRules, SystemRulesVersion } from "../types";

interface Props {
  api: ApiClient;
  rules: CoreSystemRules[];
  admin: boolean;
  onChanged: () => void;
  onError: (err: unknown) => void;
}

/** The fixed rule block (evidence discipline): everybody reads it, only an admin changes it (a
 *  new version each time); the assistant never can. The history shows the earlier texts; one of them
 *  goes back into the form, and counts once it is saved. */
export function SystemRules({ api, rules, admin, onChanged, onError }: Props) {
  const { t, i18n } = useTranslation();
  const [editing, setEditing] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [history, setHistory] = useState<{ lang: string; versions: SystemRulesVersion[] } | null>(null);

  async function toggleHistory(lang: "en" | "de") {
    if (history?.lang === lang) {
      setHistory(null);
      return;
    }
    try {
      setHistory({ lang, versions: await api.systemRulesVersions(lang) });
    } catch (err) {
      onError(err);
    }
  }

  async function save(lang: "en" | "de") {
    try {
      await api.putSystemRules(lang, text.trim());
      setEditing(null);
      setHistory(null); // it lacks the version just saved
      onChanged();
    } catch (err) {
      onError(err);
    }
  }

  return (
    <section className="core-slice" aria-label={t("instructions.system.heading")}>
      <h2>{t("instructions.system.heading")}</h2>
      <p className="muted small">
        {admin ? t("instructions.system.adminNote") : t("instructions.system.readOnly")}
      </p>
      <ul className="core-items">
        {rules.map((r) => (
          <li key={r.id} className="core-item" data-testid="system-rules">
            <p className="muted small">
              {t(`instructions.system.lang.${r.lang}`)} ·{" "}
              {t("memory.version", { value: r.version })}
            </p>
            {editing === r.lang ? (
              <div className="stack">
                <textarea
                  autoFocus
                  value={text}
                  rows={8}
                  maxLength={3000}
                  aria-label={t("instructions.system.heading")}
                  onChange={(e) => setText(e.target.value)}
                />
                <div className="row-actions">
                  <button
                    type="button"
                    className="primary"
                    disabled={!text.trim()}
                    onClick={() => void save(r.lang)}
                  >
                    {t("instructions.save")}
                  </button>
                  <button type="button" onClick={() => setEditing(null)}>
                    {t("instructions.cancel")}
                  </button>
                </div>
              </div>
            ) : (
              <>
                <p className="core-text">{r.text}</p>
                <div className="row-actions">
                  {admin && (
                    <button
                      type="button"
                      disabled={editing !== null}
                      onClick={() => {
                        setEditing(r.lang);
                        setText(r.text);
                      }}
                    >
                      {t("instructions.edit")}
                    </button>
                  )}
                  <button type="button" onClick={() => void toggleHistory(r.lang)}>
                    {history?.lang === r.lang ? t("instructions.hideHistory") : t("instructions.history")}
                  </button>
                </div>
              </>
            )}
            {history?.lang === r.lang && (
              <ol className="history small" data-testid="system-history">
                {history.versions.map((v) => (
                  <li key={v.version}>
                    <span className="muted">
                      {t("memory.version", { value: v.version })} · {formatDateTime(v.created_at, i18n.language)}
                    </span>
                    <br />
                    <span className="core-text">{v.text}</span>
                    {admin && v.version !== r.version && (
                      <>
                        {" "}
                        <button
                          type="button"
                          disabled={editing !== null} // the open form holds a text of its own
                          onClick={() => {
                            setEditing(r.lang);
                            setText(v.text);
                          }}
                        >
                          {t("instructions.system.takeOver", { version: v.version })}
                        </button>
                      </>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
