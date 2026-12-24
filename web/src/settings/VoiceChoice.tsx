import { useContext, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import type { VoiceDeps } from "../voice/controller";
import { realDeps, VoiceDepsContext } from "../voice/usePushToTalk";

/** Which of the nodes' voices speaks to this person. A choice counts at once (from the next spoken
 *  answer on), and "Listen" says one sentence in the voice chosen here, also when a persona has one of its own. */
export function VoiceChoice({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const makeDeps = useContext(VoiceDepsContext) ?? realDeps;
  const [voices, setVoices] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string | null>(null); // null = not read yet
  const [busy, setBusy] = useState<"saving" | "speaking" | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const deps = useRef<VoiceDeps | null>(null);

  useEffect(() => {
    let live = true;
    const read = async () => {
      const [names, prefs] = await Promise.allSettled([api.voiceNames(), api.uiPrefs()]);
      if (!live) return;
      if (names.status === "fulfilled") setVoices(names.value);
      setChosen(prefs.status === "fulfilled" ? (prefs.value.voice ?? "") : "");
    };
    void read();
    return () => {
      live = false;
      deps.current?.player.stop();
      deps.current?.link.close();
      deps.current = null;
    };
  }, [api]);

  const run = async (what: "saving" | "speaking", work: () => Promise<void>) => {
    setError(null);
    setSaved(false);
    setBusy(what);
    try {
      await work();
    } catch (err) {
      if (!(err instanceof UnauthorizedError)) setError(describeError(toActionError(err), t, i18n));
    }
    setBusy(null);
  };
  const choose = (voice: string) =>
    run("saving", async () => {
      setChosen((await api.putUiPrefs({ voice })).voice ?? "");
      setSaved(true);
    });
  const listen = () =>
    run("speaking", async () => {
      const { link, player } = (deps.current ??= makeDeps(api));
      const plays: Promise<void>[] = [];
      const voice = chosen ?? "";
      await link.speak(t("voiceChoice.sample"), { voice }, (wav) => plays.push(player.play(wav))).done;
      await Promise.all(plays);
    });

  // a voice of a node that is off now is still the person's choice
  const names = chosen && !voices.includes(chosen) ? [chosen, ...voices] : voices;
  return (
    <section className="form settings-section card" data-setting="assistant-voice">
      <header className="settings-section-head">
        <h2>{t("voiceChoice.heading")}</h2>
        <span className="scope-badge scope-personal">{t("settings.scopePersonal")}</span>
      </header>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <label>
        <span>{t("voiceChoice.label")}</span>
        <select
          value={chosen ?? ""}
          disabled={chosen === null || busy !== null}
          onChange={(e) => void choose(e.target.value)}
        >
          <option value="">{t("voiceChoice.default")}</option>
          {names.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </label>
      <p className="muted small">{t("voiceChoice.hint")}</p>
      <div className="settings-save">
        <button type="button" disabled={chosen === null || busy !== null} onClick={() => void listen()}>
          {t(busy === "speaking" ? "voiceChoice.speaking" : "voiceChoice.listen")}
        </button>
        {saved && (
          <span className="saved small" role="status">
            {t("settings.saved")}
          </span>
        )}
      </div>
    </section>
  );
}
