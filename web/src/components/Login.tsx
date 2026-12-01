import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { LanguageSwitch } from "./LanguageSwitch";
import { ShellPage } from "./ShellPage";

interface Props {
  onLogin: (token: string) => void;
  invalid?: boolean;
  /** The hub signs in with OIDC (D130): a "Sign in" button, the token field only for scripts. */
  oidc?: boolean;
  /** Why the last sign-in at the issuer did not work (the hub's short code), if it did not. */
  signInError?: string | null;
}

/** Where the button sends the browser: the hub's login, back to this page afterwards. */
export function loginHref(location: Pick<Location, "pathname" | "hash">): string {
  const next = `${location.pathname}${location.hash}`;
  return `/api/auth/login?${new URLSearchParams({ next }).toString()}`;
}

export function Login({ onLogin, invalid = false, oidc = false, signInError = null }: Props) {
  const { t } = useTranslation();
  const [token, setToken] = useState("");

  function submit(e: FormEvent) {
    e.preventDefault();
    const trimmed = token.trim();
    if (trimmed) onLogin(trimmed);
  }

  const tokenField = (
    <>
      <label htmlFor="dev-token">{t("login.tokenLabel")}</label>
      <input
        id="dev-token"
        type="password"
        autoComplete="off"
        value={token}
        onChange={(e) => setToken(e.target.value)}
      />
      <p className="muted small">{t("login.hint")}</p>
      <button type="submit" className={oidc ? undefined : "primary"} disabled={!token.trim()}>
        {t("login.submit")}
      </button>
    </>
  );

  return (
    <ShellPage>
      <form className="shell-card login" onSubmit={submit}>
        <h1>{t("login.heading")}</h1>
        {invalid && (
          <p className="error" role="alert">
            {t("login.invalid")}
          </p>
        )}
        {signInError && (
          <p className="error" role="alert">
            {signInError === "no_role"
              ? t("login.noRole")
              : t("login.signInFailed", { code: signInError })}
          </p>
        )}
        {oidc ? (
          <>
            <a className="button primary" href={loginHref(window.location)}>
              {t("login.signIn")}
            </a>
            <details>
              <summary>{t("login.tokenSection")}</summary>
              {tokenField}
            </details>
          </>
        ) : (
          tokenField
        )}
        <LanguageSwitch />
      </form>
    </ShellPage>
  );
}
