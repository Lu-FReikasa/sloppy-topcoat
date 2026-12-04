/** Fired whenever something changed the memory (a note written or corrected in a chat, a
 *  question answered, an edit on the memory page): the open questions are looked at again. */
export const MEMORY_CHANGED = "memory-changed";

export function announceMemoryChange(): void {
  window.dispatchEvent(new Event(MEMORY_CHANGED));
}
