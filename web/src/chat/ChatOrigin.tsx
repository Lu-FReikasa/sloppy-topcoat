import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { programHue } from "../desktop/programs";
import type { ChatToolsOverview } from "../types";

/** Which application a conversation belongs to and what its assistant may use (2026-11-13), as one
 *  short line (2026-12-09): the application, the internet switch, the screen-read mark when an
 *  answer read the screen (D131), and "Tools" that opens the list of tool groups, named in the
 *  person's language (the hub's English label is the fallback for a group the GUI does not know). */
export function ChatOrigin({
  application,
  overview,
  internet,
  screenRead = false,
  pinned,
  onPin,
  onDone,
}: {
  application: string;
  overview: ChatToolsOverview | undefined;
  internet: boolean;
  /** An answer in this chat read the screen: no internet, no memory from now on (D131, #456). */
  screenRead?: boolean;
  pinned?: boolean;
  onPin?: (pinned: boolean) => void;
  onDone?: () => void;
}) {
  const { t } = useTranslation();
  // "Tools" stays where it was when the list opens (the list gets its own line below), so a second
  // click at the same spot closes it instead of pressing "Keep open" (PR #914 review)
  const [toolsOpen, setToolsOpen] = useState(false);
  const listId = useId();
  const groups = overview?.groups.map((g) => t(`scope.name.${g.key}`, { defaultValue: g.label })) ?? [];
  return (
    <div
      className="chat-origin small"
      data-testid="chat-origin"
      style={{ ["--pg-hue" as string]: String(programHue(application)) }}
    >
      <span className="chat-origin-app">{t(`workspace.${application}`, { defaultValue: application })}</span>
      <span className="muted">
        {" · "}
        {internet ? t("chatOrigin.internetOn") : t("chatOrigin.internetOff")}
      </span>
      {screenRead && (
        <span className="talk-screen-mark" data-testid="screen-read-mark" title={t("talk.screenReadHint")}>
          {t("talk.screenReadShort")}
        </span>
      )}
      <button
        type="button"
        className="linklike small"
        data-testid="chat-origin-tools-button"
        aria-expanded={toolsOpen}
        aria-controls={toolsOpen ? listId : undefined}
        onClick={() => setToolsOpen((open) => !open)}
      >
        {t("chatOrigin.toolsButton")}
      </button>
      {onPin && (
        <button type="button" className="linklike small" aria-pressed={pinned === true} onClick={() => onPin(!pinned)}>
          {pinned ? t("openChats.unpin") : t("openChats.pin")}
        </button>
      )}
      {onDone && (
        <button type="button" className="linklike small" onClick={onDone}>
          {t("openChats.done")}
        </button>
      )}
      {toolsOpen && (
        <p id={listId} className="chat-origin-tools muted small" data-testid="chat-origin-tools">
          {groups.length > 0 ? t("chatOrigin.tools", { tools: groups.join(", ") }) : t("chatOrigin.noTools")}
        </p>
      )}
    </div>
  );
}
