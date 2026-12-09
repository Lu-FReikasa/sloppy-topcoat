import { useTranslation } from "react-i18next";
import type {
  AgentProposal,
  GuideEvent,
  GuidePlan,
  GuideStep,
  GuideTarget,
} from "../types";

/** Characters that turn or hide text, the set a step's line refuses (C0/C1 controls, line and
 *  paragraph separators, Unicode 15.1 category Cf): a name copied from another program shows
 *  without them.
 *  Matches the control characters, zero-width marks and bidi controls, e.g. the U+202E in
 *  "Safe\u202eexe.txt"; rejects every character of "Advanced display". */
export const HIDDEN =
  // eslint-disable-next-line no-control-regex -- taking control characters out is the point
  /[\u{0}-\u{1f}\u{7f}-\u{9f}\u{ad}\u{600}-\u{605}\u{61c}\u{6dd}\u{70f}\u{890}-\u{891}\u{8e2}\u{180e}\u{200b}-\u{200f}\u{2028}-\u{202e}\u{2060}-\u{206f}\u{feff}\u{fff9}-\u{fffb}\u{110bd}\u{110cd}\u{13430}-\u{1343f}\u{1bca0}-\u{1bca3}\u{1d173}-\u{1d17a}\u{e0001}\u{e0020}-\u{e007f}]/gu;
/** How much of a name, a program and a path the card shows (the hub's preview cuts alike). */
const NAME_CHARS = 80;
const PROGRAM_CHARS = 60;
const PATH_CHARS = 260;

function shown(text: string, limit = NAME_CHARS): string {
  const clean = text.replace(HIDDEN, "").trim();
  return clean.length <= limit ? clean : `${clean.slice(0, limit - 1)}…`;
}

export function guidePlan(p: AgentProposal): GuidePlan | null {
  const plan = (p.input as { plan?: unknown }).plan;
  if (!plan || typeof plan !== "object") return null;
  const steps = (plan as { steps?: unknown }).steps;
  return Array.isArray(steps) ? (plan as GuidePlan) : null;
}

/** The last event of each step, by its index. */
export function stepStates(events: GuideEvent[]): Map<number, GuideEvent> {
  return new Map(events.map((e) => [e.step, e] as const));
}

function Target({ target }: { target: GuideTarget }) {
  const { t } = useTranslation();
  const last = target.path[target.path.length - 1];
  const name = last ? shown(last.name) : "";
  return (
    <>
      {t(name ? "guide.target" : "guide.targetUnnamed", {
        control: last?.control_type ?? "",
        name,
        program: shown(target.window.process, PROGRAM_CHARS),
      })}
    </>
  );
}

function Expect({ step }: { step: GuideStep }) {
  const { t } = useTranslation();
  const e = step.expect;
  if (e.kind === "window")
    return (
      <>
        {t("guide.expect.window", {
          program: shown(e.window.process, PROGRAM_CHARS),
        })}
      </>
    );
  if (e.kind === "appears")
    return (
      <>
        {t("guide.expect.appears")} <Target target={e.target} />
      </>
    );
  const text =
    e.kind === "toggled"
      ? t(`guide.expect.toggled_${e.state}`)
      : t(`guide.expect.${e.kind}`);
  return (
    <>
      {text}
      {e.target && (
        <>
          {" "}
          (<Target target={e.target} />)
        </>
      )}
    </>
  );
}

/** Every step of a guide, in the person's language, with its state once the guide runs. */
export function GuideSteps({ proposal: p }: { proposal: AgentProposal }) {
  const { t } = useTranslation();
  const plan = guidePlan(p);
  if (!plan) return null;
  const progress = p.result?.guide;
  const states = stepStates(progress?.events ?? []);
  return (
    <div className="guide" data-testid="guide-steps">
      {(p.guide_sensitive ?? []).map((s) => (
        <p key={s.page} className="warn-text guide-sensitive" role="note">
          {t("guide.sensitive", { page: s.page })}
          {s.why && <span className="muted small"> {s.why}</span>}
        </p>
      ))}
      <ol className="guide-steps">
        {plan.steps.map((step, i) => {
          const ev = states.get(i);
          return (
            <li
              key={i}
              className={
                ev ? `guide-step guide-step-${ev.state}` : "guide-step"
              }
              aria-current={ev?.state === "active" ? "step" : undefined}
            >
              <div className="guide-say">
                <strong>{step.say.replace(HIDDEN, "")}</strong>
                {ev && (
                  <span className={`badge badge-guide-${ev.state}`}>
                    {t(`guide.state.${ev.state}`)}
                  </span>
                )}
              </div>
              <ul className="muted small guide-facts">
                {step.open?.kind === "settings" && (
                  <li>{t("guide.openSettings", { page: step.open.page })}</li>
                )}
                {step.open?.kind === "explorer_select" && (
                  <li>
                    {t("guide.openExplorer", {
                      path: shown(step.open.path, PATH_CHARS),
                    })}
                  </li>
                )}
                <li>
                  <Target target={step.target} />
                </li>
                <li>
                  {t("guide.next")} <Expect step={step} />
                </li>
                {ev?.offscreen && ev.state === "active" && (
                  <li>{t("guide.offscreen")}</li>
                )}
                {ev?.reason && (
                  <li>{t(`guide.reason.${ev.reason}`, ev.reason)}</li>
                )}
              </ul>
            </li>
          );
        })}
      </ol>
      {progress?.ended && (
        <p className="notice" role="status">
          {t("guide.over", {
            done: [...states.values()].filter((e) => e.state === "done").length,
            count: plan.steps.length,
          })}
          {progress.why && <span className="muted small"> {progress.why}</span>}
        </p>
      )}
    </div>
  );
}
