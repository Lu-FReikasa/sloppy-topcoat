import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, type ApiClient } from "../api/client";
import { ProposalQueue } from "../instructions/ProposalQueue";
import { QuestionCards } from "../memory/QuestionCard";
import { ChangeSetCard } from "../project/ChangeSetCard";
import { MessageBlock } from "../project/MessageBlock";
import { SingleChanges } from "../project/SingleChanges";
import { changeOfSet, isCallSet } from "../project/singleChange";
import type { ProjectChangeSet, ProjectNode } from "../project/types";
import { showDirections } from "../shell/directionMarks";
import { ProposalCard } from "../shell/ProposalCard";
import type { AgentProposal } from "../types";
import { diffFiles, testSummary } from "./fixDiff";
import type { Target, WaitingFix, WaitingItem } from "./types";

interface CardProps {
  api: ApiClient;
  /** It was decided: the list looks again. `message` says what happened, for a card that does not
   *  say it itself. */
  onDecided: (message?: string) => void;
  onError: (err: unknown) => void;
}

/** The thing that waits, drawn by the card that always drew it, with that card's click and checks
 *  (D15, D83). Nothing here decides anything. */
export function WaitingCard({ item, onOpen, ...on }: CardProps & { item: WaitingItem; onOpen: (target: Target) => void }) {
  const { t } = useTranslation();
  const { api, onError } = on;
  const decided = () => on.onDecided(t("home.decided"));
  if (item.proposal) return <Proposal first={item.proposal} {...on} />;
  if (item.change_set) return <Changes set={item.change_set} {...on} />;
  if (item.fix) return <FixCard fix={item.fix} {...on} />;
  if (item.question) return <QuestionCards api={api} questions={[item.question]} onDone={decided} />;
  if (item.memory_proposal)
    return <ProposalQueue api={api} proposals={[item.memory_proposal]} onChanged={decided} onError={onError} />;
  if (item.node)
    return item.kind === "question" ? (
      <Answer node={item.node} {...on} />
    ) : (
      <MessageBlock api={api} node={item.node} onChanged={decided} onError={onError} />
    );
  return <Notice item={item} onOpen={onOpen} {...on} />;
}

/** An action's card stays after the click and shows its result (the output, or why it failed). */
function Proposal({ api, first, onDecided, onError }: CardProps & { first: AgentProposal }) {
  const [now, setNow] = useState(first);
  return (
    <ProposalCard
      api={api}
      proposal={now}
      onChanged={() => {
        onDecided();
        api.proposal(first.id).then(setNow, onError);
      }}
    />
  );
}

/** Prepared changes in the Akten: one call as its compact card, a set with a box per change. One
 *  the hub could not apply is used up: its card says so and offers no second click. */
function Changes({ api, set: first, onDecided, onError }: CardProps & { set: ProjectChangeSet }) {
  const { t } = useTranslation();
  const [set, setNow] = useState(first);
  if (!isCallSet(set))
    return (
      <ChangeSetCard
        key={set.status}
        api={api}
        set={set}
        onDecided={(_set, said) => onDecided(said)}
        onError={(err) => {
          if (err instanceof ApiError && err.detail?.error === "not_applied") setNow({ ...set, status: "failed" });
          onError(err);
        }}
      />
    );
  return (
    <SingleChanges
      api={api}
      changes={[changeOfSet(set)]}
      onDecided={(done) => {
        if (done.status !== "failed") return onDecided(t(`changes.status.${done.status}`));
        setNow({ ...set, status: done.status, result: done.result });
        onDecided();
      }}
      onError={() => onError(new Error(t("changes.decideFailed")))}
    />
  );
}

/** A fix that passed the workshop: what it does, the files it touches, the test run, the diff on
 *  demand, and the roll-out with the print of the diff that was shown. */
function FixCard({ api, fix, onDecided, onError }: CardProps & { fix: WaitingFix }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const roll = async (print: string) => {
    setBusy(true);
    try {
      await api.rolloutFix(fix.id, print);
      onDecided(t("home.fix.queued", { number: fix.issue?.number ?? "" }));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  };
  const print = fix.diff_sha256;
  // the click has to know: the run was red, and why that did not fail the fix
  const knownRed = fix.tests?.known_red ?? [];
  return (
    <div ref={showDirections} className="home-fix">
      <p>{fix.summary}</p>
      <ul className="home-fix-files" aria-label={t("home.fix.files")}>
        {diffFiles(fix.diff).map((x) => (
          <li key={x.path}>
            <code>{x.path}</code> <span className="home-plus">+{x.added}</span>{" "}
            <span className="home-minus">−{x.removed}</span>
          </li>
        ))}
      </ul>
      <p className="muted">
        {t("home.fix.tests")}: {testSummary(fix.tests?.output) ?? t("home.fix.testsPassed")}
      </p>
      {knownRed.length > 0 && (
        <p className="small test-first-failure" data-testid="known-red">
          {t("issues.knownRed", { count: knownRed.length })} <code>{knownRed.join(", ")}</code>
        </p>
      )}
      <details>
        <summary>{t("home.fix.diff")}</summary>
        <pre className="home-fix-diff">{fix.diff}</pre>
      </details>
      <div className="home-actions">
        <button type="button" className="primary" disabled={busy || !print} onClick={() => print && void roll(print)}>
          {t("home.fix.rollout")}
        </button>
      </div>
    </div>
  );
}

/** A question an employee left in an Akte. */
function Answer({ api, node, onDecided, onError }: CardProps & { node: ProjectNode }) {
  const { t } = useTranslation();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const answer = text.trim();
  const send = async () => {
    setBusy(true);
    try {
      await api.answerProjectQuestion(node.id, answer);
      onDecided(t("home.answered"));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="home-answer"
      onSubmit={(e) => {
        e.preventDefault();
        if (answer) void send();
      }}
    >
      <p className="home-text">{node.body || node.title}</p>
      <textarea
        rows={3}
        maxLength={4000}
        value={text}
        aria-label={t("home.answer")}
        placeholder={t("home.answer")}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="home-actions">
        <button type="submit" className="primary" disabled={busy || !answer}>
          {t("home.send")}
        </button>
      </div>
    </form>
  );
}

/** A failure or a reminder: read it, look at the thing, say "seen". */
function Notice({
  api,
  item,
  onOpen,
  onDecided,
  onError,
}: CardProps & { item: WaitingItem; onOpen: (target: Target) => void }) {
  const { t } = useTranslation();
  const { module, props = {} } = item.open;
  // the line of a confidential Akte names only the Akte; what it is about is read on this click
  const told = [item.item?.title, item.item?.summary].filter(Boolean).join("\n");
  const seen = () => api.resolveInboxItem(item.ref_id).then(() => onDecided(t("home.wasSeen")), onError);
  return (
    <>
      <p className="home-text">{item.summary || told || item.title}</p>
      <div className="home-actions">
        {module && (
          <button type="button" className="primary" onClick={() => onOpen({ module, props })}>
            {t("home.show")}
          </button>
        )}
        <button type="button" onClick={() => void seen()}>
          {t("home.seen")}
        </button>
      </div>
    </>
  );
}
