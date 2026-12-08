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

/** Makes a conversation of `application` and opens it in `program` (Start); null when the hub
 *  refused. Nothing else is chosen: the hub gives the application's own rights and model. */
export async function startChat(api: ApiClient, application: string, program: string): Promise<string | null> {
  try {
    const c = await api.createConversation({ application });
    announceConversations();
    requestOpen({ module: "page.chat", props: { id: c.id }, program });
    return c.id;
  } catch {
    return null;
  }
}
