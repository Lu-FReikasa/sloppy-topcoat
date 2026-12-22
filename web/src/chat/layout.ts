import type { ChatMessage } from "../types";

/** One answer to a question that needed a check is one block for the reader: the hub's
 *  "looking now" bubble is not shown (the progress line says it while the check runs), and
 *  the report card of the check belongs to the answer: it sits at the end of the answer's own
 *  bubble, folded until the reader opens it. A card whose answer has not come (yet, or at all)
 *  stays a row of its own where it was. */
interface Arranged {
  message: ChatMessage;
  /** the check's report card, shown inside the answer's bubble */
  report?: ChatMessage;
}

const says = (m: ChatMessage): boolean =>
  m.role === "assistant" && (m.kind === undefined || m.kind === "say");

/** Is there an answer after `from` in the same turn (before the person writes again)? */
function answerFollows(messages: ChatMessage[], from: number): boolean {
  for (const m of messages.slice(from)) {
    if (m.role === "user") return false;
    if (says(m)) return true;
  }
  return false;
}

/** The hub offered an issue or a next version: it wrote its answer into the bubble BEFORE this
 *  card, so a line that comes later (an order that is done) is not the card's answer. */
const answeredBefore = (card: ChatMessage, before?: ChatMessage): boolean =>
  Boolean(card.report?.issue || card.report?.iterate) &&
  before !== undefined &&
  says(before);

export function arrange(messages: ChatMessage[]): Arranged[] {
  const out: Arranged[] = [];
  let held: ChatMessage[] = []; // cards whose answer may still come
  const own: ChatMessage[] = []; // cards that stay a row of their own
  messages.forEach((m, i) => {
    if (m.role === "assistant" && m.kind === "report") {
      (answeredBefore(m, messages[i - 1]) ? own : held).push(m);
      return;
    }
    if (m.role === "user") {
      // the turn is over: the answer to the next question is not the answer of this card
      own.push(...held);
      held = [];
    }
    // the "looking now" bubble goes only once the answer itself stands behind the card: the hub may
    // also have written the answer INTO that bubble, and then nothing else holds it
    const card = messages[i + 1];
    if (
      says(m) &&
      card?.kind === "report" &&
      !answeredBefore(card, m) &&
      answerFollows(messages, i + 2)
    )
      return;
    out.push({ message: m });
    if (!says(m) || m.status === "running" || !held.length) {
      return;
    }
    // the answer of the check: the card of its task, or (a hub-written closing line carries no
    // task) the one before it
    const at = held.findIndex((c) => c.agent_task_id === m.agent_task_id);
    const [found] = held.splice(at >= 0 ? at : held.length - 1, 1);
    const last = out.at(-1);
    if (found && last) last.report = found;
  });
  // a card whose answer has not come (yet, or at all) stays open where it was
  for (const card of [...own, ...held]) {
    const at = out.findIndex((x) => x.message.id > card.id);
    out.splice(at < 0 ? out.length : at, 0, { message: card });
  }
  return out;
}
