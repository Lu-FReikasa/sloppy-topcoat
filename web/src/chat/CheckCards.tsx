import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { programHue } from "../desktop/programs";
import type { CheckCard, CheckPart } from "../types";
import { Markdown } from "./Markdown";

/** How soon a running check is asked again, at first and at most. A second look takes seconds to
 *  a minute, an order minutes; the conversation moving or a press starts again from the first. */
export const CHECK_REFRESH_MS = 3_000;
export const CHECK_REFRESH_MAX_MS = 60_000;
/** Each look waits this many times longer than the one before. */
const BACKOFF = 2;
const NONE: ReadonlyMap<number, CheckCard> = new Map();

/** Still at it: a part runs, or the verdict is being worded. */
export function checkOpen(card: CheckCard): boolean {
  return (
    card.status === "planning" ||
    card.status === "running" ||
    (card.status === "done" &&
      (card.verdict_state === null || card.verdict_state === "wording"))
  );
}

/** The checks of a conversation by the message they check (D140). Asked again when the
 *  conversation moves (`tick`), after a press (`kick`) and, while one is open, ever less often. */
export function useChecks(
  api: ApiClient | undefined,
  conversationId: string | undefined,
  tick: number,
  kick = 0,
): ReadonlyMap<number, CheckCard> {
  const { i18n } = useTranslation();
  const [loaded, setLoaded] = useState<{
    of: string;
    cards: Map<number, CheckCard>;
  } | null>(null);
  const language = i18n.language?.startsWith("de") ? "de" : "en";
  useEffect(() => {
    if (!api || !conversationId) return;
    let live = true;
    let timer: number | undefined;
    let wait = CHECK_REFRESH_MS;
    let open = false;
    const look = async (): Promise<void> => {
      try {
        const r = await api.conversationChecks(conversationId, language);
        if (!live) return;
        setLoaded({
          of: conversationId,
          cards: new Map(r.map((c) => [c.message_id, c])),
        });
        open = r.some(checkOpen);
      } catch {
        // no cards is no failure of the conversation; an open check is asked about again
        if (!live) return;
      }
      if (open) {
        timer = window.setTimeout(() => void look(), wait);
        wait = Math.min(wait * BACKOFF, CHECK_REFRESH_MAX_MS);
      }
    };
    void look();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [api, conversationId, tick, kick, language]);
  return loaded !== null && loaded.of === conversationId ? loaded.cards : NONE;
}

const HUE_OF: Record<CheckPart["kind"], string> = {
  second_look: "chat",
  research: "research",
  dev: "dev",
  admin: "admin",
};

function PartView({ part }: { part: CheckPart }) {
  const { t } = useTranslation();
  const review = part.review;
  const findings = (review?.findings ?? []).filter(
    (f) => typeof f.claim === "string" && f.claim !== "",
  );
  const hasDetails =
    part.summary !== null ||
    part.reason !== null ||
    (review !== null && (findings.length > 0 || review.verdict === "ok"));
  const head = (
    <>
      <span className="check-part-who">{t(`checkCard.kind.${part.kind}`)}</span>
      <span
        className={`work-card-state work-card-state-${part.state}`}
        data-testid="check-part-state"
      >
        {t(`checkCard.state.${part.state}`)}
      </span>
    </>
  );
  return (
    <li
      className="check-part"
      data-testid="check-part"
      style={{ ["--pg-hue" as string]: String(programHue(HUE_OF[part.kind])) }}
    >
      <details>
        <summary>
          {head}
          <span className="check-part-question">{part.question}</span>
        </summary>
        <div className="check-part-body">
          {part.reason && part.state === "failed" && (
            <p className="work-card-note">{part.reason}</p>
          )}
          {review !== null && (
            <p className="check-part-review">
              {t(`checkCard.review.${review.verdict}`, {
                defaultValue: review.verdict,
              })}
            </p>
          )}
          {findings.length > 0 && (
            <ul className="check-part-findings">
              {findings.map((f, i) => (
                <li key={i}>
                  {String(f.claim)}
                  {typeof f.reason === "string" && f.reason !== "" && (
                    <span className="check-part-why"> {f.reason}</span>
                  )}
                </li>
              ))}
            </ul>
          )}
          {part.summary && (
            <div className="work-card-result">
              <Markdown text={part.summary} />
            </div>
          )}
          {!hasDetails && (
            <p className="work-card-note">
              {t(
                part.state === "running"
                  ? "checkCard.partRunning"
                  : "checkCard.nothingBack",
              )}
            </p>
          )}
        </div>
      </details>
    </li>
  );
}

type CardState = "planning" | "running" | "done" | "failed";

/** The card's state in words: planning and failed as the hub says; a done check whose verdict
 *  is still being worded counts as running. */
function cardState(card: CheckCard): CardState {
  if (card.status === "planning" || card.status === "failed")
    return card.status;
  return checkOpen(card) ? "running" : "done";
}

/** The check of one answer (D140 point 5): the verdict the chat's model worded over the parts'
 *  results, and each part folded with its state and what came of it. No line of the hub's own
 *  in place of a verdict that could not be worded. */
export function CheckCardView({ card }: { card: CheckCard }) {
  const { t } = useTranslation();
  const state = cardState(card);
  return (
    <article
      className={`work-card check-card check-card-${state}`}
      data-testid="check-card"
      aria-label={t("checkCard.label")}
      aria-busy={checkOpen(card)}
    >
      <header className="work-card-head">
        <span className="work-card-who">{t("checkCard.title")}</span>
        <span
          className={`work-card-state work-card-state-${state === "planning" ? "running" : state}`}
          data-testid="check-card-state"
        >
          {t(`checkCard.status.${state}`)}
        </span>
      </header>
      {card.verdict_state === "worded" && card.verdict && (
        <p className="check-card-verdict" data-testid="check-verdict">
          {card.verdict}
        </p>
      )}
      {card.status === "done" && card.verdict_state === "wording" && (
        <p className="work-card-note">{t("checkCard.wording")}</p>
      )}
      {card.parts.length > 0 && (
        <ul className="check-parts">
          {card.parts.map((p, i) => (
            <PartView key={`${p.kind}-${i}`} part={p} />
          ))}
        </ul>
      )}
    </article>
  );
}
