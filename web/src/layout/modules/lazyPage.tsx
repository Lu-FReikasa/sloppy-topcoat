// Program pages load on first use (#509): each page is its own chunk, so the shell (desktop,
// taskbar, palette, chat) paints without Sheets, the block editor, Development and the rest.
import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/** A page's chunk could not be fetched: the network dropped, or the hub was updated and the old
 *  build's files are gone. React keeps a failed lazy load for good, so the window's retry reloads
 *  the GUI (ModuleView); the desktop state is on the hub. */
export class PageLoadError extends Error {
  constructor(cause: unknown) {
    super(cause instanceof Error ? cause.message : String(cause));
    this.name = "PageLoadError";
  }
}

/** A page that is fetched when it is first drawn (inside a Suspense). */
export function lazyPage<P extends object>(
  load: () => Promise<ComponentType<P>>,
): LazyExoticComponent<ComponentType<P>> {
  return lazy(async () => {
    try {
      return { default: await load() };
    } catch (err: unknown) {
      throw new PageLoadError(err);
    }
  });
}

/** Load the GUI again: the new build's index names the chunks that exist now. */
export function reloadGui(): void {
  window.location.reload();
}
