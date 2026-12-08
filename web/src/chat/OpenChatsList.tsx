import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { programHue } from "../desktop/programs";
import { ChannelMark } from "../voice/ChannelMark";
import { requestOpen } from "../layout/intent";
import type { Conversation } from "../types";
import { CONVERSATIONS_EVENT, openGroups } from "./openChats";
import { usePoll } from "../data/usePoll";
import { startChat } from "./startChat";

/** How often the list looks again without a reason (a day ends, another device talked). */
const REFRESH_MS = 60_000;

/** Start's open conversations in its side rail (2026-11-13), grouped by application: what is still
 *  going on anywhere, whatever window it was begun at. Pin keeps one open; ✓ marks it done (a day
 *  without activity does that by itself); the rest is in the archive. */
export function OpenChatsList({
  api,
  program,
  current,
  tick,
  applications = [],
}: {
  api: ApiClient;
  program: string;
  /** The applications a new chat can be started with here, by key with their titles (#813). */
  applications?: readonly { key: string; title: string }[];
  /** The conversation the window shows. */
  current?: string;
  /** Bumped on chat activity: a new message may open a conversation again. */
  tick: number;
}) {
  const { t } = useTranslation();
  const [chats, setChats] = useState<Conversation[]>([]);
  const load = useCallback(() => {
    api.listConversations().then(setChats, () => undefined);
  }, [api]);
  useEffect(load, [load, tick]);
  useEffect(() => {
    window.addEventListener(CONVERSATIONS_EVENT, load);
    return () => window.removeEventListener(CONVERSATIONS_EVENT, load);
  }, [load]);
  usePoll(load, REFRESH_MS);

  async function change(c: Conversation, patch: { pinned?: boolean; done?: boolean }) {
    try {
      await api.updateConversation(c.id, patch);
    } finally {
      load();
    }
  }

  const [failed, setFailed] = useState(false);
  const [starting, setStarting] = useState<string | null>(null);
  async function begin(application: string) {
    setStarting(application);
    setFailed(false);
    const id = await startChat(api, application, program);
    setStarting(null);
    if (id === null) setFailed(true);
    else load();
  }

  const groups = openGroups(chats);
  return (
    <div className="open-chats" aria-label={t("openChats.title")} role="group">
      <p className="open-chats-head small muted">{t("openChats.title")}</p>
      {groups.length === 0 && <p className="small muted">{t("openChats.none")}</p>}
      {groups.map((g) => (
        <div
          key={g.application}
          className="open-chats-group"
          style={{ ["--pg-hue" as string]: String(programHue(g.application)) }}
        >
          <p className="open-chats-app small">{t(`workspace.${g.application}`, { defaultValue: g.application })}</p>
          <ul>
            {g.chats.map((c) => (
              <li key={c.id} aria-current={c.id === current ? "page" : undefined}>
                <button
                  type="button"
                  className="open-chats-title"
                  title={c.title || t("chat.untitled")}
                  onClick={() => requestOpen({ module: "page.chat", props: { id: c.id }, program })}
                >
                  {c.running && <span className="open-chats-run" aria-label={t("openChats.running")} />}
                  <ChannelMark conversation={c} />
                  {c.title || t("chat.untitled")}
                </button>
                <button
                  type="button"
                  className="open-chats-act"
                  aria-pressed={c.pinned === true}
                  title={c.pinned ? t("openChats.unpin") : t("openChats.pin")}
                  aria-label={c.pinned ? t("openChats.unpin") : t("openChats.pin")}
                  onClick={() => void change(c, { pinned: !c.pinned })}
                >
                  📌
                </button>
                <button
                  type="button"
                  className="open-chats-act"
                  title={t("openChats.done")}
                  aria-label={t("openChats.done")}
                  onClick={() => void change(c, { done: true })}
                >
                  ✓
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {applications.length > 0 && (
        // a chat with any application, without opening it first (#813)
        <div className="open-chats-new" role="group" aria-label={t("openChats.newTitle")}>
          <p className="open-chats-head small muted">{t("openChats.newTitle")}</p>
          <ul>
            {applications.map((a) => (
              <li key={a.key} style={{ ["--pg-hue" as string]: String(programHue(a.key)) }}>
                <button
                  type="button"
                  className="open-chats-new-app"
                  disabled={starting !== null}
                  aria-label={t("openChats.newWith", { app: a.title })}
                  onClick={() => void begin(a.key)}
                >
                  <span aria-hidden="true">+ </span>
                  {a.title}
                </button>
              </li>
            ))}
          </ul>
          {failed && (
            <p className="small bad" role="alert">
              {t("openChats.newFailed")}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
