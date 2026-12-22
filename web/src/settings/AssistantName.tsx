import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import {
  isAssistantName,
  MAX_ASSISTANT_NAME,
  setAssistantName,
  tidyAssistantName,
  useChosenAssistantName,
} from "../i18n/assistantName";

/** What the person calls the assistant: every text of the GUI that names it uses this name. The
 *  persona stays the tone it answers in. */
export function AssistantName({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const saved = useChosenAssistantName();
  // null = nothing typed: the field follows the saved name (it can change in another window)
  const [typed, setTyped] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);

  const text = typed ?? saved;
  const valid = isAssistantName(text);
  const dirty = tidyAssistantName(text) !== saved;

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!dirty || !valid || state === "saving") return;
    setError(null);
    setState("saving");
    try {
      const prefs = await api.putUiPrefs({ assistant_name: tidyAssistantName(text) });
      setAssistantName(prefs.assistant_name);
      setTyped(null);
      setState("saved");
    } catch (err) {
      setState("idle");
      if (!(err instanceof UnauthorizedError)) setError(describeError(toActionError(err), t, i18n));
    }
  };

  return (
    <form className="form settings-section card" onSubmit={(e) => void save(e)} data-setting="assistant-name">
      <header className="settings-section-head">
        <h2>{t("assistantName.heading")}</h2>
        <span className="scope-badge scope-personal">{t("settings.scopePersonal")}</span>
      </header>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <label>
        <span>{t("assistantName.label")}</span>
        <input
          type="text"
          value={text}
          maxLength={MAX_ASSISTANT_NAME}
          placeholder={t("assistantName.default")}
          autoComplete="off"
          aria-invalid={!valid}
          aria-describedby="assistant-name-hint"
          onChange={(e) => {
            setTyped(e.target.value);
            if (state === "saved") setState("idle");
          }}
        />
      </label>
      <p className={valid ? "muted small" : "error small"} id="assistant-name-hint">
        {valid ? t("assistantName.hint") : t("assistantName.invalid")}
      </p>
      <div className="settings-save">
        <button type="submit" className="primary" disabled={!dirty || !valid || state === "saving"}>
          {t("settings.save")}
        </button>
        {dirty ? (
          <span className="unsaved small" role="status">
            {t("settings.unsaved")}
          </span>
        ) : state === "saved" ? (
          <span className="saved small" role="status">
            {t("settings.saved")}
          </span>
        ) : null}
      </div>
    </form>
  );
}
