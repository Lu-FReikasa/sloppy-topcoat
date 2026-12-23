/** Is the person typing somewhere this key belongs to (a field, an editor)? Asks the key's own path:
 *  for a field in a shadow root (`shell/TrustedSurface.tsx`) `event.target` is only its host. */
export function typing(event: Event): boolean {
  const target = event.composedPath()[0] ?? event.target;
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}
