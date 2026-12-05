import { useTranslation } from "react-i18next";
import type { Conversation } from "../types";

/** A microphone before the title of a voice conversation (D127 V5), in the lists of chats. */
export function ChannelMark({ conversation }: { conversation: Pick<Conversation, "channel"> }) {
  const { t } = useTranslation();
  if (conversation.channel !== "voice") return null;
  return (
    <span className="channel-mark" role="img" aria-label={t("voice.page.mark")} title={t("voice.page.mark")}>
      🎙
    </span>
  );
}
