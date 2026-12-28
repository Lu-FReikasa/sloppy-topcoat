// A page loaded before a hub update keeps running its old code against the new hub. The GUI's
// entry script has a hashed name per build, so "/" naming another one says there is a newer build.

/** The entry script a page names, or null. */
export function entryScript(page: Document): string | null {
  return page.querySelector('script[type="module"][src]')?.getAttribute("src") ?? null;
}

/** Whether the hub now serves another build than the one this page runs. A hub that does not
 *  answer (restarting, offline) says nothing. */
export async function hubHasNewBuild(): Promise<boolean> {
  const loaded = entryScript(document);
  if (!loaded) return false;
  try {
    const res = await fetch("/", { cache: "no-store" });
    if (!res.ok) return false;
    const served = entryScript(new DOMParser().parseFromString(await res.text(), "text/html"));
    return served !== null && served !== loaded;
  } catch {
    return false;
  }
}
