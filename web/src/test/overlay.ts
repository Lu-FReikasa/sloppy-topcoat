import { installEscape } from "../desktop/client";

/** The page inside the desktop client: Esc is the client's key there, and a page that does not take
 *  it is hidden, which takes the focus from it. `hidden()` counts how often that happened. */
export function inOverlay(): { esc: () => void; hidden: () => number; stop: () => void } {
  let hidden = 0;
  const client: { escape?: () => void; leave: () => void } = {
    leave: () => {
      hidden++;
      window.dispatchEvent(new Event("blur"));
    },
  };
  const page = window as unknown as { topcoatClient?: typeof client };
  page.topcoatClient = client;
  const uninstall = installEscape();
  return {
    esc: () => client.escape?.(),
    hidden: () => hidden,
    stop: () => {
      uninstall();
      delete page.topcoatClient;
    },
  };
}
