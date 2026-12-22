import type { TFunction } from "i18next";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { hubEvents, type HubEvents } from "../data/hubEvents";
import { usePoll } from "../data/usePoll";
import { programHue } from "../desktop/programs";
import type { ChatMessage, WorkCard } from "../types";
import { Markdown } from "./Markdown";
import { TaskProposals } from "./TaskProposals";

/** States in which the employee is still at it: the cards are asked again while one is. */
const OPEN: ReadonlySet<WorkCard["status"]> = new Set([
  "sent",
  "queued",
  "running",
  "waiting",
]);
/** How often open cards are asked again. Only a net: the hub says when something moved. */
export const CARD_REFRESH_MS = 10_000;
/** A busy run sends several events a second: the cards are asked at most this often for them. */
export const CARD_EVENT_GAP_MS = 1_000;
/** The events of a run that may change the step a card shows (not its state). */
const STEP_EVENTS: ReadonlySet<string> = new Set([
  "agent_task",
  "agent_step",
  "agent_progress",
]);
const NONE: WorkCard[] = [];
/** What an employee may put before the person right on the work card: a folder release (D137) and
 *  changes inside the hub, and the place of a fix to open (D139). An action on a machine stays on the task's page. */
const CARD_KINDS = [
  "folder_release",
  "sheet_edit",
  "kb_change",
  "open_place",
] as const;

function conversationOf(data: string): unknown {
  try {
    return (JSON.parse(data) as { conversation_id?: unknown } | null)
      ?.conversation_id;
  } catch {
    return undefined;
  }
}

/** The work cards of a conversation (D112, #37): what the secretary handed on in it. Asked again
 *  when the conversation moves (`tick`), when a card changed it (`kick`: "try again" opened a
 *  task while none was open) and as soon as the hub says that an order of it changed
 *  (`order_changed`, sent once the change is stored: the end of the run itself comes too early).
 *  While a task is open, its steps and a steady look every CARD_REFRESH_MS keep it current. */
export function useWorkCards(
  api: ApiClient | undefined,
  conversationId: string | undefined,
  enabled: boolean,
  tick: number,
  kick = 0,
  events: HubEvents = hubEvents,
): WorkCard[] {
  const { i18n } = useTranslation();
  // the cards with the conversation they belong to: another conversation shows none of them
  const [loaded, setLoaded] = useState<{
    of: string;
    cards: WorkCard[];
  } | null>(null);
  const language = i18n.language?.startsWith("de") ? "de" : "en";
  const cards =
    enabled && loaded !== null && loaded.of === conversationId
      ? loaded.cards
      : NONE;
  const open = cards.some((c) => OPEN.has(c.status));
  const isOpen = useRef(open);
  // a finished order whose change stands on its card: the click on it changes the card's state
  const hasClick = useRef(false);
  const carded = cards.some((c) => c.release_for);
  useEffect(() => {
    isOpen.current = open;
    hasClick.current = carded;
  }, [open, carded]);
  const lookNow = useRef<() => void>(() => undefined);

  useEffect(() => {
    if (!api || !conversationId || !enabled) return;
    let live = true;
    let asking = false;
    let missed = false; // something moved while an answer was on its way: that answer is old
    let asked = 0;
    let timer: number | undefined;
    const look = async (): Promise<void> => {
      if (asking) {
        missed = true;
        return;
      }
      window.clearTimeout(timer);
      timer = undefined;
      asking = true;
      asked = Date.now();
      try {
        const r = await api.conversationOrders(conversationId, language);
        if (live) setLoaded({ of: conversationId, cards: r });
      } catch {
        // no cards is no failure of the conversation: a card that stands there stays, and an
        // open one is asked about again (a hub gone for a moment ends no card)
      }
      asking = false;
      if (live && missed) {
        missed = false;
        soon();
      }
    };
    const soon = (): void => {
      if (timer !== undefined) return;
      const wait = Math.max(0, asked + CARD_EVENT_GAP_MS - Date.now());
      timer = window.setTimeout(() => void look(), wait);
    };
    lookNow.current = () => void look();
    void look();
    const offEvents = events.subscribe((ev) => {
      if (ev.event === "order_changed") {
        if (conversationOf(ev.data) === conversationId) void look();
      } else if (isOpen.current && STEP_EVENTS.has(ev.event)) soon();
      else if (hasClick.current && ev.event === "agent_proposal") soon();
    });
    // what the hub sent while the stream was down is lost
    const offConnect = events.onConnect(() => void look());
    return () => {
      live = false;
      window.clearTimeout(timer);
      offEvents();
      offConnect();
      lookNow.current = () => undefined;
    };
  }, [api, conversationId, enabled, tick, kick, language, events]);
  usePoll(() => lookNow.current(), CARD_REFRESH_MS, open);
  return cards;
}

