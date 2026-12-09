import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { ProposalCard } from "../shell/ProposalCard";
import type { AgentProposal } from "../types";

interface Props {
  api: ApiClient;
  /** The task's question, for the follow-up check. */
  question: string;
  proposals: AgentProposal[];
  onChanged: () => void;
}

/** What the agent proposes to change (E3-01b). Nothing runs until the person clicks "Run" on that
 *  one card: no "run all", no "remember my answer". */
export function Proposals({ api, question, proposals, onChanged }: Props) {
  const { t } = useTranslation();
  if (proposals.length === 0) return null;
  return (
    <section className="proposals" aria-label={t("proposal.heading")}>
      <h2>{t("proposal.heading")}</h2>
      <p className="muted small">{t("proposal.intro")}</p>
      {proposals.map((p) => (
        <ProposalCard
          key={p.id}
          api={api}
          question={question}
          proposal={p}
          onChanged={onChanged}
        />
      ))}
    </section>
  );
}
