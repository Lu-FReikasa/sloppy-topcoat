import { announceConversations } from "../chat/openChats";
import { NEW_CHAT_EVENT } from "../chat/startChat";
import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { overlayOf } from "../desktop/state";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ThemeCardContext } from "../chat/ThemeCard";
import { ActivityTimeline } from "../chat/ActivityTimeline";
import { CheckControls } from "../chat/CheckControls";
import { ExportButtons } from "../chat/ExportButtons";
import { HandoffCard } from "../chat/HandoffCard";
import { CheckCardView, checkOpen, useChecks } from "../chat/CheckCards";
import { placeCards, useWorkCards, WorkCardView } from "../chat/WorkCards";
import { InternetSwitch, internetOn } from "../chat/InternetSwitch";
import { ScopeHint } from "../chat/ScopeHint";
import { ChatOrigin } from "../chat/ChatOrigin";
import { arrange } from "../chat/layout";
import { OriginList, originsOf } from "../chat/OriginList";
import { Markdown } from "../chat/Markdown";
import { RememberedNotes } from "../chat/MemoryNotes";
import { DoneSteps, ProgressLine } from "../chat/MessageView";
import {
  AkteProposal,
  chipsToShow,
  TurnChip,
  useTurnFilings,
} from "../akten/TurnAkte";
import { PreparedChanges } from "../chat/PreparedChanges";
import { TaskProposals } from "../chat/TaskProposals";
import { ResearchOffer } from "../chat/ResearchOffer";
import { ReportCardView } from "../chat/ReportCard";
import { ReviewNote, useReviewLights, useReviews } from "../chat/ReviewNote";
import { takePendingPrompt } from "../chat/pending";
import { useChat } from "../chat/useChat";
import {
  ImageAttachButton,
  ImageDraftStrip,
  MessageImages,
} from "../chat/ChatImages";
import {
  imageFiles,
  pastedImages,
  useImageDraft,
  type DraftImage,
} from "../chat/images";
import { useStickToBottom } from "../chat/useStickToBottom";
import { dayKey, dayLabel } from "../chat/time";
import { COMPOSE_EVENT, takeCompose } from "../desktop/compose";
import { requestShow, showFromInput } from "../files/bus";
import type {
  ActivityItem,
  ChatMessage,
  ChatSettings,
  ChatToolsOverview,
  ConversationSegment,
  ConversationSegments,
  ConversationThread,
  Quality,
  ThreadSection,
  ToolScope,
} from "../types";
import { EvidenceMark } from "./EvidenceMark";
import { IdleArt } from "./IdleArt";
import { Figure, moodOf } from "../persona/Figure";
import {
  assistantFigure,
  figureOfPersona,
  useDefaultPersonaKey,
  useFigures,
} from "../persona/figures";
import { FigureSlotContext } from "../persona/slot";
import { ChatNow } from "./ChatNow";
import { MessageLine } from "./MessageLine";
import { useLowRoom } from "./useLowRoom";
import { wakeTimeoutNodes } from "../errors";
import type { StreamError } from "../chat/state";
import type { TFunction } from "i18next";
import { MIN_LINES, useGrowingTextarea } from "./growTextarea";
import { PushToTalkButton, VoiceProblemLine } from "../voice/PushToTalkButton";
import { usePushToTalk } from "../voice/usePushToTalk";
import {
  LiveTalkButton,
  LiveTalkLine,
  useLiveTalk,
} from "../voice/useLiveTalk";
import { voiceDoing } from "../voice/doing";

/** What the user sees of the history: what was said, an emoji answer, the card of a request that
 *  was handed to the queue, and the result cards of checks (folded), not the run behind it. */
/** An activity note on the images of an answer (D125): `vision_routed` or `vision_blind`. */
function isVisionNote(item: ActivityItem): boolean {
  const event = item.data?.event;
  return (
    item.kind === "note" &&
    typeof event === "string" &&
    event.startsWith("vision_")
  );
}

export function visibleMessages(messages: ChatMessage[]): ChatMessage[] {
  return messages.filter((m) => {
    if (m.kind === "report") return !!m.report;
    if (m.kind === "handoff") return true;
    if (m.kind === "reaction") return m.content.trim() !== "";
    return (
      // a hand-over's dossier opens its chat as the request: shown like the person's message
      (m.kind === undefined ||
        m.kind === "say" ||
        m.kind === "handover_dossier") &&
      (m.content.trim() !== "" || m.error)
    );
  });
}

interface Props {
  api: ApiClient;
  /** What a conversation started here may use (a workspace's defaults, narrowed by the profile). */
  newChatScope?: ToolScope | null;
  /** The workspace (application) this window belongs to: it shows that application's conversation. */
  application?: string;
  /** A conversation to open instead of the newest one (a link from the shelf or the inbox). */
  conversationId?: string;
  /** Actions of the window around the conversation ("Hand over"): they sit in the conversation's
   *  header above the stream, so they never cover a message (#173). */
  headerActions?: ReactNode;
}

/** A conversation from before applications belongs to Chat. */
const DEFAULT_APPLICATION = "chat";

/** Where a new section starts in the visible history: the index of the first visible message
 *  that belongs to it, the summary of the section before, and how long the rest was. A section
 *  the user asked for ("new section") has no pause worth naming (under a minute). */
interface SectionBreak {
  index: number;
  summary: string | null;
  pauseMinutes: number;
}

/** The calm line under an answer that failed: a node woken for it that did not come gets its own
 *  (#102), everything else the general "try again". */
