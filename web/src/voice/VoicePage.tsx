import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { HandoffCard } from "../chat/HandoffCard";
import { Markdown } from "../chat/Markdown";
import { OriginList, originsOf } from "../chat/OriginList";
import { ReportCardView } from "../chat/ReportCard";
import { describeError, toActionError } from "../errors";
import { formatDateTime } from "../format";
import { Figure } from "../persona/Figure";
import { assistantFigure, useFigures } from "../persona/figures";
import { requestOpen } from "../layout/intent";
import type { ChatMessage, Conversation, ConversationDetail, Persona } from "../types";
import { voiceDoing } from "./doing";
import type { DiagEvent } from "./link";
import { LiveTalkLine, useLiveTalk } from "./useLiveTalk";
import "./voice.css";
import type { Translate } from "../i18n/translate";

interface Props {
  api: ApiClient;
  isAdmin: boolean;
  /** the voice conversation to open (a link from a list) */
  id?: string;
}

/** Pixels from the transcript's end that still count as "at the end" (rounding, a half line). */
const END_SLACK = 24;

/** "de" of "de-DE": the language the speech model is asked for. */
const LANGUAGE_CODE = 2;

/** The lines of a voice conversation that are shown: what was said and the cards it raised. */
function shown(m: ChatMessage): boolean {
  const kind = m.kind ?? "say";
  return kind === "say" || kind === "report" || kind === "handoff" || kind === "reaction";
}

/**
 * Voice (D127 "One conversation", V5): talking with the assistant has a place of its own. A voice
 * conversation is a chat (the chat's assistant and its rights) kept apart by its channel, so the
 * list here holds only these, and the chat lists mark them with a microphone.
 *
 * One main action: the big Talk / Stop key. Who speaks shows beside it (the person, the persona or
 * both: live talk is full duplex), the transcript grows below with the cards the assistant raised
 * (a spoken yes never confirms one, D15/D83: they wait for a click here). An admin also sees the
 * dialogue's diagnostics (#438): routes and timings, never anything that was said.
 */
