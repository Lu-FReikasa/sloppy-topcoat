import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { hubEvents, type HubEvents } from "../data/hubEvents";
import { describeError, toActionError } from "../errors";
import { sheetsHref } from "../route";
import { showDirections } from "../shell/directionMarks";
import { ProposalCard } from "../shell/ProposalCard";
import { ChangeView } from "./ChangeView";
import type { ProposedSheet as Proposed } from "./types";

const MARK = { open: "proposed", changed: "moot", gone: "moot", saved: "saved", closed: "closed" } as const;

function proposalOf(data: string): unknown {
  try {
    return (JSON.parse(data) as { id?: unknown } | null)?.id;
  } catch {
    return undefined;
  }
}

/** A proposed change shown in the sheet it is for, with the same card (and the same checks at the
 *  click) as in the chat below it. Nothing of it is saved before that click. */
export function ProposedSheet({
  api,
  proposal,
  events = hubEvents,
  onChanged,
}: {
  api: ApiClient;
  proposal: string;
  events?: HubEvents;
  onChanged: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [seen, setSeen] = useState<Proposed | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api.proposedSheet(proposal).then(
      (s) => {
        setSeen(s);
        setError("");
      },
      (e) => setError(describeError(toActionError(e), t, i18n)),
    );
  }, [api, proposal, t, i18n]);
  useEffect(load, [load]);
  // decided on its card in the chat while it stands here
  useEffect(
    () =>
      events.subscribe((ev) => {
        if (ev.event === "agent_proposal" && proposalOf(ev.data) === proposal) load();
      }),
    [events, proposal, load],
  );

  if (error && !seen)
    return (
      <p className="error" role="alert">
        {error}
      </p>
    );
  if (!seen) return <p className="muted">{t("sheets.loading")}</p>;
  return (
    <article ref={showDirections} className="sheet sheet-proposed" data-testid="sheet-proposed">
      <header className="sheet-head">
        <h2 className="sheet-name">{seen.title}</h2>
        <p className="sheet-proposed-mark" role="status">
          {t(`sheetChange.view.${MARK[seen.state]}`, { n: seen.version ?? "?" })}
        </p>
        {seen.state !== "gone" && <a href={sheetsHref(seen.sheet_id)}>{t("sheetChange.view.openSheet")}</a>}
      </header>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {seen.change ? <ChangeView change={seen.change} /> : <p className="muted">{t("sheetChange.view.lost")}</p>}
      <ProposalCard
        api={api}
        proposal={seen.proposal}
        inSheet
        onChanged={() => {
          load();
          onChanged();
        }}
      />
    </article>
  );
}