export function failedText(error: StreamError, t: TFunction): string {
  if (error.code === "node_taken") {
    // the hub's message starts with the node ("node-amd was taken by its owner ..."), answer.py
    const node = /^(\S+) was taken\b/.exec(error.message.trim())?.[1];
    return node ? t("talk.nodeTaken", { node }) : t("talk.failed");
  }
  if (error.code !== "wake_timeout") return t("talk.failed");
  const nodes = wakeTimeoutNodes(error.message);
  if (!nodes) return t("talk.wakeTimeoutAny");
  // the hub ends the wait as soon as one of them comes, so with several none came
  return t(nodes.includes(", ") ? "talk.wakeTimeoutMany" : "talk.wakeTimeout", {
    nodes,
  });
}

/** The line between a chat of the continuous conversation and the next one. */
function breakBetween(
  index: number,
  before: ThreadSection,
  nextStart: string,
  thread: ConversationThread | null,
): SectionBreak {
  const idle = thread?.idle_seconds ?? 0;
  const gap = (Date.parse(nextStart) - Date.parse(before.ended_at)) / 1000;
  return {
    index,
    summary: before.summary,
    pauseMinutes: idle > 0 && gap >= idle ? Math.round(gap / 60) : 0,
  };
}

export function sectionBreaks(
  messages: ChatMessage[],
  segments: ConversationSegment[],
  idleSeconds: number,
): SectionBreak[] {
  const out: SectionBreak[] = [];
  segments.forEach((seg, i) => {
    const before = segments[i - 1];
    if (!before) return;
    const index = messages.findIndex((m) => m.id >= seg.first_message_id);
    if (index <= 0) return;
    const gap =
      (Date.parse(seg.started_at) - Date.parse(before.ended_at)) / 1000;
    out.push({
      index,
      summary: before.summary,
      pauseMinutes: gap >= idleSeconds ? Math.round(gap / 60) : 0,
    });
  });
  return out;
}

/** One window, one history: the conversation the user last spoke in (a new one only when there
 *  is none yet). No list, no model or node pickers, no timings; failures are one calm sentence. */
