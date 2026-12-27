// The cards of a message that waits for the person's click (MessageBlock): a request or a proposal of an
// application, and an order with its mandate. Drawn in the trusted shell's surface (D113).
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { TrustedSurface } from "../shell/TrustedSurface";
import { messageLabel, messageType } from "./messages";
import type { OrderRelease, ProjectMessageInfo, ProjectNode } from "./types";

/** A value of a payload as plain text: numbers and words as they are, lists one item per line, and
 *  anything nested as compact JSON. Never markup: a message may come from a stranger, so it is shown
 *  as data and nothing in it is acted on. */
function plain(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  if (Array.isArray(value))
    return value
      .map((v) => (typeof v === "string" ? v : JSON.stringify(v)))
      .join("\n");
  return JSON.stringify(value);
}

/** The class names of a message's facts. */
export type FactsLook = Record<"facts" | "note" | "ok" | "bad" | "payload" | "text", string | undefined>;

/** Those of the trusted surface, whose own sheet (`trustedStyle.ts`) knows none of the page's. */
const ON_CARD: FactsLook = {
  facts: "proposal-facts",
  note: "muted small",
  ok: "ok-text",
  bad: "error",
  payload: "change-fields",
  text: "plain-text",
};

/** What a message adds to its node: its type, from where to where, its state and round, how far to
 *  trust it, what the code checked, and the payload as the registry saw it. */
export function MessageFacts({
  info,
  look = ON_CARD,
}: {
  info: ProjectMessageInfo;
  look?: FactsLook;
}) {
  const { t, i18n } = useTranslation();
  const spec = messageType(info.type);
  return (
    <>
      <dl className={look.facts}>
        <dt>{t("project.messageType")}</dt>
        <dd>{messageLabel(info.type, i18n.language)}</dd>
        <dt>{t("project.messageRoute")}</dt>
        <dd>
          {t(`project.apps.${info.from}`, { defaultValue: info.from })} →{" "}
          {t(`project.apps.${info.to}`, { defaultValue: info.to })}
        </dd>
        <dt>{t("project.messageState")}</dt>
        <dd>
          {t(`project.messageStates.${info.state}`, {
            defaultValue: info.state,
          })}
        </dd>
        <dt>{t("project.messageRound")}</dt>
        <dd>{info.round}</dd>
        {info.trust && (
          <>
            <dt>{t("project.messageTrust")}</dt>
            <dd>{t(`project.trusts.${info.trust}`)}</dd>
          </>
        )}
        {spec?.needsReview && (
          <>
            <dt>{t("project.messageReview")}</dt>
            <dd>{t("project.messageNeedsReview")}</dd>
          </>
        )}
      </dl>
      {info.trust === "foreign" && (
        <p role="note" className={look.note}>
          {t("project.messageForeign")}
        </p>
      )}
      {info.verification && (
        <p role="status" className={info.verification.ok ? look.ok : look.bad}>
          {info.verification.ok
            ? t("project.verified")
            : t("project.notVerified", {
                problems: (info.verification.issues ?? []).join("; "),
              })}
        </p>
      )}
      {info.payload && Object.keys(info.payload).length > 0 && (
        <dl className={look.payload} aria-label={t("project.messagePayload")}>
          {Object.entries(info.payload).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>
                <pre className={look.text}>{plain(value)}</pre>
              </dd>
            </div>
          ))}
        </dl>
      )}
    </>
  );
}

