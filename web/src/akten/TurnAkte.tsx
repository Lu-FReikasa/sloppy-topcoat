// D138 step 5: under each answer of the conversation with Clipper, which Akte the turn is filed in
// (a chip), and the create card of a new Akte inline in the answer. Layout as in the step 4 mock
// Lu approved (note 2026-12-09): solid chip = filed, dashed = only suggested, grey = none.
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { hubEvents, type HubEvents } from "../data/hubEvents";
import { requestOpen } from "../layout/intent";
import { showDirections } from "../shell/directionMarks";
import { aktenChanged, turnFiledIn, type BoardCard, type NotedIn, type TurnFiling } from "./types";

/** The filings of one conversation by message id; reads again when ``version`` changes (a new
 *  answer finished) and when the hub filed a turn of it on its own. */
export function useTurnFilings(
  api: ApiClient | undefined,
  conversationId: string | undefined,
  version: string,
  events: HubEvents = hubEvents,
): {
  filings: Map<number, TurnFiling>;
  /** the Akten that refer to a message of this conversation */
  noted: readonly NotedIn[];
  changed: (filing: TurnFiling) => void;
  reload: () => void;
} {
  // kept with the conversation they belong to, so another conversation never shows them
  const [read, setRead] = useState<{
    of: string;
    filings: Map<number, TurnFiling>;
    noted: readonly NotedIn[];
  } | null>(null);
  const [kick, setKick] = useState(0);
  useEffect(() => {
    if (!api || !conversationId) return;
    let alive = true;
    const load = async (): Promise<void> => {
      try {
        const r = await api.conversationAkten(conversationId);
        if (alive)
          setRead({
            of: conversationId,
            filings: new Map(r.filings.map((f) => [f.message_id, f])),
            noted: r.noted ?? [],
          });
      } catch {
        // no chips is the old chat, not an error the person must read
      }
    };
    void load();
    return () => {
      alive = false;
    };
  }, [api, conversationId, version, kick]);
  useEffect(() => {
    if (!conversationId) return;
    return events.subscribe((ev) => {
      if (turnFiledIn(ev) !== conversationId) return;
      setKick((k) => k + 1);
      aktenChanged();
    });
  }, [events, conversationId]);
  const changed = useCallback((filing: TurnFiling) => {
    setRead((now) =>
      now
        ? {
            ...now,
            filings: new Map(now.filings).set(filing.message_id, filing),
          }
        : now,
    );
    aktenChanged();
  }, []);
  const reload = useCallback(() => {
    setKick((k) => k + 1);
    aktenChanged();
  }, []);
  const own = api && conversationId && read?.of === conversationId ? read : NONE;
  return { filings: own.filings, noted: own.noted, changed, reload };
}

const NONE: { filings: Map<number, TurnFiling>; noted: readonly NotedIn[] } = {
  filings: new Map(),
  noted: [],
};

/** The answers that show where they are filed: the newest one, and each one where the
 *  conversation moved to another place. The same line under every answer said nothing new.
 *  ``ids``: the messages of the conversation, oldest first. */
export function chipsToShow(
  ids: readonly number[],
  filings: Map<number, TurnFiling>,
): Set<number> {
  const show = new Set<number>();
  let before: string | null = null;
  let newest: number | null = null;
  for (const id of ids) {
    const f = filings.get(id);
    if (!f || f.state === "proposed") continue;
    newest = id;
    const at = f.state === "filed" ? f.project_id : null;
    if (at !== null && at !== before) show.add(id);
    // a turn in no place ("thanks") does not end the stay in one
    if (at !== null) before = at;
  }
  if (newest !== null) show.add(newest);
  return show;
}

function place(filing: TurnFiling): string {
  return filing.ablage ? `${filing.ablage} › ${filing.title}` : filing.title;
}

/** The Ablagen and open Akten to choose from, read when the picker opens; the turn can also go
 *  into none. */
