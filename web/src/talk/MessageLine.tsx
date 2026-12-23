import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { MessageNoted } from "../akten/TurnAkte";
import type { NotedIn } from "../akten/types";
import type { ApiClient } from "../api/client";
import { MessageTime } from "../chat/MessageView";
import { requestCompose } from "../desktop/compose";
import type { ChatMessage } from "../types";

/** The number of a message as a person says it: "23.12. #14" with its day, for the tooltip. */
function numberOf({ day, day_number: n }: ChatMessage, language: string): { short: string; full: string } | null {
  if (!day || !n) return null;
  const date = new Date(`${day}T12:00:00`);
  const short = date.toLocaleDateString(language, { day: "numeric", month: "numeric" });
  return { short: `${short} #${n}`, full: `${date.toLocaleDateString(language, { dateStyle: "medium" })} #${n}` };
}

/** One quiet line under a message, on the message's own side: its number of the day, when it was
 *  written, what can be done with it (`children`, shown at all times: an answer's "Check", D140) and
 *  "⋯", which opens the rest in the line: two ways to point at it (D140 Q1), where the turn belongs
 *  (`filed`; in the line itself only with `showFiled`) and which Akten refer to it. The reference is signed by the hub; the development
 *  assistant reads how the answer was handled from it. Escape closes the two again and gives the
 *  focus back to "⋯" (and is kept from the overlay's client while the focus is inside). */
export function MessageLine({
  api,
  conversationId,
  message,
  filed,
  showFiled = false,
  noted,
  children,
}: {
  api: ApiClient;
  conversationId: string;
  message: ChatMessage;
  filed?: ReactNode;
  showFiled?: boolean;
  noted?: { in: readonly NotedIn[]; onChanged: () => void };
  children?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const number = numberOf(message, i18n.language);
  const [copied, setCopied] = useState(false);
  const [more, setMore] = useState(false);
  const moreButton = useRef<HTMLButtonElement>(null);
  const moreId = useId();

  async function reference(): Promise<string | null> {
    try {
      return (await api.messageReference(conversationId, message.id)).reference;
    } catch {
      return null;
    }
  }

  async function copy() {
    const ref = await reference();
    if (ref === null) return;
    try {
      await navigator.clipboard.writeText(ref);
    } catch {
      return;
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }

  async function investigate() {
    const ref = await reference();
    if (ref === null) return;
    requestCompose("dev", t("talk.investigateText", { reference: ref }));
  }

  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation();
    setMore(false);
    moreButton.current?.focus();
  };

  return (
    <div className={`message-line${message.role === "user" ? " is-mine" : ""}`}>
      {number && (
        <span className="message-number" title={number.full}>
          {number.short}
        </span>
      )}
      <MessageTime at={message.created_at} />
      {showFiled && filed}
      {children}
      {/* Escape on "⋯" or on what it opens closes them and gives the focus back to "⋯". In the desktop
          overlay Esc is the client's key; while they are open and the focus is on one of them it
          comes here first (data-esc-first="focus"). */}
      <button
        type="button"
        ref={moreButton}
        className="message-more"
        aria-expanded={more}
        aria-controls={more ? moreId : undefined}
        aria-label={t("talk.moreActions")}
        title={t("talk.moreActions")}
        data-esc-first={more ? "focus" : undefined}
        onKeyDown={more ? onKey : undefined}
        onClick={() => setMore((v) => !v)}
      >
        ⋯
      </button>
      {more && (
        <span id={moreId} className="message-more-actions" data-esc-first="focus" onKeyDown={onKey}>
          <button type="button" onClick={() => void copy()}>
            {copied ? t("talk.copied") : t("talk.reference")}
          </button>
          <button type="button" onClick={() => void investigate()}>
            {t("talk.investigate")}
          </button>
          {!showFiled && filed}
          {noted && (
            <MessageNoted
              api={api}
              conversationId={conversationId}
              messageId={message.id}
              noted={noted.in}
              onChanged={noted.onChanged}
            />
          )}
        </span>
      )}
    </div>
  );
}
