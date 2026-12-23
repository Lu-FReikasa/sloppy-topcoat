/** The handbook pages of the GUI in the wiki's address: "app:page.sheets" where a page of the
 *  person has its id (the hub's handbook.PREFIX). */
const PREFIX = "app:";

/** The folder's key among the closed ones; no folder of the person can have it (a path holds no
 *  leading separator). */
export const APP_FOLDER = "/app";

export const appPageId = (view: string): string => PREFIX + view;

/** The view of a page of the GUI, or undefined for a page of the person's own. */
export const appView = (id: string | undefined): string | undefined => (id?.startsWith(PREFIX) ? id.slice(PREFIX.length) : undefined);
