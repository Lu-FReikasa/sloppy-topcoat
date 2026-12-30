import { useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { WebMicrophone, WebPlayer } from "./audio";
import { WsVoiceLink } from "./link";
import { LiveTalk, type LiveSnapshot, type LiveTarget } from "./live";
import { ShownContext } from "./shown";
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
  /** Start or hang up. `prepare` makes the target of a talk that starts (the page's new
   *  conversation, V5); `null` = it could not. */
  toggle: (prepare?: () => Promise<LiveTarget | null>) => void;
  /** The talk needs this sleeping node: the person is asked whether to wake it. */
  asleep: string | null;
  /** The node that is being woken for the talk that starts. */
  waking: string | null;
  /** The answer to that question: wake it and start, or leave it. */
  answerWake: (yes: boolean) => void;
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

  // no microphone stays open out of sight: a hidden window hangs up, as a closed one does
  const shown = useContext(ShownContext);
  const shownRef = useRef(shown);
  useLayoutEffect(() => {
    shownRef.current = shown;
    if (!shown) talk?.stop();
  }, [shown, talk]);

  const snapshot = useSyncExternalStore(talk?.subscribe ?? noSubscribe, () => talk?.state ?? OFF);
  // the talk of this moment: the answers below come later than the click they belong to
  const talkRef = useRef<LiveTalk | null>(null);
  useLayoutEffect(() => {
    talkRef.current = talk;
  }, [talk]);
  // the question belongs to the conversation of its click: in another one its yes would start the
  // talk there (or, on the Voice page, make a second new one)
  const [question, setQuestion] = useState<WakeAsked | null>(null);
  const asleep = question && question.chat === target.conversationId ? question.node : null;
  const [waking, setWaking] = useState<string | null>(null);
  const prepared = useRef<Prepare | undefined>(undefined);
  const opener = useRef<Element | null>(null); // what had the focus at the click
  const busy = useRef(false); // a second click while the first one is still being worked on

  const once = async (work: () => Promise<void>) => {
    if (busy.current) return;
    busy.current = true;
    try {
      await work();
    } finally {
      busy.current = false;
    }
  };
  const start = async (prepare: Prepare | undefined) => {
    if (prepare) {
      const next = await prepare();
      if (!next) return;
      targetRef.current = next;
      talkRef.current?.retarget(next);
    }
    if (shownRef.current) talkRef.current?.start();
  };
  return {
    ...snapshot,
    available: talk !== null,
    asleep,
    waking: snapshot.state === "connecting" ? waking : null,
    toggle: (prepare) => {
      if (snapshot.state !== "off") {
        talk?.stop();
        return;
      }
      if (busy.current) return;
      setQuestion(null); // it is asked anew: an answer to the old one would cross the new one
      opener.current = document.activeElement;
      void once(async () => {
        const chat = targetRef.current.conversationId;
        const node = await sleepingNode(api);
        if (targetRef.current.conversationId !== chat) return; // another one was opened meanwhile
        setWaking(null);
        setQuestion(node === null ? null : { node, chat });
        prepared.current = prepare;
        if (node === null) await start(prepare);
      });
    },
    answerWake: (yes) => {
      setQuestion(null);
      // the pressed button goes with the question: back to the key that asked, not to the page
      if (opener.current instanceof HTMLElement) opener.current.focus();
      if (!yes || asleep === null) return;
      setWaking(asleep);
      void once(() => start(prepared.current));
    },
  };
}

interface WakeAsked {
  node: string;
  chat: string | undefined;
}

type Prepare = () => Promise<LiveTarget | null>;

/** The node a talk would have to wake now, asked at the click: it may have fallen asleep since the
 *  page opened. Without an answer the talk is tried; it says itself what is wrong. */
async function sleepingNode(api: ApiClient): Promise<string | null> {
  try {
    return (await api.voiceStatus()).asleep ?? null;
  } catch {
    return null;
  }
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
        onClick={() => live.toggle()}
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
  if (live.asleep) return <WakeQuestion node={live.asleep} onAnswer={live.answerWake} />;
  if (live.problem) {
    return (
      <p className="voice-problem error" role="alert">
        {t(`voice.problem.${live.problem}`)}
      </p>
    );
  }
  if (live.state === "off") return null;
  if (live.waking) {
    return (
      <p className="voice-live-hint muted small" role="status">
        {t("voice.live.waking", { node: live.waking })}
      </p>
    );
  }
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

/** Live needs a node that sleeps: waking a machine is the person's decision (Lu, 2026-12-23). */
function WakeQuestion({ node, onAnswer }: { node: string; onAnswer: (yes: boolean) => void }) {
  const { t } = useTranslation();
  const question = t("voice.live.asleep", { node });
  return (
    <div
      className="voice-wake"
      role="alertdialog"
      aria-label={question}
      data-esc-first="focus"
      onKeyDown={(e) => {
        // the Enter still held down from the Live key must not answer the question
        if (e.repeat && e.key === "Enter") e.preventDefault();
        if (e.key !== "Escape") return;
        e.stopPropagation(); // it answers this question, the window stays open
        onAnswer(false);
      }}
    >
      <p>{question}</p>
      <button type="button" className="primary" autoFocus onClick={() => onAnswer(true)}>
        {t("voice.live.wake")}
      </button>
      <button type="button" onClick={() => onAnswer(false)}>
        {t("voice.live.dontWake")}
      </button>
    </div>
  );
}
