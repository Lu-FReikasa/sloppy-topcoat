// A page loaded before a hub update keeps running its old code against the new hub. The GUI's
// entry script has a hashed name per build, so "/" naming another one says there is a newer build.

/** The entry script a page names, or null. */
export function entryScript(page: Document): string | null {
  return page.querySelector('script[type="module"][src]')?.getAttribute("src") ?? null;
}

/** The entry script of the build the hub serves now when it is another one than this page runs,
 *  null when it is the same one, undefined when nobody can say (the hub restarts, is offline, or
 *  something else answered in its place). */
export async function otherBuild(): Promise<string | null | undefined> {
  const loaded = entryScript(document);
  if (!loaded) return undefined;
  try {
    const res = await fetch("/", { cache: "no-store" });
    if (!res.ok) return undefined;
    const served = entryScript(new DOMParser().parseFromString(await res.text(), "text/html"));
    if (served === null) return undefined;
    return served === loaded ? null : served;
  } catch {
    return undefined;
  }
}
