import { useEffect, type RefObject } from "react";

/** Below this height (px) the messages need the room: the chat keeps its extras to a minimum. */
const LOW = 420;

/** Marks a chat in a low window or tile with `is-low` (talk.css). Style sheets cannot ask for the
 *  height here: it comes from the window's own layout, and the page is no size container. */
export function useLowRoom(room: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const el = room.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => el.classList.toggle("is-low", el.clientHeight < LOW));
    ro.observe(el);
    return () => ro.disconnect();
  }, [room]);
}
