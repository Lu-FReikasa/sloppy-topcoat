import { Component, Suspense, type ErrorInfo, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { LayoutWindow, UiModuleInfo } from "../types";
import { moduleMeta } from "./meta";
import { PageLoadError, reloadGui } from "./lazyPage";
import { renderModule, type ModuleCtx, type WindowCtx } from "./render";

interface BoundaryProps {
  label: string;
  children: ReactNode;
  retryLabel: string;
  reloadLabel: string;
  failedLabel: string;
}

/** One page that fails must not take the whole workspace down with it. */
class Boundary extends Component<BoundaryProps, { error: Error | null }> {
  state = { error: null as Error | null };
  /** clicks on retry that drew this window's page again */
  retries = 0;

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`window ${this.props.label} failed:`, error, info.componentStack);
  }

  /** A page whose chunk could not be fetched after a hub update stays missing: reload the GUI
   *  (the desktop state is on the hub). Other failures draw the page again once; a window that
   *  fails a second time reloads the GUI too, which may be older than the hub. */
  retry() {
    if (this.reloads()) {
      reloadGui();
      return;
    }
    this.retries++;
    this.setState({ error: null });
  }

  /** Whether the next click reloads the whole GUI. The button says so: text typed in the other
   *  windows is lost then. */
  reloads() {
    return this.state.error instanceof PageLoadError || this.retries > 0;
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="ws-failed" role="alert">
        <p className="bad">{this.props.failedLabel}</p>
        <p className="muted small">{this.state.error.message}</p>
        <button type="button" onClick={() => this.retry()}>
          {this.reloads() ? this.props.reloadLabel : this.props.retryLabel}
        </button>
      </div>
    );
  }
}

interface Props {
  win: LayoutWindow;
  ctx: ModuleCtx;
  winCtx: WindowCtx;
  info?: UiModuleInfo;
}

/** The content of one window: the module, or the reason there is none. */
export function ModuleView({ win, ctx, winCtx, info }: Props) {
  const { t } = useTranslation();
  const meta = moduleMeta(win.module);
  if (!meta) {
    return (
      <p className="muted ws-note" role="status">
        {t("layout.unknownModule", { module: win.module })}
      </p>
    );
  }
  const title = t(meta.titleKey);
  if (info && !info.allowed) {
    return (
      <p className="bad ws-note" role="status">
        ⊘ {t("layout.blocked", { module: title })}
      </p>
    );
  }
  return (
    <Boundary
      label={win.id}
      retryLabel={t("layout.retry")}
      reloadLabel={t("layout.reload")}
      failedLabel={t("layout.failed", { module: title })}
    >
      <div className="ws-page" data-module={win.module}>
        <Suspense fallback={<p className="muted ws-loading">{t("app.loading")}</p>}>
          {renderModule(win.module, ctx, win.props ?? {}, winCtx)}
        </Suspense>
      </div>
    </Boundary>
  );
}

