import { useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { openPlace } from "../files/place";
import { formatDateTime } from "../format";
import { tasksHref } from "../route";
import type { AgentProposal, FolderRelease, RestartTarget } from "../types";
import { GuideSteps } from "./GuideSteps";
import { SheetChangeCard } from "./SheetChangeCard";
import { TrustedSurface } from "./TrustedSurface";

/** A guide (D131): steps the person does themselves, framed on their screen. */
const GUIDE = "desktop.guide";

/**
 * The approval card of a proposed state change (D15, D83): what a click covers, and the click.
 * Part of the trusted shell (D113): it is drawn in a {@link TrustedSurface}, so a theme's CSS
 * cannot restyle, hide or replace its text and buttons (#856).
 */
export function ProposalCard({
  api,
  question,
  proposal: p,
  inSheet,
  onChanged,
}: {
  api: ApiClient;
  /** A sheet's change, decided in the sheet that shows it. */
  inSheet?: boolean;
  /** Without a question (a proposal from the inventory) there is no follow-up check. */
  question?: string;
  proposal: AgentProposal;
  onChanged: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const isGuide = p.capability === GUIDE;
  const isRelease = p.kind === "folder_release";
  const isScope = p.kind === "sheet_scope";
  // a way to a place, not an action (D139 item 4)
  const isPlace = p.kind === "open_place";
  const toSettings = p.input.place === "node_settings";

  async function decide(kind: "execute" | "refuse") {
    setBusy(true);
    setError(null);
    try {
      if (kind === "execute") {
        const done = await api.executeProposal(p.id);
        if (isPlace) openPlace(done.result?.output);
      } else await api.refuseProposal(p.id);
      onChanged();
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
      onChanged(); // the state may have changed (expired, already run)
    } finally {
      setBusy(false);
    }
  }

  /** The card's Stop or Skip of a running guide: it only takes something away. */
  async function control(what: "stop" | "skip") {
    setBusy(true);
    setError(null);
    try {
      await api.guideControl(p.id, what);
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(false);
      onChanged();
    }
  }

  /** "Did it help?" is an ordinary read-only task of its own. */
  async function check() {
    setChecking(true);
    setError(null);
    try {
      const prompt = t("proposal.followupPrompt", {
        capability: p.capability,
        node: p.node,
        input: JSON.stringify(p.input),
        question: question ?? "",
      });
      const created = await api.startAgentTask(prompt);
      window.location.hash = tasksHref(created.id).replace(/^#/, "");
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    } finally {
      setChecking(false);
    }
  }

  const pending = p.status === "pending";
  if (p.kind === "sheet_edit")
    return (
      <TrustedSurface>
        <article
          className={`proposal proposal-${p.status}`}
          data-testid="proposal"
        >
          <SheetChangeCard
            api={api}
            proposal={p}
            busy={busy}
            inSheet={inSheet}
            onDecide={(kind) => void decide(kind)}
          />
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </article>
      </TrustedSurface>
    );
  return (
    <TrustedSurface>
      <article className={`proposal proposal-${p.status}`} data-testid="proposal">
        <div className="detail-head">
          <h3>
            <code>{p.capability}</code> {t("proposal.on", { node: p.node })}
          </h3>
          <span className={`badge badge-proposal-${p.status}`}>
            {t(
              isPlace && p.status === "executed"
                ? "openPlace.opened"
                : `proposal.status.${p.status}`,
            )}
          </span>
        </div>
        {p.kind === "node_action" && (
          <p className="muted small" data-testid="proposal-node-action">
            {t("proposal.nodeAction")}
          </p>
        )}
        {isRelease && (
          <p
            className="folder-release-path"
            data-testid="proposal-folder-release"
          >
            {t("folderRelease.cardLine")}{" "}
            <code>{String(p.input.path ?? "")}</code>
          </p>
        )}
        {isPlace && <PlaceLine proposal={p} />}
        {isGuide ? (
          <>
            <p className="muted small">{t("guide.intro")}</p>
            <GuideSteps proposal={p} />
          </>
        ) : isRelease || isScope || isPlace ? null : (
          <code className="event-data">{JSON.stringify(p.input)}</code>
        )}
        {p.target && <TargetNow target={p.target} />}
        {p.preview && !isGuide && (
          <details open className="proposal-preview">
            <summary>
              {t(isPlace ? "openPlace.suggestion" : "proposal.preview")}
            </summary>
            <pre className="diff">{p.preview}</pre>
          </details>
        )}
        <dl className="proposal-facts">
          <dt>{t("proposal.reason")}</dt>
          <dd>{p.reason}</dd>
          <dt>{t("proposal.effect")}</dt>
          <dd>{p.effect}</dd>
          <dt>{t("proposal.whoNotices")}</dt>
          <dd>{p.who_notices}</dd>
          <dt>{t("proposal.wayBack")}</dt>
          <dd>{p.way_back}</dd>
        </dl>
        {pending && p.expires_at && (
          <p className="muted small">
            {t("proposal.expires", {
              when: formatDateTime(p.expires_at, i18n.language),
            })}
          </p>
        )}
        {pending && (
          <div className="dialog-actions">
            {isScope ? (
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => void decide("execute")}
              >
                {t("sheetScope.give", { count: Number(p.input.days) })}
              </button>
            ) : isPlace ? (
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => void decide("execute")}
              >
                {t(toSettings ? "openPlace.openSettings" : "openPlace.open")}
              </button>
            ) : (
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => void decide("execute")}
              >
                {busy
                  ? t("proposal.running")
                  : isGuide
                    ? t("guide.showMe")
                    : isRelease
                      ? t("folderRelease.release")
                      : t("proposal.run")}
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => void decide("refuse")}
            >
              {t("proposal.refuse")}
            </button>
          </div>
        )}
        {p.status === "running" && (
          <p className="notice" role="status">
            {t("proposal.running")}
          </p>
        )}
        {p.status === "executed" && isGuide && (
          <GuideRun
            proposal={p}
            busy={busy}
            onControl={(what) => void control(what)}
          />
        )}
        {p.status === "executed" && isRelease && (
          <ReleaseDone api={api} proposal={p} onChanged={onChanged} />
        )}
        {p.status === "executed" && isScope && (
          <p className="notice" role="status">
            {t("sheetScope.given")}
          </p>
        )}
        {p.status === "executed" && isPlace && (
          <div className="dialog-actions">
            <button type="button" onClick={() => openPlace(p.result?.output)}>
              {t(
                toSettings ? "openPlace.againSettings" : "openPlace.again",
              )}
            </button>
          </div>
        )}
        {p.status === "executed" &&
          !isGuide &&
          !isRelease &&
          !isScope &&
          !isPlace && (
          <>
            <p className="notice">{t("proposal.done")}</p>
            <pre>{JSON.stringify(p.result?.output ?? {}, null, 2)}</pre>
            {question !== undefined && (
              <button
                type="button"
                disabled={checking}
                onClick={() => void check()}
              >
                {t("proposal.check")}
              </button>
            )}
          </>
        )}
        {p.status === "failed" && (
          <p className="error" role="alert">
            {t("proposal.failed", { message: p.result?.error?.message ?? "" })}
          </p>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </article>
    </TrustedSurface>
  );
}

/** Where the card goes: the file and its lines, or the settings page of the node. */
function PlaceLine({ proposal: p }: { proposal: AgentProposal }) {
  const { t } = useTranslation();
  const { place, path, from, to } = p.input;
  if (place === "node_settings")
    return (
      <p data-testid="proposal-place">
        {t("openPlace.settings", { node: p.node })}
      </p>
    );
  return (
    <p className="folder-release-path" data-testid="proposal-place">
      <code>{String(path ?? "")}</code>{" "}
      {from === to
        ? t("openPlace.line", { from: String(from) })
        : t("openPlace.lines", { from: String(from), to: String(to) })}
    </p>
  );
}

/** A folder released by this card (D137): until when, and ending it early. */
function ReleaseDone({
  api,
  proposal: p,
  onChanged,
}: {
  api: ApiClient;
  proposal: AgentProposal;
  onChanged: () => void;
}) {
  const { t, i18n } = useTranslation();
  const out = (p.result?.output ?? {}) as Partial<FolderRelease>;
  const [ended, setEnded] = useState<string | null>(out.ended_at ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function end() {
    if (!out.id) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.revokeFolderRelease(out.id);
      setEnded(r.ended_at ?? new Date().toISOString());
      onChanged();
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="notice" role="status" data-testid="folder-release-done">
        {ended
          ? t("folderRelease.ended")
          : t("folderRelease.until", {
              when: out.expires_at
                ? formatDateTime(out.expires_at, i18n.language)
                : "?",
            })}
      </p>
      {!ended && out.id && (
        <div className="dialog-actions">
          <button type="button" disabled={busy} onClick={() => void end()}>
            {t("folderRelease.end")}
          </button>
        </div>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

/** A started guide: Stop and Skip while it runs; why it did not start when the PC refused. */
function GuideRun({
  proposal: p,
  busy,
  onControl,
}: {
  proposal: AgentProposal;
  busy: boolean;
  onControl: (what: "stop" | "skip") => void;
}) {
  const { t } = useTranslation();
  const output = (p.result?.output ?? {}) as {
    started?: boolean;
    refused?: { code?: string; step?: number };
  };
  if (output.started === false)
    return (
      <p className="error" role="alert">
        {t("guide.refused", { code: output.refused?.code ?? "?" })}
      </p>
    );
  if (p.result?.guide?.ended) return null;
  return (
    <>
      <p className="muted small" role="status">
        {t("guide.following")}
      </p>
      <div className="dialog-actions">
        <button type="button" disabled={busy} onClick={() => onControl("skip")}>
          {t("guide.skip")}
        </button>
        <button type="button" disabled={busy} onClick={() => onControl("stop")}>
          {t("guide.stop")}
        </button>
      </div>
    </>
  );
}

/** The restart's target as it was when the card was made: what the person is about to restart
 *  and what shares its stack (D132 section 6). Facts for the decision; the action is the line above. */
function TargetNow({ target: x }: { target: RestartTarget }) {
  const { t, i18n } = useTranslation();
  const since = formatDateTime(x.started_at ?? null, i18n.language);
  const peers = x.peers ?? [];
  // a target that could not be read has no facts: no empty list under the heading
  const facts = Boolean(
    x.image ||
    x.state ||
    (x.networks && x.networks.length > 0) ||
    x.compose_project,
  );
  return (
    <section className="proposal-target" data-testid="proposal-target">
      <h4>
        {t("proposal.target.heading", {
          when: formatDateTime(x.at, i18n.language) ?? x.at,
        })}
      </h4>
      {facts && (
        <dl className="proposal-facts">
          {x.image && (
            <>
              <dt>{t("proposal.target.image")}</dt>
              <dd>
                <code>{x.image}</code>
              </dd>
            </>
          )}
          {x.state && (
            <>
              <dt>{t("proposal.target.state")}</dt>
              <dd>
                {since
                  ? t("proposal.target.stateSince", { state: x.state, since })
                  : x.state}
                {x.restart_count != null &&
                  x.restart_count > 0 &&
                  ` · ${t("proposal.target.restarts", { count: x.restart_count })}`}
              </dd>
            </>
          )}
          {x.networks && x.networks.length > 0 && (
            <>
              <dt>{t("proposal.target.networks")}</dt>
              <dd>{x.networks.join(", ")}</dd>
            </>
          )}
          {x.compose_project && (
            <>
              <dt>{t("proposal.target.project")}</dt>
              <dd>
                <code>{x.compose_project}</code>
                {peers.length > 0 && (
                  <ul className="proposal-target-peers">
                    {peers.map((peer) => (
                      <li key={peer.name ?? ""}>
                        <code>{peer.name}</code> {peer.state}
                      </li>
                    ))}
                  </ul>
                )}
              </dd>
            </>
          )}
        </dl>
      )}
      {x.unavailable && (
        <p className="warn-text small">
          {t("proposal.target.unavailable", { why: x.unavailable })}
        </p>
      )}
    </section>
  );
}
