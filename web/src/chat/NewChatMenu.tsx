import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { programHue } from "../desktop/programs";
import { menuFocus } from "../project/ProjectMenu";
import { startChat } from "./startChat";

/** "⋯" beside Start's "Chat" in its navigation: a chat with another application (#813, moved here
 *  2026-12-09). "Chat" itself starts the plain chat; the other applications stay one click away
 *  but out of the rail, where many open chats pushed them out of the window. The list opens below
 *  the entry, in the navigation's own flow (a floating list would be cut by the scrolling rail).
 *  Arrows, Home and End move between entries; Escape closes it and gives the focus back to the
 *  button (kept from the desktop and the overlay's client); Tab and a click outside close it. */
export function NewChatMenu({
  api,
  program,
  applications,
}: {
  api: ApiClient;
  /** The program whose navigation shows it (Start): the chat opens there. */
  program: string;
  /** The applications to offer, by key with their titles. */
  applications: readonly { key: string; title: string }[];
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [starting, setStarting] = useState(false);
  const [failed, setFailed] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const entries = useRef<(HTMLButtonElement | null)[]>([]);

  useEffect(() => {
    if (!open) return;
    entries.current[0]?.focus();
    const outside = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);

  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
      return;
    }
    if (e.key === "Tab") {
      setOpen(false);
      return;
    }
    const at = entries.current.findIndex((el) => el === document.activeElement);
    const next = menuFocus(at, e.key, applications.length);
    if (next !== null) {
      e.preventDefault();
      entries.current[next]?.focus();
    }
  };

  async function begin(application: string) {
    setOpen(false);
    setStarting(true);
    setFailed(false);
    const ok = await startChat(api, application, program);
    setStarting(false);
    setFailed(!ok);
  }

  if (applications.length === 0) return null;
  const label = t("openChats.newMenu");
  return (
    <div className="new-chat-menu" ref={root}>
      <button
        type="button"
        ref={trigger}
        className="new-chat-menu-button"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={starting}
        onClick={() => setOpen((v) => !v)}
      >
        ⋯
      </button>
      {open && (
        <div
          className="new-chat-menu-list"
          role="menu"
          aria-label={t("openChats.newTitle")}
          // in the desktop overlay Esc is the client's key: it hides the whole overlay unless
          // something open asks to close first (desktop/client.ts, CLOSES_FIRST)
          data-esc-first=""
          onKeyDown={onKey}
        >
          {applications.map((a, i) => (
            <button
              key={a.key}
              ref={(el) => {
                entries.current[i] = el;
              }}
              type="button"
              role="menuitem"
              tabIndex={-1}
              aria-label={t("openChats.newWith", { app: a.title })}
              style={{ ["--pg-hue" as string]: String(programHue(a.key)) }}
              onClick={() => void begin(a.key)}
            >
              <span aria-hidden="true">+ </span>
              {a.title}
            </button>
          ))}
        </div>
      )}
      {failed && (
        <p className="small bad new-chat-menu-failed" role="alert">
          {t("openChats.newFailed")}
        </p>
      )}
    </div>
  );
}
