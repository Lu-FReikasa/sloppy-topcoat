import { createContext } from "react";

/** The place a program window keeps for the assistant's figure (below the open chats, in the rail on
 *  the left); null where a window has none. The chat draws its figure there, because the chat knows
 *  what it is doing. */
export const FigureSlotContext = createContext<HTMLElement | null>(null);
