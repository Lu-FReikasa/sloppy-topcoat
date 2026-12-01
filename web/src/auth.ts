// Dev-token storage. localStorage may be unavailable (private mode, blocked
// storage), so every access is guarded.

export const TOKEN_KEY = "topcoat.devToken";

export function loadToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function saveToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // ignore: the token then only lives for this page load
  }
}

export function clearToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore
  }
}

/** Stands for a sign-in session (OIDC, D130): the browser's cookie authenticates, no header is sent. */
export const SESSION = "session";

/** The Authorization header of a token, none for a sign-in session. */
export function authHeaders(token: string): Record<string, string> {
  return token === SESSION ? {} : { Authorization: `Bearer ${token}` };
}

/** Whether the hub signs in with OIDC, and whether this browser already holds a session. */
export async function probeSession(
  fetchImpl: typeof fetch = globalThis.fetch,
): Promise<{ oidc: boolean; signedIn: boolean }> {
  try {
    const config = await fetchImpl("/api/auth/config", { headers: { Accept: "application/json" } });
    const oidc = config.ok && ((await config.json()) as { oidc?: unknown }).oidc === true;
    if (!oidc) return { oidc: false, signedIn: false };
    const me = await fetchImpl("/api/me", { headers: { Accept: "application/json" } });
    return { oidc: true, signedIn: me.ok };
  } catch {
    return { oidc: false, signedIn: false };
  }
}

/** Ends the session at the hub, then at the issuer when the hub names its logout page. */
export async function endSession(
  fetchImpl: typeof fetch = globalThis.fetch,
  go: (url: string) => void = (url) => window.location.assign(url),
): Promise<void> {
  try {
    const res = await fetchImpl("/api/auth/logout", { method: "POST" });
    const body = res.ok ? ((await res.json()) as { end_session_url?: unknown }) : {};
    if (typeof body.end_session_url === "string") go(body.end_session_url);
  } catch {
    // the cookie stays until it ends; the page shows the sign-in anyway
  }
}

/** The hub's code of a failed sign-in (`?signin_error=…`), taken out of the address. */
export function takeSignInError(): string | null {
  try {
    const url = new URL(window.location.href);
    const code = url.searchParams.get("signin_error");
    if (code === null) return null;
    url.searchParams.delete("signin_error");
    window.history.replaceState(null, "", url.toString());
    // keep only the code's own letters: "no_role" stays, "<b>x</b>" becomes "bbxb"
    return code.replace(/[^a-z_]/g, "").slice(0, 40) || null;
  } catch {
    return null;
  }
}