/** A request or proposal that waits: what it says and the click it waits for, together. */
function DecisionCard({
  info,
  accept,
  onDecide,
}: {
  info: ProjectMessageInfo;
  /** the words of the click that says yes */
  accept: string;
  onDecide: (confirm: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <TrustedSurface>
      <section aria-label={t("project.message")}>
        <h4>{t("project.message")}</h4>
        <MessageFacts info={info} />
        <div className="dialog-actions">
          <button type="button" onClick={() => onDecide(true)}>
            {accept}
          </button>
          <button type="button" onClick={() => onDecide(false)}>
            {t("project.decline")}
          </button>
        </div>
      </section>
    </TrustedSurface>
  );
}

/** The card of an order that waits: the message itself, then exactly what a mandate would cover, taken
 *  from the order; the person may only choose how long it runs, add their words and say whether the
 *  hub may push the branch. */
function OrderCard({
  node,
  info,
  onRelease,
  onDecide,
}: {
  node: ProjectNode;
  info: ProjectMessageInfo;
  onRelease: (body: OrderRelease) => void;
  onDecide: (confirm: boolean) => void;
}) {
  const { t } = useTranslation();
  const [days, setDays] = useState(14);
  const [text, setText] = useState("");
  const [push, setPush] = useState(true);
  const order = (info.payload ?? {}) as { repo?: string; branch?: string };
  return (
    <TrustedSurface>
      <section aria-label={t("project.message")}>
        <h4>{t("project.message")}</h4>
        <MessageFacts info={info} />
      </section>
      <section aria-label={t("project.orderCard")}>
        <h4>{t("project.orderCard")}</h4>
        <dl className="proposal-facts">
          <dt>{t("project.mandateRepo")}</dt>
          <dd>{order.repo}</dd>
          <dt>{t("project.mandateBranch")}</dt>
          <dd>
            <code>{order.branch}</code>
          </dd>
          <dt>{t("project.mandateActions")}</dt>
          <dd>create_prototype, fix</dd>
        </dl>
        <p className="muted small">{t("project.mandateNotCovered")}</p>
        <div className="dialog-actions">
          <button type="button" onClick={() => onDecide(true)}>
            {t("project.releaseOnce")}
          </button>
          <button type="button" onClick={() => onDecide(false)}>
            {t("project.decline")}
          </button>
        </div>
        <fieldset>
          <legend>{t("project.mandateGive")}</legend>
          <label>
            {t("project.mandateDays")}
            <input
              type="number"
              min={1}
              max={90}
              value={days}
              onChange={(e) =>
                setDays(Math.min(90, Math.max(1, Number(e.target.value) || 1)))
              }
            />
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={push}
              onChange={(e) => setPush(e.target.checked)}
            />
            {t("project.mandatePush")}
          </label>
          <label>
            {t("project.mandateText")}
            <input
              value={text}
              maxLength={2000}
              onChange={(e) => setText(e.target.value)}
            />
          </label>
          <div className="dialog-actions">
            <button
              type="button"
              data-node={node.id}
              onClick={() => onRelease({ days, text, push })}
            >
              {t("project.mandateRelease")}
            </button>
          </div>
        </fieldset>
      </section>
    </TrustedSurface>
  );
}

/** The click a message waits for, or none. */
function askOf(info: ProjectMessageInfo): "order" | "request" | "proposal" | null {
  if (info.state !== "awaiting_click") return null;
  if (info.type === "project.order") return "order";
  if (info.type.endsWith(".request")) return "request";
  return info.type.endsWith(".proposal") ? "proposal" : null;
}

export const waitsForClick = (info: ProjectMessageInfo): boolean => askOf(info) !== null;

/** The card of a message that waits for a click; nothing for any other. */
export function MessageCard({
  api,
  node,
  info,
  run,
}: {
  api: ApiClient;
  node: ProjectNode;
  info: ProjectMessageInfo;
  /** makes the call and says how it went */
  run: (call: () => Promise<unknown>) => void;
}) {
  const { t } = useTranslation();
  const ask = askOf(info);
  if (ask === "order")
    return (
      <OrderCard
        node={node}
        info={info}
        onRelease={(body) => run(() => api.releaseProjectOrder(node.id, body))}
        onDecide={(confirm) => run(() => api.decideProjectRequest(node.id, confirm))}
      />
    );
  if (ask === "request")
    return (
      <DecisionCard
        info={info}
        accept={t("project.confirm")}
        onDecide={(confirm) => run(() => api.decideProjectRequest(node.id, confirm))}
      />
    );
  if (ask === "proposal")
    return (
      <DecisionCard
        info={info}
        accept={t("project.proposalAccept")}
        onDecide={(confirm) => run(() => api.decideProjectProposal(node.id, confirm))}
      />
    );
  return null;
}
