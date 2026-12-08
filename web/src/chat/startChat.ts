// A new conversation of any application, started from Start (#813): made at once, so Start lists it
// among the open chats right away, and shown in Start's chat view with that application's rights.
import type { ApiClient } from "../api/client";
import { requestOpen } from "../layout/intent";
import type { Workspace } from "../layout/types";
import { APPLICATIONS } from "./applications";
import { announceConversations } from "./openChats";

/** The applications a person may start a chat with: those of the navigation that are among the
 *  programs they have (the hub leaves out programs their role may not use), Start's own first. */
export function chatApplications(workspaces: readonly Pick<Workspace, "key">[]): string[] {
  const have = new Set(workspaces.map((w) => w.key));
  return APPLICATIONS.filter((a) => have.has(a));
}

/** Fired with the application whose window should show a new chat again (Start's own "New chat"). */
export const NEW_CHAT_EVENT = "topcoat:new-chat";

/** Starts a chat of `application` from `program` (Start); false when the hub refused. Start's own
 *  application opens a new chat in its window that is made only with its first message (#814), so
 *  a click that is never used leaves no empty conversation. Another application's chat is made at
 *  once and opened by its id, so Start lists it right away with that application's rights. */
export async function startChat(api: ApiClient, application: string, program: string): Promise<boolean> {
  if (application === program) {
    requestOpen({ module: "page.chat", props: {}, program });
    // a window that already shows a new chat (or one it made from it) starts afresh
    window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: application }));
    return true;
  }
  try {
    const c = await api.createConversation({ application });
    announceConversations();
    requestOpen({ module: "page.chat", props: { id: c.id }, program });
    return true;
  } catch {
    return false;
  }
}
