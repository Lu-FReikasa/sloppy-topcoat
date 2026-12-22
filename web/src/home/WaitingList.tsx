import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { AppTag } from "../inbox/AppTag";
import { requestOpen } from "../layout/intent";
import { age } from "./age";
import { Entry } from "./Entry";
import type { WaitingItem } from "./types";
import { announceOverviewChange } from "./useOverview";
import { WaitingCard } from "./WaitingCard";

const keyOf = (i: WaitingItem) => `${i.kind}:${i.ref_id}`;

/** Everything that waits for the person, one line each; a click opens the thing's card under its
 *  line, where it is decided. The Overview and the Akten page both show this list. The open entry
 *  stays until it is closed, also once it is decided: the outcome is said where the click was, and
 *  the lines do not move under the pointer. */
export function WaitingList({ api, items }: { api: ApiClient; items: readonly WaitingItem[] }) {
  const { t, i18n } = useTranslation();
  const base = useId();
  const [opened, setOpened] = useState<{ item: WaitingItem; at: number } | null>(null);
  const [said, setSaid] = useState<{ text: string; bad: boolean } | null>(null);

  const openKey = opened && keyOf(opened.item);
  const shown = [...items];
  if (opened && !items.some((i) => keyOf(i) === openKey))
    shown.splice(Math.min(opened.at, shown.length), 0, opened.item);

  const toggle = (item: WaitingItem, at: number) => {
    setSaid(null);
    setOpened(keyOf(item) === openKey ? null : { item, at });
  };
  const say = (text: string | undefined, bad: boolean) => {
    setSaid(text ? { text, bad } : null);
    announceOverviewChange();
  };

  return (
    <ul className="home-list">
      {shown.map((item, at) => {
        const key = keyOf(item);
        const open = key === openKey;
        const { module, props = {} } = item.open;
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
            {said && (
              <p role={said.bad ? "alert" : "status"} className={said.bad ? "bad" : "home-said"}>
                {said.text}
              </p>
            )}
            {opened && (!said || said.bad) && (
              <WaitingCard
                api={api}
                // as it was opened: a look in the background does not swap what the person reads
                item={opened.item}
                onDecided={(message) => say(message, false)}
                onError={(err) => say(describeError(toActionError(err), t, i18n), true)}
              />
            )}
            {module && item.kind !== "notice" && (
              <button type="button" className="linklike" onClick={() => requestOpen({ module, props })}>
                {t(item.akte ? "home.showAkte" : "home.show")}
              </button>
            )}
          </Entry>
        );
      })}
    </ul>
  );
}
