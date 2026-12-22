import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { AnswerOrigin, ChatMessage } from "../types";

/** The lines under a checked answer of the assistant, none for anything else. */
export function originsOf(message: ChatMessage): AnswerOrigin[] {
  if (message.role !== "assistant" || message.kind === "report") return [];
  return message.report?.origins ?? [];
}

/** What a line says it is about. A statement "from documents" without a page behind it came from
 *  the notes the model was given. */
export function originLabel(t: TFunction, o: AnswerOrigin): string {
  return o.from === "doc" && o.items.length === 0
    ? t("origins.notes")
    : t(`origins.${o.from}`);
}

/** An address the hub cut ("…") leads nowhere: it stays text. */
const isAddress = (item: string): boolean => /^https?:\/\/.*[^…]$/.test(item);

/** Where the statements of an answer come from, under it instead of as marks inside it. */
export function OriginList({ origins }: { origins: readonly AnswerOrigin[] }) {
  const { t } = useTranslation();
  if (origins.length === 0) return null;
  return (
    <ul className="answer-origins" data-testid="answer-origins">
      {origins.map((o) => (
        <li key={o.from}>
          <span>
            {originLabel(t, o)}
            {o.items.length > 0 && ":"}
          </span>{" "}
          {o.items.map((item, i) => (
            <span key={item}>
              {i > 0 && " · "}
              {isAddress(item) ? (
                <a href={item} target="_blank" rel="noopener noreferrer nofollow">
                  {item.replace(/^https?:\/\//, "")}
                </a>
              ) : (
                item
              )}
            </span>
          ))}
          {o.more > 0 && ` ${t("origins.more", { n: o.more })}`}
        </li>
      ))}
    </ul>
  );
}