export function VoicePage({ api, isAdmin, id }: Props) {
  const { t, i18n } = useTranslation();
  const [chats, setChats] = useState<Conversation[] | null>(null);
  const [current, setCurrent] = useState<string | null>(id ?? null);
  const [read, setRead] = useState<ConversationDetail | null>(null);
  // counts the reasons to read the conversation again (a written line, the end of a talk)
  const [tick, setTick] = useState(0);
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [persona, setPersona] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const transcript = useRef<HTMLDivElement>(null);
  // the transcript shows its end (it follows new lines); set by the person's own scrolling
  const atEnd = useRef(true);
  // a Talk key pressed again while its conversation is still being made starts nothing more
  const making = useRef(false);

  const fail = useCallback(
    (err: unknown) => {
      if (!(err instanceof UnauthorizedError)) setError(describeError(toActionError(err), t, i18n));
    },
    [t, i18n],
  );


  useEffect(() => {
    let alive = true;
    api.personas().then(
      (lib) => {
        if (!alive) return;
        const usable = [...lib.own, ...lib.templates].filter((p) => p.status === "active");
        setPersonas(usable);
        setPersona((p) => p || lib.default_id || usable[0]?.id || "");
      },
      () => alive && setPersonas([]),
    );
    return () => {
      alive = false;
    };
  }, [api]);

  const language = (i18n.language || "de").slice(0, LANGUAGE_CODE);
  const live = useLiveTalk(
    api,
    { conversationId: current ?? undefined, language },
    () => setTick((n) => n + 1),
    true,
  );
  const talking = live.state !== "off";
  const doing = voiceDoing(live);
  const figures = useFigures(api);

  // read again on every written line, when the agent answered (a report, a card comes with it)
  // and when a talk ends (its last lines)
  const agent = live.agent;
  useEffect(() => {
    if (!current) return;
    let alive = true;
    api.getConversation(current).then((d) => alive && setRead(d), (err) => alive && fail(err));
    return () => {
      alive = false;
    };
  }, [api, current, fail, tick, agent, talking]);
  const detail = read?.id === current ? read : null;
  // the list again when a talk starts or ends: a new conversation gets its title from what was said
  useEffect(() => {
    api.listConversations(undefined, "voice").then(setChats, fail);
  }, [api, fail, talking]);

  const lines = useMemo(() => (detail?.messages ?? []).filter(shown), [detail]);
  // the transcript scrolls to its end by itself, never the page: on a phone the page would carry the
  // Talk key out of view (a block body: an effect returns nothing)
  useEffect(() => {
    const log = transcript.current;
    if (log) log.scrollTop = log.scrollHeight;
    atEnd.current = true;
  }, [lines.length]);
  // something below the transcript took room (the admin's details): keep its end in view
  const keepEnd = useCallback(() => {
    const log = transcript.current;
    if (log && atEnd.current) log.scrollTop = log.scrollHeight;
  }, []);

  async function create(): Promise<string | null> {
    try {
      const conv = await api.createConversation({ channel: "voice", persona_ref: persona || null });
      setError(null);
      setChats((list) => [conv, ...(list ?? [])]);
      setCurrent(conv.id);
      return conv.id;
    } catch (err) {
      fail(err);
      return null;
    }
  }

  async function talk() {
    if (talking || current) {
      live.toggle();
      return;
    }
    if (making.current) return;
    making.current = true;
    try {
      const made = await create();
      if (made) live.startWith({ conversationId: made, language });
    } finally {
      making.current = false;
    }
  }

  // the figure of the talk's persona, else the first one offered, as at a window (Clipper)
  const speaks = detail?.persona_ref ?? persona;
  const figure = assistantFigure(figures, personas.find((p) => p.id === speaks)?.key ?? null);

  // the persona is its tone; it is named as the person calls it (Settings › Assistant)
  const assistantName = t("voice.page.assistant");

  return (
    <section className="voice-page" aria-label={t("voice.page.title")}>
      <aside className="voice-side">
        <div className="voice-new">
          <label className="voice-persona">
            <span className="small muted">{t("voice.page.persona")}</span>
            <select value={persona} onChange={(e) => setPersona(e.target.value)} disabled={personas.length === 0}>
              {personas.length === 0 && <option value="">{t("voice.page.noPersona")}</option>}
              {personas.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={() => void create()} disabled={talking}>
            {t("voice.page.new")}
          </button>
        </div>
        <h2 className="voice-side-head small muted">{t("voice.page.list")}</h2>
        {chats === null && <p className="muted small">{t("app.loading")}</p>}
        {chats?.length === 0 && (
          <p className="muted small">{t(live.available ? "voice.page.none" : "voice.page.noneOff")}</p>
        )}
        {chats !== null && chats.length > 0 && (
          <ul className="voice-list">
            {chats.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  aria-current={c.id === current ? "true" : undefined}
                  disabled={talking && c.id !== current}
                  onClick={() => setCurrent(c.id)}
                >
                  <span className="voice-list-title">{c.title || t("chat.untitled")}</span>
                  <span className="muted small">{formatDateTime(c.updated_at, i18n.language)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </aside>

      <div className="voice-stage">
        <header className="voice-head">
          {/* two lines at most (the Talk key and the transcript need the room); whole on hover */}
          <h1 title={detail?.title || undefined}>
            {detail?.title || (current ? t("chat.untitled") : t("voice.page.title"))}
          </h1>
          {current && (
            <button
              type="button"
              className="link"
              onClick={() => requestOpen({ module: "page.chat", props: { id: current } })}
            >
              {t("voice.page.openText")}
            </button>
          )}
        </header>

        <div className="voice-control">
          <Speaking who="you" label={t("voice.page.you")} speaker={live.speaker} on={talking} />
          <button
            type="button"
            className={`voice-talk primary voice-talk-${live.state}`}
            aria-pressed={talking}
            disabled={!live.available}
            onClick={() => void talk()}
          >
            <span className="voice-talk-sign" aria-hidden="true" />
            {talking ? t("voice.page.stop") : t("voice.page.talk")}
          </button>
          <Speaking who="assistant" label={assistantName} speaker={live.speaker} on={talking} />
        </div>
        <div className="voice-now">
          {/* the figure does what the line beside it says */}
          {figure && (
            <div aria-hidden="true">
              <Figure figure={figure} mood={doing.mood} act={doing.act} seed={lines.length} />
            </div>
          )}
          <p className="voice-status small muted" role="status">
            {statusText(live, current !== null, assistantName, t)}
          </p>
        </div>
        <LiveTalkLine live={live} />
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}

        <div
          className="voice-transcript"
          role="log"
          aria-label={t("voice.page.transcript")}
          ref={transcript}
          onScroll={(e) => {
            const log = e.currentTarget;
            atEnd.current = log.scrollHeight - log.scrollTop - log.clientHeight < END_SLACK;
          }}
        >
          {current && detail && lines.length === 0 && <p className="muted">{t("voice.page.empty")}</p>}
          {lines.map((m) => (
            <Line key={m.id} message={m} api={api} persona={assistantName} you={t("voice.page.you")} />
          ))}
        </div>

        {isAdmin && <Details events={live.diag} onToggle={keepEnd} />}
      </div>
    </section>
  );
}

type T = Translate;

/** The line under the Talk key: why it cannot start, that it starts, or who speaks. */
function statusText(
  live: { available: boolean; state: string; speaker: string | null },
  chosen: boolean,
  persona: string,
  t: T,
): string {
  if (!live.available) return t("voice.page.unavailable");
  if (live.state === "connecting") return t("voice.live.state.connecting");
  if (live.state === "on") return t(`voice.page.speaker.${live.speaker ?? "none"}`, { persona });
  return chosen ? t("voice.page.ready") : t("voice.page.startHint");
}

/** One side of the talk: lit while that side speaks (by shape and text too, not colour alone). */
function Speaking({
  who,
  label,
  speaker,
  on,
}: {
  who: "you" | "assistant";
  label: string;
  speaker: string | null;
  on: boolean;
}) {
  const lit = on && (speaker === who || speaker === "both");
  return (
    <div className={`voice-side-${who} voice-speaking${lit ? " is-lit" : ""}`} aria-hidden="true">
      <span className="voice-bars">
        <i />
        <i />
        <i />
      </span>
      <span className="voice-who">{label}</span>
    </div>
  );
}

function Line({
  message: m,
  api,
  persona,
  you,
}: {
  message: ChatMessage;
  api: ApiClient;
  persona: string;
  you: string;
}) {
  if (m.kind === "report" && m.report) {
    return (
      <div className="voice-card">
        {/* folded to its summary: what it prepared and asks to confirm stays open below it */}
        <ReportCardView card={m.report} api={api} folded />
      </div>
    );
  }
  if (m.kind === "handoff") return <HandoffCard message={m} api={api} />;
  const mine = m.role === "user";
  return (
    <div className={`voice-line ${mine ? "voice-line-you" : "voice-line-assistant"}`}>
      <span className="voice-line-who small muted">{mine ? you : persona}</span>
      {mine ? <p>{m.content}</p> : <Markdown text={m.content} />}
      <OriginList origins={originsOf(m)} />
    </div>
  );
}

/** The fields of a diagnostics event worth a column, in this order; the rest follows as k=v. */
const DIAG_FIRST = ["event", "n", "route", "reason", "speech_ms", "held_ms", "transcribe_ms", "first_word_ms"];

/** The dialogue's diagnostics for an admin (#438): routes and timings, never what was said. */
function Details({ events, onToggle }: { events: readonly DiagEvent[]; onToggle: () => void }) {
  const { t } = useTranslation();
  return (
    <details className="voice-details" onToggle={onToggle}>
      <summary>{t("voice.page.details")}</summary>
      {events.length === 0 ? (
        <p className="muted small">{t("voice.page.detailsNone")}</p>
      ) : (
        <ol className="voice-diag">
          {events.map((e, i) => (
            <li key={i}>
              <code>
                {[
                  ...DIAG_FIRST.filter((k) => e[k] !== undefined && e[k] !== null),
                  ...Object.keys(e).filter((k) => !DIAG_FIRST.includes(k) && k !== "dialogue"),
                ]
                  .map((k) => (k === "event" ? String(e[k]) : `${k}=${typeof e[k] === "object" ? JSON.stringify(e[k]) : String(e[k])}`))
                  .join("  ")}
              </code>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}
