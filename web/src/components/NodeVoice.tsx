import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { formatDateTime } from "../format";
import type { GpuProblem, VoiceInfo } from "../types";

/**
 * The GPU warning and the voice section of a node page (D127 speed plan): a node that lost its GPU
 * runs everything on the CPU without a word, and the voice models were nowhere to be seen.
 */

/** A red line when the node cannot use a GPU it should have; nothing otherwise. */
export function GpuProblemLine({
  problem,
}: {
  problem: GpuProblem | null | undefined;
}) {
  const { t } = useTranslation();
  if (!problem) return null;
  const text =
    problem.code === "no_gpu_for_backend"
      ? t("nodeVoice.gpuNoneForBackend")
      : t("nodeVoice.gpuDetectionFailed");
  return (
    <p className="error" role="alert" data-testid="node-gpu-problem">
      {text} <span className="small">({problem.message})</span>
    </p>
  );
}

function Names({ names, empty }: { names: readonly string[]; empty: string }) {
  if (names.length === 0) return <span className="muted">{empty}</span>;
  return (
    <>
      {names.map((n) => (
        <span className="fact-item" key={n}>
          {n}
        </span>
      ))}
    </>
  );
}

/** What runs now: the dialogue worker's state in one sentence. */
function dialogueNow(
  d: NonNullable<VoiceInfo["dialogue"]>,
  t: TFunction,
  locale: string,
): string {
  const since = formatDateTime(d.since ?? null, locale) ?? "";
  const until = formatDateTime(d.warm_until ?? null, locale) ?? "";
  const voice = d.voice ?? t("nodeVoice.modelsOwnVoice");
  switch (d.state) {
    case "talking":
      return t("nodeVoice.stateTalking", {
        since,
        voice,
        model: d.model ?? "",
      });
    case "warm":
      return t("nodeVoice.stateWarm", { until, model: d.model ?? "" });
    case "loading":
      return t("nodeVoice.stateLoading", { model: d.model ?? "" });
    default:
      return t("nodeVoice.stateOff");
  }
}

/** The voice models of the node and what runs now; nothing when voice is off there. */
export function VoiceSection({
  voice,
}: {
  voice: VoiceInfo | null | undefined;
}) {
  const { t, i18n } = useTranslation();
  if (!voice) return null;
  const none = t("nodeVoice.none");
  const notInstalled = t("nodeVoice.notInstalled");
  const { transcribe, speak, dialogue } = voice;
  return (
    <section data-testid="node-voice">
      <h2>{t("nodeVoice.heading")}</h2>
      {dialogue && (
        <p
          className={dialogue.state === "off" ? "muted" : undefined}
          data-testid="node-voice-now"
        >
          {dialogueNow(dialogue, t, i18n.language)}
        </p>
      )}
      <dl className="facts">
        {transcribe && (
          <>
            <dt>{t("nodeVoice.transcribe")}</dt>
            <dd>
              <Names names={transcribe.models} empty={none} />
              {!transcribe.installed && (
                <span className="warn-text"> {notInstalled}</span>
              )}
              {transcribe.backend && (
                <span className="muted small"> ({transcribe.backend})</span>
              )}
            </dd>
          </>
        )}
        {speak && (
          <>
            <dt>{t("nodeVoice.speak")}</dt>
            <dd>
              <Names names={speak.voices} empty={none} />
              {!speak.installed && (
                <span className="warn-text"> {notInstalled}</span>
              )}
            </dd>
          </>
        )}
        {dialogue && (
          <>
            <dt>{t("nodeVoice.dialogue")}</dt>
            <dd>
              <Names names={dialogue.models} empty={none} />
              {!dialogue.installed && (
                <span className="warn-text"> {notInstalled}</span>
              )}
              {dialogue.backend && (
                <span className="muted small">
                  {" "}
                  ({dialogue.backend}
                  {dialogue.device && dialogue.device !== "auto"
                    ? `, ${dialogue.device}`
                    : ""}
                  )
                </span>
              )}
            </dd>
            <dt>{t("nodeVoice.dialogueVoices")}</dt>
            <dd>
              <Names names={dialogue.voices} empty={none} />
            </dd>
            {dialogue.warm_ttl_seconds !== undefined && (
              <>
                <dt>{t("nodeVoice.warmTime")}</dt>
                <dd>
                  {dialogue.warm_ttl_seconds === 0
                    ? t("nodeVoice.warmNever")
                    : t("nodeVoice.warmMinutes", {
                        count: Math.round(dialogue.warm_ttl_seconds / 60),
                      })}
                </dd>
              </>
            )}
          </>
        )}
      </dl>
    </section>
  );
}
