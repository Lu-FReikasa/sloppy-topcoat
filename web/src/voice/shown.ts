import { createContext } from "react";

/** False while the page's window is kept mounted out of sight (one program at a time, D152). */
export const ShownContext = createContext(true);
