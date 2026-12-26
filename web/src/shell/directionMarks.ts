/** The characters that set or turn the reading direction (Unicode's `Bidi_Control`): the marks
 *  (U+061C, U+200E, U+200F), the embeddings and overrides (U+202A to U+202E) and the isolates
 *  (U+2066 to U+2069). */
const DIRECTION = /[\u{61c}\u{200e}\u{200f}\u{202a}-\u{202e}\u{2066}-\u{2069}]/gu;

/** A character by its number, as the cards write it: `[U+202E]`. */
export function byNumber(c: string): string {
  return `[U+${(c.codePointAt(0) ?? 0).toString(16).toUpperCase().padStart(4, "0")}]`;
}

/** The text with every character that turns the reading direction written as its number, so the
 *  text reads in the order it is stored in. */
export function markDirections(text: string): string {
  return text.replace(DIRECTION, byNumber);
}

function markIn(node: Node): void {
  if (node.nodeType === Node.TEXT_NODE) {
    // what stands in a field is the person's to edit and is sent as it is
    if (node.parentNode?.nodeName === "TEXTAREA") return;
    const text = node.nodeValue ?? "";
    const marked = markDirections(text);
    // written only when it differs: the write is seen by the observer again
    if (marked !== text) node.nodeValue = marked;
    return;
  }
  node.childNodes.forEach(markIn);
}

/** A ref for a card whose click approves what it says: every text in it, now and later, is shown
 *  with {@link markDirections}. It works on the drawn text, so a card's parts need no call of their
 *  own and what a click sends stays as it is. React keeps its text nodes and rewrites one only when
 *  its text changes; the observer runs after that and before the next paint. */
export function showDirections(card: HTMLElement | null): (() => void) | undefined {
  if (!card) return undefined;
  markIn(card);
  const observer = new MutationObserver((changes) => {
    for (const change of changes) {
      if (change.type === "characterData") markIn(change.target);
      else change.addedNodes.forEach(markIn);
    }
  });
  observer.observe(card, { childList: true, characterData: true, subtree: true });
  return () => observer.disconnect();
}
