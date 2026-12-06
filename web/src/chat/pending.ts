// The first message of a new conversation (a report asked about in the library) waits here until the new conversation is open and
// the chat page sends it. localStorage, not sessionStorage: in the desktop client a document in a window of its own hands the chat
// over to the chat's own window, another web view with its own sessionStorage (#339 review); all web views of the client share
// localStorage. A message that waited longer than MAX_AGE_MS is dropped, so a chat opened much later does not send it.
const KEY = "topcoat.pendingPrompt";
const MAX_AGE_MS = 120_000; // two minutes

export function setPendingPrompt(conversationId: string, text: string): void {
  try {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ id: conversationId, text, at: Date.now() }),
    );
  } catch {
    /* storage blocked: the conversation opens empty and the user types again */
  }
}

/** The waiting message for this conversation, removed on read; null if there is none.
 *  @public (read by the chat once #494 is merged) */
export function takePendingPrompt(conversationId: string): string | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return null;
    const v = JSON.parse(raw) as { id?: unknown; text?: unknown; at?: unknown };
    if (typeof v.at !== "number" || Math.abs(Date.now() - v.at) > MAX_AGE_MS) {
      window.localStorage.removeItem(KEY);
      return null;
    }
    if (v.id !== conversationId || typeof v.text !== "string") return null;
    window.localStorage.removeItem(KEY);
    return v.text;
  } catch {
    return null;
  }
}
