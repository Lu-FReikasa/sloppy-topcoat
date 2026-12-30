// The pages of the trusted shell that stand before anybody's look is loaded: sign-in, loading and
// the failure page (ARCHITECTURE D113). They are drawn in the built-in default look, ASCII, with its
// animations: the sheet shipped with the client, never a person's or a custom theme.
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ASCII_SHELL_CSS } from "../desktop/asciiTheme";
import { safeCss, resolveTheme } from "../desktop/theme";
import { DEFAULT_HUE } from "../desktop/tune";

export function ShellPage({ children, busy = false }: { children: ReactNode; busy?: boolean }) {
  const look = resolveTheme(null);
  return (
    <div
      className={`dt-root dt-look-${look.base ?? "terminal"} dt-theme-${look.key} shell-root`}
      style={{ ["--ws-hue" as string]: String(DEFAULT_HUE), ["--dt-ms" as string]: `${look.motion.ms}ms` }}
    >
      <style>{safeCss(look)}</style>
      <style>{ASCII_SHELL_CSS}</style>
      <main className="shell-page dt-stage" aria-busy={busy || undefined}>
        {/* the stage clips (the rain); what is on it scrolls in a low window */}
        <div className="shell-scroll">
          <span className="shell-mark" aria-hidden="true">
            topcoat
          </span>
          {children}
        </div>
      </main>
    </div>
  );
}

export function ShellLoading() {
  const { t } = useTranslation();
  return (
    <ShellPage busy>
      <p className="shell-loading" role="status">
        {t("layout.loading")}
      </p>
    </ShellPage>
  );
}

interface FailureProps {
  /** The hub did not answer at all (errors.ts, hubUnreachable). */
  unreachable: boolean;
  /** The technical reason, shown small under the actions. */
  detail?: string | null;
  onRetry: () => Promise<unknown> | void;
}

/** The workspaces could not be loaded: says why in words, offers one action, keeps the detail
 *  small. The page also comes back by itself: the stream's return reloads the workspaces. */
export function ShellFailure({ unreachable, detail, onRetry }: FailureProps) {
  const { t } = useTranslation();
  const [trying, setTrying] = useState(false);
  const retry = async () => {
    setTrying(true);
    try {
      await onRetry();
    } finally {
      setTrying(false);
    }
  };
  return (
    <ShellPage>
      <section className="shell-card card" role="alert" aria-labelledby="shell-failure-title">
        <h1 id="shell-failure-title">{t(unreachable ? "shell.unreachable" : "shell.failed")}</h1>
        <p>{t(unreachable ? "shell.unreachableHint" : "shell.failedHint")}</p>
        <button type="button" className="primary" onClick={() => void retry()} disabled={trying}>
          {t(trying ? "shell.retrying" : "layout.retry")}
        </button>
        {detail && <p className="shell-detail">{t("shell.details", { detail })}</p>}
      </section>
    </ShellPage>
  );
}
