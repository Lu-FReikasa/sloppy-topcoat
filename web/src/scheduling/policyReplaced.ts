/** Fired when the node policy was replaced as a whole (a state restored, or the reset): each card of
 *  the page shows what is stored now, or its next save would write the old state back. */
const REPLACED = "node-policy-replaced";

export function announcePolicyReplaced(): void {
  window.dispatchEvent(new Event(REPLACED));
}

/** Calls `again` after each replacement; returns how to stop. */
export function onPolicyReplaced(again: () => void): () => void {
  window.addEventListener(REPLACED, again);
  return () => window.removeEventListener(REPLACED, again);
}
