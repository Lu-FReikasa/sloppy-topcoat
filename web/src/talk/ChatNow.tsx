import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { age } from "../home/age";
import { RunningList, useStop } from "../home/RunningList";
import type { MachineLine, RunningItem } from "../home/types";
import { useRunning } from "../home/useOverview";
import { requestOpen } from "../layout/intent";
import { isNarrow } from "../layout/useNarrow";

/** How many pieces of work have a line of their own before "more" is asked for. */
export const LINES = 2;
const FOLDED_KEY = "topcoat.chatNow.folded";

/** As the person left it; until they chose, open beside a desk and one line on a phone, where the
 *  messages need the room. */
function wasFolded(): boolean {
  let kept: string | null = null;
  try {
    kept = window.localStorage.getItem(FOLDED_KEY);
  } catch {
    // a browser without storage
  }
  return kept === null ? isNarrow() : kept === "1";
}

/** What is worth a line beside this chat: not its own answer (the chat shows that), and not the
 *  hub's housekeeping, which nobody waits for. */
export function besideChat(items: readonly RunningItem[], conversationId: string | undefined): RunningItem[] {
  return items.filter(
    (i) => i.origin !== "hub" && !(i.kind === "answer" && conversationId !== undefined && i.open.props?.id === conversationId),
  );
}

/** What runs now, small, between the chat and its message box: a dot per machine and one line per
 *  piece of work with how far it is. The page "Running now" stays the place for all of it. */
export function ChatNow({ api, conversationId }: { api: ApiClient; conversationId?: string }) {
  const { t } = useTranslation();
  const { data, load } = useRunning(api, 0);
  const { stopping, stop, problem } = useStop(api, load);
  const [folded, setFolded] = useState(wasFolded);
  const [all, setAll] = useState(false);
  if (!data) return null; // not known (yet): the chat is not held up by it
  const items = besideChat(data.running, conversationId);
  if (items.length === 0 && data.machines.length === 0) return null;
  const more = items.length > LINES;
  const fold = () => {
    const next = !folded;
    setFolded(next);
    try {
      window.localStorage.setItem(FOLDED_KEY, next ? "1" : "0");
    } catch {
      // a browser without storage forgets it
    }
  };
  return (
    <section className="chat-now" aria-label={t("running.title")}>
      <div className="chat-now-head">
        <button type="button" className="chat-now-fold" aria-expanded={!folded} onClick={fold}>
          {items.length > 0 ? t("chatNow.count", { count: items.length }) : t("running.nothing")}
        </button>
        <Machines machines={data.machines} />
      </div>
      {!folded && problem}
      {!folded &&
        (all && more ? (
          <RunningList items={items} stopping={stopping} onStop={stop} />
        ) : (
          items.length > 0 && (
            <ul className="chat-now-list">
              {items.slice(0, LINES).map((i) => (
                <WorkLine key={`${i.kind}:${i.ref_id}`} item={i} />
              ))}
            </ul>
          )
        ))}
      {!folded && more && (
        <button type="button" className="chat-now-more" aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? t("chatNow.less") : t("chatNow.more", { count: items.length - LINES })}
        </button>
      )}
    </section>
  );
}

function Machines({ machines }: { machines: readonly MachineLine[] }) {
  const { t } = useTranslation();
  if (machines.length === 0) return null;
  return (
    <ul className="chat-now-machines" aria-label={t("home.machines")}>
      {machines.map((m) => {
        const state = m.busy ? t("home.machineBusy") : t(`state.${m.state}`);
        const models = m.state === "offline" ? "" : ` · ${m.models.join(", ") || t("home.noModel")}`;
        return (
          <li
            key={m.name}
            className={`chat-now-machine${m.busy ? " is-busy" : ""}${m.state === "offline" ? " is-off" : ""}`}
            title={`${state}${models}`}
          >
            <i aria-hidden="true" />
            {m.name}
            <span className="sr-only"> {state}</span>
          </li>
        );
      })}
    </ul>
  );
}

function WorkLine({ item }: { item: RunningItem }) {
  const { t, i18n } = useTranslation();
  const { module, props = {} } = item.open;
  const { percent, step, ended, reason } = item;
  const how = ended
    ? t(`running.end.${ended}`)
    : reason
      ? t("chatNow.waits")
      : step?.code === "loading" || step?.code === "waking"
        ? t(`home.step.${step.code}`)
        : percent !== null
          ? t("running.percent", { count: percent })
          : age(item.since, t, i18n.language);
  return (
    <li className={`chat-now-work${reason ? " is-waiting" : ""}${ended ? ` is-${ended}` : ""}`}>
      <button
        type="button"
        className="chat-now-title"
        title={item.title}
        disabled={!module}
        onClick={() => module && requestOpen({ module, props })}
      >
        {item.title}
      </button>
      {item.nodes.length > 0 && <span className="chat-now-node">{item.nodes.join(", ")}</span>}
      <span
        className={`chat-now-bar${percent === null ? " is-open" : ""}`}
        style={percent === null ? undefined : { ["--done" as string]: `${Math.min(100, Math.max(0, percent))}%` }}
        aria-hidden="true"
      />
      <span className="chat-now-how">{how}</span>
    </li>
  );
}
