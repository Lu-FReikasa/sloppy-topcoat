import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { AppTag } from "../inbox/AppTag";
import { requestOpen } from "../layout/intent";
import { age } from "./age";
import { Entry } from "./Entry";
import type { Target, WaitingItem } from "./types";
import { announceOverviewChange } from "./useOverview";
import { WaitingCard } from "./WaitingCard";

const keyOf = (i: WaitingItem) => `${i.kind}:${i.ref_id}`;

interface Props {
  api: ApiClient;
  items: readonly WaitingItem[];
  /** Shows the page that owns a thing; the workspace opens it when the caller has no way of its own. */
  onOpen?: (target: Target) => void;
}

/** One group of open things, one line each; a click opens the thing's card under its
 *  line, where it is decided. The Overview and the Akten page both show this list. The open entry
 *  stays until it is closed, also once it is decided: the outcome is said where the click was, and
 *  the lines do not move under the pointer. */
export function WaitingList({ api, items, onOpen = requestOpen }: Props) {
  const { t, i18n } = useTranslation();
  const base = useId();
  const [opened, setOpened] = useState<{ item: WaitingItem; at: number } | null>(null);
  // the outcome belongs to the entry that was decided: a slow answer may arrive when the person has
  // opened another one
  const [said, setSaid] = useState<{ key: string; text: string; bad: boolean } | null>(null);

  const openKey = opened && keyOf(opened.item);
  const shown = [...items];
  if (opened && !items.some((i) => keyOf(i) === openKey))
    shown.splice(Math.min(opened.at, shown.length), 0, opened.item);

  const toggle = (item: WaitingItem, at: number) => {
    const key = keyOf(item);
    const opening = key !== openKey;
    // an outcome that arrived while its entry was closed is read when it is opened again
    setSaid((now) => (opening && now?.key === key ? now : null));
    setOpened(opening ? { item, at } : null);
  };
  const say = (key: string, text: string | undefined, bad: boolean) => {
    setSaid((now) => (text ? { key, text, bad } : now?.key === key ? null : now));
    announceOverviewChange();
  };

  return (
    <ul className="home-list">
      {shown.map((item, at) => {
        const key = keyOf(item);
        const open = key === openKey;
        const { module, props = {} } = item.open;
        const outcome = said?.key === key ? said : null;
        return (
          <Entry
            key={key}
            kind={item.kind}
            title={item.title}
            open={open}
            panel={`${base}-${key}`}
            onClick={() => toggle(item, at)}
            meta={
              <>
                {item.akte && !item.title.startsWith(item.akte.title) && (
                  <span className="home-akte">{item.akte.title}</span>
                )}
                <AppTag application={item.application} />
                <span className="home-age">{age(item.created_at, t, i18n.language)}</span>
              </>
            }
          >
            {outcome && (
              <p role={outcome.bad ? "alert" : "status"} className={outcome.bad ? "bad" : "home-said"}>
                {outcome.text}
              </p>
            )}
            {opened && (!outcome || outcome.bad) && (
              <WaitingCard
                api={api}
                // as it was opened: a look in the background does not swap what the person reads
                item={opened.item}
                onOpen={onOpen}
                onDecided={(message) => say(key, message, false)}
                onError={(err) => say(key, describeError(toActionError(err), t, i18n), true)}
              />
            )}
            {module && item.kind !== "notice" && (
              <button type="button" className="linklike" onClick={() => onOpen({ module, props })}>
                {t(item.akte && module === "page.project" ? "home.showAkte" : "home.show")}
              </button>
            )}
          </Entry>
        );
      })}
    </ul>
  );
}