/** Which message each card stands under: the message that said it was handed on, else (an order
 *  from before the hub kept that link, or a message not shown) the last message written before
 *  the card. A card older than every message stands under the first one. */
export function placeCards(
  messages: readonly ChatMessage[],
  cards: readonly WorkCard[],
): Map<number, WorkCard[]> {
  if (messages.length === 0) return new Map();
  const ids = new Set(messages.map((m) => m.id));
  const timeOf = (iso: string | null | undefined): number =>
    iso ? Date.parse(iso) : NaN;
  const underOf = (card: WorkCard): number => {
    if (card.chat_message_id != null && ids.has(card.chat_message_id))
      return card.chat_message_id;
    const at = timeOf(card.created_at);
    if (Number.isNaN(at)) return messages[messages.length - 1]!.id;
    return messages.reduce(
      (under, m) => (timeOf(m.created_at) <= at ? m.id : under),
      messages[0]!.id,
    );
  };
  return cards.reduce((out, card) => {
    const id = underOf(card);
    return out.set(id, [...(out.get(id) ?? []), card]);
  }, new Map<number, WorkCard[]>());
}

/** The run is over, but what it prepared waits for the person's click on the card. */
function awaitsClick(card: WorkCard): boolean {
  return card.status === "done" && card.awaits_click === true;
}

/** The state of a card in words: what an order at work is doing right now, else its state. */
function stateOf(card: WorkCard, t: TFunction): string {
  if (awaitsClick(card)) return t("workCard.status.click");
  const step = card.step;
  if (!step || (step.code === "queued" && !step.node))
    return t(`workCard.status.${card.status}`);
  return t(`workCard.step.${step.code}`, { node: step.node ?? "" });
}

/** One task the secretary handed on: who does it, what, how far it is, what came of it, and the
 *  way to the employee's own conversation about it. The button is the person's own click; it
 *  opens (or makes) a conversation and changes nothing else. */
export function WorkCardView({
  card: given,
  api,
  onRetried,
}: {
  card: WorkCard;
  api?: ApiClient;
  /** "Try again" started the task anew: the cards are to be asked again (useWorkCards' kick). */
  onRetried?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [retryFailed, setRetryFailed] = useState(false);
  // the card as "try again" answered it, until the next look brings a newer one (a new object,
  // even when that run has failed again: the hub's word then wins)
  const [retried, setRetried] = useState<{
    from: WorkCard;
    card: WorkCard;
  } | null>(null);
  const card = retried && retried.from === given ? retried.card : given;
  const language = i18n.language?.startsWith("de") ? "de" : "en";
  const look = awaitsClick(card) ? "waiting" : card.status;
  const retry = async () => {
    if (!api) return;
    setBusy(true);
    setRetryFailed(false);
    try {
      setRetried({
        from: given,
        card: await api.retryOrder(card.id, language),
      });
      onRetried?.();
    } catch {
      setRetryFailed(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <article
      className={`work-card work-card-${look}`}
      data-testid="work-card"
      aria-label={t("workCard.label", { employee: card.employee_title })}
      style={{ ["--pg-hue" as string]: String(programHue(card.employee)) }}
    >
      <header className="work-card-head">
        <span className="work-card-who">{card.employee_title}</span>
        <span
          className={`work-card-state work-card-state-${look}`}
          data-testid="work-card-state"
        >
          {stateOf(card, t)}
        </span>
      </header>
      <p className="work-card-topic">{card.topic}</p>
      {card.summary && (
        <div className="work-card-result" data-testid="work-card-result">
          <Markdown text={card.summary} />
        </div>
      )}
      {api && card.release_for && (
        // the employee proposed a folder release (D137) or a change of a sheet or page: the card
        // stands here, where the person asked, not only on the task's page
        <TaskProposals
          api={api}
          taskId={card.release_for}
          kinds={CARD_KINDS}
        />
      )}
      {card.report_when_done && OPEN.has(card.status) && (
        <p className="work-card-note small">{t("workCard.reportWhenDone")}</p>
      )}
      <p className="work-card-actions">
        {card.status === "failed" && (
          <button
            type="button"
            disabled={busy || !api}
            onClick={() => void retry()}
          >
            {t("workCard.retry")}
          </button>
        )}
      </p>
      {retryFailed && (
        <p className="work-card-note small" role="alert">
          {t("workCard.retryFailed")}
        </p>
      )}
    </article>
  );
}