function Picker({
  api,
  current,
  onPick,
  onCancel,
}: {
  api: ApiClient;
  current: string | null;
  onPick: (projectId: string | null) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<{
    areas: BoardCard[];
    akten: BoardCard[];
  } | null>(null);
  useEffect(() => {
    let alive = true;
    const load = async (): Promise<void> => {
      try {
        const b = await api.aktenBoard();
        if (alive)
          setOpen({
            areas: b.areas,
            akten: [...b.working, ...b.waiting].filter((c) => c.id !== null),
          });
      } catch {
        if (alive) setOpen({ areas: [], akten: [] });
      }
    };
    void load();
    return () => {
      alive = false;
    };
  }, [api]);
  const group = (label: string, cards: BoardCard[]) => {
    const others = cards.filter((c) => c.id !== current);
    if (others.length === 0) return null;
    return (
      <optgroup label={label}>
        {others.map((c) => (
          <option key={c.id} value={c.id ?? ""}>
            {c.ablage ? `${c.ablage} › ${c.title}` : c.title}
          </option>
        ))}
      </optgroup>
    );
  };
  return (
    <span className="akten-picker">
      <select
        aria-label={t("akten.choose")}
        value=""
        disabled={open === null}
        onChange={(e) => {
          const v = e.target.value;
          if (v) onPick(v === "-" ? null : v);
        }}
      >
        <option value="">{t("akten.choose")}</option>
        {group(t("akten.areas"), open?.areas ?? [])}
        {group(t("akten.cases"), open?.akten ?? [])}
        {current !== null && <option value="-">{t("akten.noAkte")}</option>}
      </select>
      <button type="button" className="akten-link" onClick={onCancel}>
        {t("akten.cancel")}
      </button>
    </span>
  );
}

/** The chip under one answer: where the turn is filed, with the person's way to change it. */
export function TurnChip({
  api,
  conversationId,
  filing,
  onChanged,
}: {
  api: ApiClient;
  conversationId: string;
  filing: TurnFiling;
  onChanged: (filing: TurnFiling) => void;
}) {
  const { t } = useTranslation();
  const [picking, setPicking] = useState(false);
  const [failed, setFailed] = useState(false);
  if (filing.state === "proposed") return null; // the card in the answer says it
  const file = async (projectId: string | null): Promise<void> => {
    setFailed(false);
    try {
      const next = await api.fileTurn(
        conversationId,
        filing.message_id,
        projectId,
      );
      setPicking(false);
      onChanged(next);
    } catch {
      setFailed(true);
    }
  };
  const picker = picking && (
    <Picker
      api={api}
      current={filing.state === "filed" ? filing.project_id : null}
      onPick={(v) => void file(v)}
      onCancel={() => setPicking(false)}
    />
  );
  const error = failed && (
    <span className="akten-failed" role="alert">
      {t("akten.failed")}
    </span>
  );
  if (filing.state === "none")
    return (
      <div className="akten-chip akten-chip-none" data-testid="akten-chip">
        <span>{t("akten.notFiled")}</span>
        {picker || (
          <button
            type="button"
            className="akten-link"
            onClick={() => setPicking(true)}
          >
            {t("akten.file")}
          </button>
        )}
        {error}
      </div>
    );
  if (filing.state === "filed")
    return (
      <div className="akten-chip akten-chip-filed" data-testid="akten-chip">
        <span>{t("akten.filedIn", { place: place(filing) })}</span>
        {picker || (
          <>
            {filing.by === "routing" && (
              // filed by itself: one click takes it back, with the order it handed on
              <button
                type="button"
                className="akten-link"
                onClick={() => void file(null)}
              >
                {t("akten.undo")}
              </button>
            )}
            <button
              type="button"
              className="akten-link"
              onClick={() => setPicking(true)}
            >
              {t("akten.refile")}
            </button>
          </>
        )}
        {error}
      </div>
    );
  return (
    <div ref={showDirections} className="akten-chip akten-chip-suggested" data-testid="akten-chip">
      <span>{t("akten.suggested", { place: place(filing) })}</span>
      {picker || (
        <>
          <button
            type="button"
            className="akten-link"
            onClick={() => void file(filing.project_id)}
          >
            {t("akten.fileHere")}
          </button>
          <button
            type="button"
            className="akten-link"
            onClick={() => setPicking(true)}
          >
            {t("akten.otherAkte")}
          </button>
        </>
      )}
      {error}
    </div>
  );
}

/** Which Akten refer to a message, and the way to have one more do so. The message belongs to none
 *  of them: it is evidence that several can point at. */
export function MessageNoted({
  api,
  conversationId,
  messageId,
  noted,
  onChanged,
}: {
  api: ApiClient;
  conversationId: string;
  messageId: number;
  noted: readonly NotedIn[];
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [picking, setPicking] = useState(false);
  const [failed, setFailed] = useState(false);
  const note = async (projectId: string, on: boolean): Promise<void> => {
    setFailed(false);
    try {
      await api.noteMessage(conversationId, messageId, projectId, on);
      setPicking(false);
      onChanged();
    } catch {
      setFailed(true);
    }
  };
  return (
    <span className="message-noted">
      {noted.map((n) => (
        <span key={n.project_id} className="message-noted-in">
          <button
            type="button"
            onClick={() => requestOpen({ module: "page.project", props: { project: n.project_id } })}
          >
            {n.title}
          </button>
          <button
            type="button"
            aria-label={t("akten.unnote", { title: n.title })}
            title={t("akten.unnote", { title: n.title })}
            onClick={() => void note(n.project_id, false)}
          >
            ×
          </button>
        </span>
      ))}
      {picking ? (
        <Picker
          api={api}
          current={null}
          onPick={(id) => id && void note(id, true)}
          onCancel={() => setPicking(false)}
        />
      ) : (
        <button type="button" onClick={() => setPicking(true)}>
          {t("akten.note")}
        </button>
      )}
      {failed && (
        <span className="akten-failed" role="alert">
          {t("akten.failed")}
        </span>
      )}
    </span>
  );
}

/** The create card of a new Akte the routing proposed (D83: nothing is created without this
 *  click). Creating files the turn into the new Akte; "Not now" files it into none. */
export function AkteProposal({
  api,
  filing,
  onDecided,
}: {
  api: ApiClient;
  filing: TurnFiling;
  onDecided: () => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const id = filing.change_set_id;
  if (filing.state !== "proposed" || !id) return null;
  const decide = async (create: boolean): Promise<void> => {
    setBusy(true);
    setFailed(false);
    try {
      await (create
        ? api.applyProjectChangeSet(id)
        : api.refuseProjectChangeSet(id));
      setBusy(false);
      onDecided();
    } catch {
      setBusy(false);
      setFailed(true);
    }
  };
  return (
    <div
      ref={showDirections}
      className="akten-card"
      role="group"
      aria-label={t("akten.newAkte")}
      data-testid="akten-proposal"
    >
      <strong>{t("akten.newAkte")}</strong>
      <dl>
        <dt>{t("akten.title")}</dt>
        <dd>{filing.title}</dd>
        {filing.ablage && (
          <>
            <dt>{t("akten.ablage")}</dt>
            <dd>{filing.ablage}</dd>
          </>
        )}
      </dl>
      <div className="akten-actions">
        <button type="button" disabled={busy} onClick={() => void decide(true)}>
          {t("akten.create")}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => void decide(false)}
        >
          {t("akten.notNow")}
        </button>
      </div>
      {failed && (
        <p className="akten-failed" role="alert">
          {t("akten.failed")}
        </p>
      )}
    </div>
  );
}
