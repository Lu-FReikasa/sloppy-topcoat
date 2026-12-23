import { useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { WebMicrophone, WebPlayer } from "./audio";
import { WsVoiceLink } from "./link";
import { LiveTalk, type LiveSnapshot, type LiveTarget } from "./live";
import { VoiceDepsContext } from "./usePushToTalk";
import type { VoiceDeps } from "./controller";

function realDeps(api: ApiClient): VoiceDeps {
  const { url, token } = api.voiceSocket();
  return { link: new WsVoiceLink(url, token), mic: new WebMicrophone(), player: new WebPlayer() };
}

const OFF: LiveSnapshot = { state: "off", problem: null, agent: null, speaker: null, asked: false, diag: [] };

interface LiveTalkHandle extends LiveSnapshot {
  /** A node holds live dialogues for this person: the switch is offered only then. */
  available: boolean;
  toggle: () => void;
  /** Start at once with this target (a conversation the page has just made, V5). */
  startWith: (target: LiveTarget) => void;
}

/** Live mode for one page (#251); `onSaid` hears that the hub wrote a line of the transcript.
 *  `warmOnOpen`: the page is about talking (the Voice page), so the node loads its dialogue model
 *  as soon as live mode is offered (D127 speed plan). */
export function useLiveTalk(
  api: ApiClient,
  target: LiveTarget,
  onSaid: () => void,
  warmOnOpen = false,
): LiveTalkHandle {
  const makeDeps = useContext(VoiceDepsContext) ?? realDeps;
  const [can, setCan] = useState(false);
  useEffect(() => {
    let live = true;
    const ask = async () => {
      try {
        const status = await api.voiceStatus();
        if (live) setCan(status.dialogue === true);
      } catch {
        if (live) setCan(false);
      }
    };
    void ask();
    return () => {
      live = false;
    };
  }, [api]);

  const saidRef = useRef(onSaid);
  const targetRef = useRef(target);
  useLayoutEffect(() => {
    saidRef.current = onSaid;
    targetRef.current = target;
  });

  const [talk, setTalk] = useState<LiveTalk | null>(null);
  useEffect(() => {
    if (!can) return;
    const made = new LiveTalk(makeDeps(api), targetRef.current, () => saidRef.current());
    if (warmOnOpen) made.warm();
    setTalk(made);
    return () => {
      made.dispose();
      setTalk(null);
    };
  }, [api, can, makeDeps, warmOnOpen]);
  // in the commit, not after it: the switch is enabled in the same commit that brings the chat,
  // and a click before a later passive effect would start the dialogue in no chat
  useLayoutEffect(() => {
    talk?.retarget(targetRef.current);
  });

  const snapshot = useSyncExternalStore(talk?.subscribe ?? noSubscribe, () => talk?.state ?? OFF);
  return {
    ...snapshot,
    available: talk !== null,
    toggle: () => talk?.toggle(),
    startWith: (next) => {
      targetRef.current = next;
      talk?.retarget(next);
      talk?.start();
    },
  };
}

const noSubscribe = () => () => undefined;

/** The switch of live mode next to the microphone key, and while it is on the headphones hint. */
export function LiveTalkButton({ live, disabled }: { live: LiveTalkHandle; disabled?: boolean }) {
  const { t } = useTranslation();
  if (!live.available) return null;
  const on = live.state !== "off";
  return (
    <>
      <button
        type="button"
        className={`voice-live voice-live-${live.state}`}
        aria-pressed={on}
        aria-label={on ? t("voice.live.stop") : t("voice.live.start")}
        title={on ? t("voice.live.stop") : t("voice.live.startHint")}
        disabled={disabled && !on}
        onClick={live.toggle}
      >
        {t("voice.live.label")}
      </button>
      <span className="sr-only" role="status">
        {live.state === "off" ? "" : t(`voice.live.state.${live.state}`)}
      </span>
    </>
  );
}

/** Under the composer while live mode is on: the model hears the loudspeakers. Or what went wrong. */
export function LiveTalkLine({ live }: { live: LiveTalkHandle }) {
  const { t } = useTranslation();
  if (live.problem) {
    return (
      <p className="voice-problem error" role="alert">
        {t(`voice.problem.${live.problem}`)}
      </p>
    );
  }
  if (live.state === "off") return null;
  const agent = live.agent;
  return (
    <>
      <p className="voice-live-hint muted small">{t("voice.live.headphones")}</p>
      {agent && (
        <p className="voice-live-agent muted small" role="status">
          {agent.background === "moved"
            ? t("voice.live.agentBackground")
            : agent.error
              ? t("voice.live.agentFailed")
              : agent.background === "done"
                ? t("voice.live.agentLate")
                : agent.firstWordMs === null
                  ? t("voice.live.agentSilent")
                  : t("voice.live.agentAnswered", { seconds: (agent.firstWordMs / 1000).toFixed(1) })}
          {agent.card && ` ${t("voice.live.agentCard")}`}
        </p>
      )}
    </>
  );
}