export function TalkPage({
  api,
  newChatScope,
  application = DEFAULT_APPLICATION,
  conversationId,
  headerActions,
}: Props) {
  const { t, i18n } = useTranslation();
  const chat = useChat(api, newChatScope, application);
  // the assistant's figure stands in the window's rail (persona/slot.ts), typed or spoken; without
  // a rail the person's persona stands in the chat's corner when a plug-in brings its figure (#20),
  // and in the overlay it is at the windows already
  const inOverlay = overlayOf(window.location.search);
  const figureSlot = useContext(FigureSlotContext);
  const figures = useFigures(api);
  const personaKey = useDefaultPersonaKey(api, !inOverlay || figureSlot !== null);
  const ownFigure = figureSlot
    ? assistantFigure(figures, personaKey)
    : inOverlay
      ? null
      : figureOfPersona(figures, personaKey);
  const {
    state,
    open,
    send,
    stop,
    attach,
    create,
    adopt,
    regenerate,
    continueAnswer,
    update,
    undoNote,
  } = chat;
  const [draft, setDraft] = useState("");
  // D125: images for the next message (pasted, dropped or chosen)
  const pictures = useImageDraft();
  const loadImage = useCallback(
    (imageId: string) => api.chatImage(imageId),
    [api],
  );
  const [sections, setSections] = useState<ConversationSegments | null>(null);
  const [thread, setThread] = useState<ConversationThread | null>(null);
  // "new section" was asked: the next message goes into a new chat that continues this one
  const [wantBreak, setWantBreak] = useState(false);
  // the window shows the open chat only; the chats before it are one click away
  const [showEarlier, setShowEarlier] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const room = useRef<HTMLElement>(null);
  useLowRoom(room);
  useGrowingTextarea(input, draft, room);
  // the message on its way: from Enter until it is sent the hub is asked first (make the chat, or
  // start a section), and nothing else is sent from this chat meanwhile. The ref holds at once,
  // the state shows it. It belongs to the chat it was sent from: another chat is free to send.
  const outgoing = useRef<{ base: string | undefined } | null>(null);
  const [onItsWay, setOnItsWay] = useState<{ base: string | undefined } | null>(
    null,
  );
  // a text another window handed over ("Look at this in Development") goes into the draft
  useEffect(() => {
    function take() {
      const text = takeCompose(application);
      if (text === null) return;
      setDraft((d) => (d.trim() === "" ? text : `${d}\n${text}`));
      input.current?.focus();
    }
    take();
    window.addEventListener(COMPOSE_EVENT, take);
    return () => window.removeEventListener(COMPOSE_EVENT, take);
  }, [application]);
  // the development assistant points at code (`repo.show`): once per item of the live chain
  const shown = useRef(new Set<number>());
  // the few choices of a conversation that stay: how much trouble the answer takes, the internet
  const [settings, setSettings] = useState<ChatSettings | null>(null);
  const [overview, setOverview] = useState<ChatToolsOverview | undefined>();
  useEffect(() => {
    api.chatSettings().then(setSettings, () => undefined);
  }, [api]);

  // #814: the window opens on a new, empty chat; past ones are in Start's list and the archive. A
  // chat the person opens on purpose (a link, the list, a hand-over) comes as `conversationId`.
  // The new one is made only when its first message goes out: opening and closing the window
  // leaves no empty conversation behind.
  const [made, setMade] = useState<string | null>(null);
  const base = conversationId ?? made ?? undefined;
  // a new section is a chat of its own: the window goes on in it, until it shows another chat
  const [moved, setMoved] = useState<{ from: string; to: string } | null>(null);
  if (moved && moved.from !== base) setMoved(null);
  const id = moved && moved.from === base ? moved.to : base;
  const sending = onItsWay !== null && onItsWay.base === base;
  useEffect(() => {
    if (id && !state.details[id]) open(id);
  }, [id, state.details, open]);
  // the hub refused to make the new chat: one calm line, the words stay in the input
  const [makeFailed, setMakeFailed] = useState(false);
  /** Is a message of the chat shown here still on its way? */
  const isSending = () =>
    outgoing.current !== null && outgoing.current.base === base;
  /** Takes the turn to send from this chat. */
  const claim = () => {
    const mine = { base };
    outgoing.current = mine;
    setOnItsWay(mine);
    return mine;
  };
  /** Gives the turn back; false when it was taken away meanwhile ("New chat"). */
  const release = (mine: { base: string | undefined }) => {
    if (outgoing.current !== mine) return false;
    outgoing.current = null;
    setOnItsWay(null);
    return true;
  };
  /** Makes the new chat for its first message and sends it there; null when the hub refused. A
   *  chat the person left meanwhile ("New chat") still gets its message, but is not shown. */
  async function sendFirst(
    text: string,
    images: DraftImage[] = [],
    onShown?: (chat: string) => void,
  ): Promise<string | null> {
    const mine = claim();
    setMakeFailed(false);
    const c = await create();
    const shown = release(mine);
    if (!c) {
      setMakeFailed(true);
      return null;
    }
    if (shown) {
      setMade(c.id);
      onShown?.(c.id);
      stick();
    }
    announceConversations(); // Start lists it among the open chats at once
    send(c.id, text, "auto", images);
    return c.id;
  }
  /** No conversation yet: this window shows a new chat until its first message. */
  const fresh = id === undefined;
  // a new chat waits for typing: the input takes the focus when its window is the one in front
  useEffect(() => {
    if (!fresh) return;
    const win = input.current?.closest(".dt-program");
    if (!win || win.classList.contains("dt-focused"))
      input.current?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const detail = id ? state.details[id] : undefined;
  // a conversation of another application opened here (from the archive, a window's talk) keeps
  // that application's rights: the tools shown are its own (2026-11-13)
  const ownApp = detail?.application ?? application;
  useEffect(() => {
    api.chatTools(ownApp).then(setOverview, () => undefined);
  }, [api, ownApp]);
  const stream = id ? state.streams[id] : undefined;
  const running = stream?.running === true;
  const messageCount = detail?.messages.length ?? 0;
  // the second look's findings under the answers, what the memory did with an answer, and the
  // offer to check an answer against the servers
  // "Prüfen" (D140): the hub plans the check and hands its parts on; its card stands under the
  // answer and the second look's light follows it
  const [checkKick, setCheckKick] = useState(0);
  const checks = useChecks(api, id, messageCount, checkKick);
  // how far the checks are: the reviews and lights are asked again as a part ends
  const checkProgress = [...checks.values()].reduce(
    (n, c) =>
      n +
      c.parts.filter((p) => p.state !== "running").length +
      (c.verdict_state ? 1 : 0),
    0,
  );
  const reviews = useReviews(
    api,
    id ?? "",
    messageCount + checkProgress * 100000,
  );
  const lights = useReviewLights(
    api,
    id ?? "",
    messageCount + checkProgress * 100000,
  );
  const [asked, setAsked] = useState<Set<number>>(new Set());
  const checkAnswer = (messageId: number) => {
    if (!api) return;
    setAsked((prev) => new Set(prev).add(messageId));
    const language = i18n.language?.startsWith("de") ? "de" : "en";
    const done = () =>
      setAsked((prev) => {
        const next = new Set(prev);
        next.delete(messageId);
        return next;
      });
    void api.startCheck(messageId, language).then(
      () => {
        done();
        setCheckKick((n) => n + 1);
      },
      () => {
        // a check that still runs (409) shows on its card; any other refusal frees the button
        done();
        setCheckKick((n) => n + 1);
      },
    );
  };
  const notes = id ? state.notes[id] : undefined;
  const offerAt = id ? state.offers[id] : undefined;

  // what the hub still does for this chat in the background (the running summary, the second
  // look): writing never waits for it, the page only says so while it is not done
  const [work, setWork] = useState<"idle" | "waiting" | "running">("idle");
  useEffect(() => {
    if (!id) return;
    let live = true;
    let timer: number | undefined;
    const look = () =>
      api.conversationBackground(id).then(
        (r) => {
          if (!live) return;
          setWork(r.state);
          if (r.state !== "idle") timer = window.setTimeout(look, 5000);
        },
        () => {
          if (live) setWork("idle");
        },
      );
    void look();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [api, id, messageCount, running]);

  useEffect(() => {
    const last = detail?.messages.find(
      (m) => m.role === "assistant" && m.status === "running",
    );
    if (!detail || !last) return;
    const known = state.streams[detail.id];
    // a stream that ended without its answer (an error) stays: a later answer, as in a live talk,
    // is followed all the same
    const over = known?.meta && !known.running && known.meta.message_id !== last.id;
    if (!known || over) attach(detail.id, last.id);
  }, [detail, state.streams, attach]);

  // a chat opened to ask about something ("ask about this" in the library, #339) brings its first
  // message along: it goes out once the new, still empty conversation is open (taken once, so a
  // second render or a reload does not send it again)
  useEffect(() => {
    if (!detail || detail.messages.length > 0 || state.streams[detail.id])
      return;
    const text = takePendingPrompt(detail.id);
    if (text !== null && text.trim() !== "") send(detail.id, text);
  }, [detail, state.streams, send]);

  const messages = detail ? visibleMessages(detail.messages) : [];
  useEffect(() => {
    if (!id) return;
    let live = true; // the chat or its messages moved on: the older answer is dropped
    api.conversationSegments(id).then(
      (found) => {
        if (live) setSections(found);
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [api, id, messageCount, running]);
  useEffect(() => {
    if (!id) return;
    let live = true; // the chat or its messages moved on: the older answer is dropped
    api.conversationThread(id).then(
      (found) => {
        if (live) setThread(found);
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [api, id, messageCount, running]);
  // the chats this one continues, shown above it as one history
  const earlierSections = thread?.enabled
    ? thread.sections.filter((s) => !s.current)
    : [];
  const earlierKey = earlierSections.map((s) => s.id).join(",");
  useEffect(() => {
    if (!showEarlier) return;
    for (const s of earlierSections) if (!state.details[s.id]) open(s.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [earlierKey, showEarlier, open]);
  const earlier = earlierSections.map((s) => ({
    section: s,
    messages: visibleMessages(state.details[s.id]?.messages ?? []),
  }));
  const history = wantBreak
    ? []
    : [...(showEarlier ? earlier.flatMap((e) => e.messages) : []), ...messages];
  // the secretary's work cards (D112, #37): only Chat's own conversations hand tasks on
  const [cardKick, setCardKick] = useState(0);
  const cards = useWorkCards(
    api,
    id,
    detail !== undefined &&
      (detail.application ?? DEFAULT_APPLICATION) === DEFAULT_APPLICATION,
    messageCount * 2 + (running ? 1 : 0),
    cardKick,
  );
  const cardsUnder = placeCards(history, cards);
  const breaks = new Map<number, SectionBreak>();
  let offset = 0;
  (showEarlier ? earlier : []).forEach((e, i) => {
    const before = earlier[i - 1]?.section;
    if (before && e.messages.length > 0) {
      breaks.set(
        offset,
        breakBetween(offset, before, e.section.started_at, thread),
      );
    }
    offset += e.messages.length;
  });
  const lastEarlier = showEarlier ? earlier.at(-1)?.section : undefined;
  if (lastEarlier && offset > 0 && messages.length > 0) {
    breaks.set(
      offset,
      breakBetween(offset, lastEarlier, messages[0]?.created_at ?? "", thread),
    );
  }
  // sections cut inside one chat (chats from before sections were chats of their own)
  for (const b of sections?.enabled
    ? sectionBreaks(messages, sections.segments, sections.idle_seconds)
    : []) {
    breaks.set(b.index + offset, b);
  }
  // one answer per question: the hub's "looking now" bubble is not shown and the report card
  // follows the answer (folded); a section cut stays at its message, wherever it moves
  const cutAt = new Map<number, SectionBreak>();
  for (const [index, cut] of breaks) {
    const at = history[index];
    if (at) cutAt.set(at.id, cut);
  }
  const arranged = arrange(history);
  const lastShown = arranged.at(-1)?.message;
  // D138 step 5: the Akte of each turn, only in the conversation with Clipper; read again when an
  // answer finished (the routing files the turn before the answer ends)
  const akten = useTurnFilings(
    detail && ownApp === "chat" ? api : undefined, // not before the chat says whose it is
    id,
    `${lastShown?.id ?? ""}:${lastShown?.status ?? ""}:${running ? 1 : 0}`,
  );
  const chips = chipsToShow(
    arranged.map((item) => item.message.id),
    akten.filings,
  );
  // the chain of what the hub does for the answer that is made now (E7-01)
  const chain = stream?.activity ?? [];
  useEffect(() => {
    for (const item of stream?.activity ?? []) {
      if (item.status !== "ok" || !item.title.startsWith("repo.show")) continue;
      if (shown.current.has(item.id)) continue;
      shown.current.add(item.id);
      const request = showFromInput(item.data.input);
      if (request) requestShow(request);
    }
  }, [stream?.activity]);
  const pendingBreak = wantBreak;
  const { ref, onScroll, stick, unseen, jump } =
    useStickToBottom<HTMLDivElement>([messages.length, stream?.text]);

  /** Where the next message goes: this chat, or (after a rest, or when a new section was asked
   *  for) a new chat that continues it. */
  async function post(from: string, text: string, images: DraftImage[] = []) {
    const mine = claim();
    let target = from;
    try {
      const next = await api.nextSection(from, wantBreak);
      if (next.created) {
        adopt(next.conversation);
        target = next.conversation.id;
        if (base !== undefined) setMoved({ from: base, to: target });
      }
    } catch {
      // the message still goes to this chat
    }
    if (release(mine)) setWantBreak(false);
    send(target, text, "auto", images);
  }

  // D127 push to talk: the transcript is the person's message, sent like a typed one; an answer
  // that is still being written gets it once it is done (half duplex)
  // the answer to the spoken message is the first one after it: the stream while it is written,
  // then the stored answer; a stream that ends without one (an error) ends it with what there is
  // a text said in one chat goes into that chat only: when the person opened another chat while
  // it waited, it is dropped (and nothing is read out), never posted into the other one
  const voiceAsked = useRef<{
    after: number;
    stale: unknown;
    chat: string;
  } | null>(null);
  const spoken = useRef<{ text: string; chat: string } | null>(null);
  const sendSpoken = useRef<() => void>(() => undefined);
  const dropSpoken = useRef<() => void>(() => undefined);
  const stopVoice = useRef<() => void>(() => undefined);
  useLayoutEffect(() => {
    dropSpoken.current = () => {
      spoken.current = null;
      voiceAsked.current = null;
      stopVoice.current();
    };
    sendSpoken.current = () => {
      const said = spoken.current;
      if (said === null) return;
      if (!detail) {
        if (!fresh || isSending()) return;
        // said into a new chat: it is made for this first message (#814)
        spoken.current = null;
        void sendFirst(said.text, [], (chat) => {
          voiceAsked.current = { after: 0, stale: undefined, chat };
        }).then((first) => {
          if (first !== null) return;
          // what was said is not lost: it waits in the input like a typed message
          setDraft((d) => (d.trim() === "" ? said.text : `${d}\n${said.text}`));
        });
        return;
      }
      // the key went down before the new chat was made: what was said belongs to that chat
      const saidIn = said.chat === "" ? made : said.chat;
      if (saidIn === null || (saidIn !== detail.id && saidIn !== detail.continues_id)) {
        dropSpoken.current();
        return;
      }
      if (running || isSending()) return;
      spoken.current = null;
      voiceAsked.current = {
        after: detail.messages.at(-1)?.id ?? 0,
        stale: stream,
        chat: detail.id,
      };
      stick();
      void post(detail.id, said.text);
    };
  });
  const voice = usePushToTalk(
    api,
    {
      conversationId: detail?.id,
      language: (i18n.language || "auto").slice(0, 2),
    },
    (text, chat) => {
      spoken.current = { text, chat: chat ?? "" };
      sendSpoken.current();
    },
  );
  useLayoutEffect(() => {
    stopVoice.current = voice.cancel;
  });
  // Start's own "New chat" (#813): a window of this application that is not showing a chat it was
  // given starts a new one again; nothing is made until its first message
  useEffect(() => {
    if (conversationId) return;
    const again = (e: Event) => {
      if ((e as CustomEvent<string>).detail !== application) return;
      // what is being said in the chat it showed (or was making) does not go into the new one
      if (made !== null || outgoing.current) dropSpoken.current();
      // a message on its way still goes out, into the chat it was written for
      outgoing.current = null;
      setOnItsWay(null);
      setMade(null);
      setMakeFailed(false);
      // what belonged to the chat it showed goes with it (a remount would drop it too)
      setWantBreak(false);
      setShowEarlier(false);
      input.current?.focus({ preventScroll: true });
    };
    window.addEventListener(NEW_CHAT_EVENT, again);
    return () => window.removeEventListener(NEW_CHAT_EVENT, again);
  }, [conversationId, application, made]);
  // D127 live mode (#251): the hub writes the transcript; the page shows the chat again per line
  const live = useLiveTalk(
    api,
    {
      conversationId: detail?.id,
      language: (i18n.language || "de").slice(0, 2),
    },
    () => {
      if (detail) open(detail.id);
    },
  );
  useEffect(() => {
    sendSpoken.current(); // what was said while an answer was still written (or in another chat)
  }, [running, sending, detail?.id]);
  const storedAnswer = detail?.messages.findLast((m) => m.role === "assistant");
  const { answer: voiceAnswer } = voice;
  useEffect(() => {
    const waiting = voiceAsked.current;
    if (!waiting || !detail) return;
    if (detail.id !== waiting.chat && detail.continues_id !== waiting.chat) {
      voiceAsked.current = null; // another chat was opened: its answers are not read out
      voice.cancel();
      return;
    }
    if (running) {
      voiceAnswer(stream?.text ?? "", false);
    } else if (stream && stream !== waiting.stale) {
      voiceAsked.current = null;
      voiceAnswer(stream.text, true);
    } else if (storedAnswer && storedAnswer.id > waiting.after) {
      voiceAsked.current = null;
      voiceAnswer(storedAnswer.content, true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, stream, storedAnswer?.id, detail?.id]);

  function submit() {
    const text = draft.trim();
    const images = pictures.images;
    if ((!detail && !fresh) || (!text && images.length === 0) || running)
      return;
    // the message before is still on its way: this one stays in the input
    if (isSending()) return;
    if (!detail) {
      // the first message of a new chat: the chat is made now, the text goes out into it; the
      // input empties at once (a second Enter sends nothing twice) and gets the text and the
      // pictures back when the hub refused
      setDraft("");
      pictures.clear();
      void sendFirst(text, images).then((first) => {
        if (first !== null) return;
        setDraft((d) => (d.trim() === "" ? text : `${text}\n${d}`));
        pictures.putBack(images);
      });
      return;
    }
    setDraft("");
    pictures.clear();
    stick();
    void post(detail.id, text, images);
    input.current?.focus();
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  // D131 (#440, #456): from its first answer that read the screen on, this chat makes no internet
  // call and feeds no memory; the head says so instead of leaving it to a refusal sentence
  const screenRead =
    detail?.messages.some((m) => m.screen_read === true) ?? false;
  const showText = running && (stream?.text ?? "") !== "";
  // what can be done with the last answer: ask for it again, or let a cut-off one go on
  const lastAnswer = lastShown?.role === "assistant" ? lastShown : undefined;
  const cutOff =
    lastAnswer?.status === "truncated" || lastAnswer?.status === "interrupted";
  // issue 2.58: a message that got no answer (no node could take it) says so, after a reload or
  // a change of page too, and can be answered again (the hub's regenerate answers it)
  const unanswered = !running && lastShown?.role === "user";
  const figure = ownFigure && (
    <Figure
      figure={ownFigure}
      mood={moodOf({
        running,
        checking: (stream?.activity?.length ?? 0) > 0,
        last: lastAnswer?.status,
      })}
      seed={messages.length}
      {...(live.state !== "off" && !running ? voiceDoing(live) : {})}
    />
  );
  return (
    <section ref={room} className="talk" aria-label={t("talk.label")}>
      {(detail || fresh || headerActions) && (
        <header className="talk-head" data-testid="talk-head">
          {fresh && (
            // a new chat says where it is and what it may use before it exists (#814); keeping
            // it open or done comes with its first message
            <ChatOrigin
              application={application}
              overview={overview}
              internet={internetOn(
                overview,
                newChatScope ?? null,
                settings?.user.internet ?? true,
              )}
            />
          )}
          {detail && (
            <ChatOrigin
              application={ownApp}
              overview={overview}
              // a chat that read the screen searches nothing (D131): the head says what holds, not
              // the switch's stored choice, so it never says "internet on" beside the mark
              internet={
                !screenRead &&
                internetOn(
                  overview,
                  detail.tool_scope,
                  settings?.user.internet ?? true,
                )
              }
              screenRead={screenRead}
              pinned={detail.pinned}
              onPin={(pinned) => void update(detail.id, { pinned })}
              onDone={() => void update(detail.id, { done: true })}
            />
          )}
          {headerActions && (
            <div className="talk-head-actions">{headerActions}</div>
          )}
        </header>
      )}
      <div
        className="talk-stream"
        ref={ref}
        onScroll={onScroll}
        role="log"
        aria-live="polite"
      >
        {!detail && !fresh && <p className="muted">{t("app.loading")}</p>}
        {detail && !wantBreak && !showEarlier && earlierSections.length > 0 && (
          <button
            type="button"
            className="talk-earlier"
            onClick={() => setShowEarlier(true)}
          >
            {t("talk.showEarlier")}
          </button>
        )}
        {(detail || fresh) && history.length === 0 && !running && (
          <div className="talk-empty">
            <IdleArt />
            <p className="muted">{t("talk.empty")}</p>
          </div>
        )}
        {arranged.map(({ message: m, report }, i) => {
          const day = dayKey(m.created_at);
          const first =
            day !== null &&
            (i === 0 || dayKey(arranged[i - 1]?.message.created_at) !== day);
          const cut = cutAt.get(m.id);
          return (
            <div key={m.id} className="talk-row">
              {cut && (
                <div
                  className="section-break"
                  role="separator"
                  data-testid="section-break"
                >
                  <span>
                    {t("talk.sectionBreak")}
                    {cut.pauseMinutes > 0 &&
                      ` · ${t("talk.sectionPause", { minutes: cut.pauseMinutes })}`}
                  </span>
                  {cut.summary && (
                    <details>
                      <summary>{t("talk.sectionSummary")}</summary>
                      <p>{cut.summary}</p>
                    </details>
                  )}
                </div>
              )}
              {first && m.created_at && (
                <div
                  className="day-separator"
                  role="separator"
                  data-testid="day-separator"
                >
                  <span>{dayLabel(m.created_at, i18n.language)}</span>
                </div>
              )}
              {m.role === "assistant" &&
                m.activity &&
                m.activity.some((a) => !isVisionNote(a)) && (
                  // a chain that only says what happened to the images is no chain of steps:
                  // the notice under the answer says it (D125)
                  <div className="talk-chain">
                    <ActivityTimeline
                      items={m.activity}
                      live={m.status === "running"}
                    />
                  </div>
                )}
              {m.kind === "handoff" ? (
                <HandoffCard message={m} api={api} />
              ) : m.kind === "reaction" ? (
                <div
                  className="talk-msg talk-assistant talk-reaction"
                  data-testid="message-reaction"
                  aria-label={t("chat.reaction")}
                >
                  {m.content}
                </div>
              ) : (
                <div
                  className={`talk-msg ${m.role === "user" ? "talk-user" : "talk-assistant"}`}
                >
                  {m.kind === "report" && m.report ? (
                    <>
                      <details className="talk-report">
                        <summary>{t("talk.report")}</summary>
                        <ReportCardView
                          card={m.report}
                          api={api}
                          withProposals={false}
                        />
                      </details>
                      {m.report.proposals_for && api && (
                        // a card that asks for a click is never behind the fold (#842)
                        <TaskProposals
                          api={api}
                          taskId={m.report.proposals_for}
                        />
                      )}
                    </>
                  ) : m.role === "assistant" ? (
                    <>
                      <ThemeCardContext.Provider value={api}>
                        <Markdown text={m.content} />
                      </ThemeCardContext.Provider>
                      <OriginList origins={originsOf(m)} />
                      {m.report?.research_offer && api && id && (
                        <ResearchOffer
                          api={api}
                          conversationId={id}
                          messageId={m.id}
                          offer={m.report.research_offer}
                        />
                      )}
                    </>
                  ) : (
                    <>
                      {m.images && m.images.length > 0 && (
                        <MessageImages images={m.images} load={loadImage} />
                      )}
                      {m.content}
                    </>
                  )}
                  {report?.report && (
                    // the check of this answer: at its end, folded, not a message of its own
                    <details className="talk-report">
                      <summary>{t("talk.report")}</summary>
                      <ReportCardView
                        card={report.report}
                        api={api}
                        withChanges={false}
                        withProposals={false}
                      />
                    </details>
                  )}
                  {report?.report?.changes_for && api && (
                    // what the check prepared is read at once, not behind the folded report
                    <PreparedChanges
                      api={api}
                      taskId={report.report.changes_for}
                    />
                  )}
                  {report?.report?.proposals_for && api && (
                    // what the check proposes waits for a click: open under the answer (#842)
                    <TaskProposals
                      api={api}
                      taskId={report.report.proposals_for}
                    />
                  )}
                  {api && akten.filings.get(m.id) && (
                    // D138: a new Akte is a card in the answer, created only by this click
                    <AkteProposal
                      api={api}
                      filing={akten.filings.get(m.id)!}
                      onDecided={akten.reload}
                    />
                  )}
                </div>
              )}
              {id && m.id > 0 && (
                <MessageLine
                  api={api}
                  conversationId={id}
                  message={m}
                  filed={
                    api && akten.filings.get(m.id) ? (
                      <TurnChip
                        api={api}
                        conversationId={id}
                        filing={akten.filings.get(m.id)!}
                        onChanged={akten.changed}
                      />
                    ) : undefined
                  }
                  showFiled={
                    chips.has(m.id) && akten.filings.get(m.id)?.state !== "none"
                  }
                  noted={
                    ownApp === "chat"
                      ? {
                          in: akten.noted.filter((n) => n.message_id === m.id),
                          onChanged: akten.reload,
                        }
                      : undefined
                  }
                >
                  {m.role === "assistant" &&
                    m.status === "complete" &&
                    (m.kind ?? "say") === "say" && (
                      // in the answer's footer, a small button: as a bar of its own it read as a
                      // separator between messages (#77)
                      <button
                        type="button"
                        className="talk-review-ask"
                        disabled={
                          asked.has(m.id) ||
                          (checks.has(m.id) && checkOpen(checks.get(m.id)!))
                        }
                        onClick={() => checkAnswer(m.id)}
                        title={t("talk.reviewAskHint")}
                      >
                        {asked.has(m.id) ||
                        (checks.has(m.id) && checkOpen(checks.get(m.id)!))
                          ? t("talk.reviewAsked")
                          : t("talk.reviewAsk")}
                      </button>
                    )}
                </MessageLine>
              )}
              {cardsUnder.get(m.id)?.map((card) => (
                <WorkCardView
                  key={card.id}
                  card={card}
                  api={api}
                  onRetried={() => setCardKick((k) => k + 1)}
                />
              ))}
              {m.role === "assistant" && notes?.[m.id] && id && (
                <RememberedNotes
                  notes={notes[m.id]!}
                  onUndo={(noteId, kind) => void undoNote(id, noteId, kind)}
                />
              )}
              {checks.has(m.id) ? (
                // the check's card shows the second look among its parts
                <CheckCardView card={checks.get(m.id)!} />
              ) : (
                reviews[m.id] !== undefined && (
                  <ReviewNote review={reviews[m.id]!} api={api} />
                )
              )}
              {m.role === "assistant" &&
                m.activity?.some((a) => a.data?.event === "vision_blind") && (
                  // D125: the model of this answer could not see the images it was given
                  <p
                    className="talk-calm"
                    role="status"
                    data-testid="vision-blind"
                  >
                    {t("images.blind")}
                  </p>
                )}
              {m.role === "assistant" &&
                (m.status === "error" || m.status === "interrupted") && (
                  <p className="talk-calm" role="status">
                    {t("talk.failed")}
                  </p>
                )}
              {m.role === "assistant" && (
                <EvidenceMark message={m} light={lights[m.id] ?? null} />
              )}
            </div>
          );
        })}
        {!running && offerAt != null && lastShown?.id === offerAt && detail && (
          <p className="notice-line" data-testid="check-offer">
            <span>{t("check.offer")} </span>
            <button
              type="button"
              disabled={sending}
              onClick={() => send(detail.id, t("check.offerAsk"), "on")}
            >
              {t("check.offerButton")}
            </button>
          </p>
        )}
        {!running &&
          lastShown?.role === "assistant" &&
          lastShown.activity?.some((i) => i.kind === "announce") && (
            <p
              className="notice-line"
              data-testid="announce-note"
              role="status"
            >
              <span>{t("chain.announce.note")} </span>
              <button
                type="button"
                disabled={sending}
                onClick={() =>
                  detail && void post(detail.id, t("chain.announce.doIt"))
                }
              >
                {t("chain.announce.button")}
              </button>
            </p>
          )}
        {running && chain.some((a) => !isVisionNote(a)) && (
          <div className="talk-chain" data-testid="talk-chain">
            <ActivityTimeline items={chain} live />
            {stream?.meta?.message_id && stream.check && !stream.check.done && (
              <CheckControls
                api={api}
                messageId={stream.meta.message_id}
                items={chain}
              />
            )}
          </div>
        )}
        {showText && (
          <div className="talk-msg talk-assistant" data-testid="talk-live">
            <ThemeCardContext.Provider value={api}>
              <Markdown text={stream?.text ?? ""} />
            </ThemeCardContext.Provider>
          </div>
        )}
        {pendingBreak && (
          <div
            className="section-break"
            role="separator"
            data-testid="section-pending"
          >
            <span>{t("talk.sectionBreakPending")}</span>
            <button
              type="button"
              className="tp-link"
              onClick={() => setWantBreak(false)}
            >
              {t("talk.sectionCancel")}
            </button>
          </div>
        )}
        {running &&
          !showText &&
          chain.length === 0 &&
          stream?.progress !== undefined && (
            <div className="talk-progress" data-testid="talk-progress">
              <DoneSteps
                steps={(stream.check?.steps ?? []).filter(
                  (x) => x.kind === "call",
                )}
              />
              <ProgressLine text={stream.progress} />
            </div>
          )}
        {running &&
          !showText &&
          chain.length === 0 &&
          stream?.progress === undefined && (
            <p className="muted talk-thinking" role="status">
              {t("talk.thinking")}
            </p>
          )}
        {fresh && makeFailed && (
          <p className="talk-calm" role="alert">
            {t("talk.failed")}
          </p>
        )}
        {!running && stream?.error && (
          <p className="talk-calm" role="alert">
            {failedText(stream.error, t)}
          </p>
        )}
        {unanswered && !stream?.error && (
          <p className="talk-calm" role="status" data-testid="unanswered">
            {t("talk.unanswered")}
          </p>
        )}
        {!running && work !== "idle" && (
          <p
            className="muted talk-thinking"
            role="status"
            data-testid="background-work"
          >
            {t("talk.background")}
          </p>
        )}
      </div>
      {unseen && (
        <button type="button" className="talk-jump" onClick={jump}>
          {t("talk.jump")}
        </button>
      )}
      <div className="talk-tools">
        {detail && unanswered && (
          <button
            type="button"
            disabled={sending}
            onClick={() => regenerate(detail.id)}
          >
            {t("talk.retryUnanswered")}
          </button>
        )}
        {detail && !running && lastAnswer && (
          <>
            {cutOff && (
              <button
                type="button"
                title={t("talk.continueHint")}
                disabled={sending}
                onClick={() => continueAnswer(detail.id)}
              >
                {t("talk.continue")}
              </button>
            )}
            <button
              type="button"
              disabled={sending}
              onClick={() => regenerate(detail.id)}
            >
              {t("talk.regenerate")}
            </button>
          </>
        )}
        {detail && (
          <details className="talk-options" data-testid="talk-options">
            <summary>{t("chat.options")}</summary>
            <div className="talk-options-panel">
              <label className="picker quality-picker">
                <span className="fact-label">{t("quality.label")}</span>
                <select
                  value={detail.quality ?? settings?.user.quality ?? "balanced"}
                  aria-label={t("quality.label")}
                  onChange={(e) =>
                    void update(detail.id, {
                      quality: e.target.value as Quality,
                    })
                  }
                >
                  {(["fast", "balanced", "thorough"] as const).map((q) => (
                    <option key={q} value={q}>
                      {t(`quality.${q}`)}
                    </option>
                  ))}
                </select>
              </label>
              {overview && (
                <InternetSwitch
                  overview={overview}
                  scope={detail.tool_scope}
                  defaultOn={settings?.user.internet ?? true}
                  onChange={(scope) =>
                    void update(detail.id, { tool_scope: scope })
                  }
                />
              )}
              {overview && (
                <ScopeHint overview={overview} scope={detail.tool_scope} />
              )}
              <ExportButtons conversation={detail} />
            </div>
          </details>
        )}
        {(sections?.enabled || thread?.enabled) &&
          detail &&
          messages.length > 0 && (
            <button
              type="button"
              title={t("talk.newSectionHint")}
              disabled={running || sending || pendingBreak}
              onClick={() => setWantBreak(true)}
            >
              {t("talk.newSection")}
            </button>
          )}
      </div>
      {figureSlot ? figure && createPortal(figure, figureSlot) : detail && figure}
      {ownApp === DEFAULT_APPLICATION && <ChatNow api={api} conversationId={id} />}
      <VoiceProblemLine voice={voice} />
      <LiveTalkLine live={live} />
      <ImageDraftStrip
        images={pictures.images}
        problem={pictures.problem}
        onRemove={pictures.remove}
      />
      <form
        className="talk-composer"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        onDragOver={(e) => {
          if (Array.from(e.dataTransfer.types).includes("Files"))
            e.preventDefault();
        }}
        onDrop={(e) => {
          const files = imageFiles(e.dataTransfer);
          if (files.length === 0) return;
          e.preventDefault();
          void pictures.add(files);
        }}
      >
        <ImageAttachButton
          disabled={!detail && !fresh}
          onFiles={(files) => void pictures.add(files)}
        />
        <textarea
          ref={input}
          rows={MIN_LINES}
          value={draft}
          placeholder={t("talk.placeholder")}
          aria-label={t("talk.placeholder")}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKey}
          onPaste={(e) => {
            // a screenshot on the clipboard becomes an image of the message (D125)
            const files = pastedImages(e.clipboardData);
            if (files.length === 0) return;
            e.preventDefault();
            void pictures.add(files);
          }}
        />
        <PushToTalkButton
          voice={voice}
          scope={room}
          disabled={!detail && !fresh}
        />
        <LiveTalkButton live={live} disabled={!detail} />
        {running ? (
          <button type="button" onClick={() => detail && stop(detail.id)}>
            {t("talk.stop")}
          </button>
        ) : (
          <button
            type="submit"
            className="primary"
            disabled={
              (!detail && !fresh) ||
              sending ||
              (draft.trim() === "" && pictures.images.length === 0)
            }
          >
            {t("talk.send")}
          </button>
        )}
      </form>
    </section>
  );
}
