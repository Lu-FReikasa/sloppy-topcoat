import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { AppTag } from "../inbox/AppTag";
import { requestOpen } from "../layout/intent";
import type { InboxItem } from "../types";
import { age } from "./age";
import { Block } from "./Block";
import { Entry } from "./Entry";
import { lineOf } from "./labFinding";
import { MachineLines, RunningBlock } from "./RunningBlock";
import type { OverviewData, ReportTopic, Target, WaitingItem } from "./types";
import { announceOverviewChange, useOverview, useRunning } from "./useOverview";
import { WaitingList } from "./WaitingList";

interface Props {
  api: ApiClient;
  /** Bumped when the hub says something changed. */
  tick: number;
}

/** Results listed before "show all". */
const DONE_SHOWN = 8;

/** Start › Overview (#946): what waits for the person, what runs now, what is done and was not looked
 *  at yet, what the machines reported. A block with nothing in it is not shown. */
export function OverviewPage(props: Props) {
  return <Look {...props}>{(data) => <Blocks {...props} data={data} />}</Look>;
}

/** Akten › Waiting for you: the same blocks with the same number. `onOpen`: the page is the one most
 *  things here belong to, so it shows them itself. */
export function WaitingPage({ onOpen, ...props }: Props & { onOpen: (target: Target) => void }) {
  const { t } = useTranslation();
  return (
    <Look {...props}>
      {(data) => (
        <>
          <Block title={t("home.waiting")} count={data.waiting.length}>
            {data.waiting.length === 0 && <p className="muted">{t("home.nothingWaits")}</p>}
            <WaitingList api={props.api} items={data.waiting} onOpen={onOpen} />
          </Block>
          <Uncounted api={props.api} data={data} onOpen={onOpen} />
        </>
      )}
    </Look>
  );
}

interface ListProps {
  api: ApiClient;
  onOpen?: (target: Target) => void;
}

/** A block of open things. Once it held something it stays: its last entry still says what the
 *  click did. */
function OpenBlock({ title, items, counted, ...on }: ListProps & { title: string; items: WaitingItem[]; counted?: boolean }) {
  const [held, setHeld] = useState(false);
  if (items.length > 0 && !held) setHeld(true);
  if (!held) return null;
  return (
    <Block title={items.length > 0 ? title : null} count={counted ? items.length : undefined}>
      <WaitingList items={items} {...on} />
    </Block>
  );
}

/** What is open and holds nothing up, below what waits and without a number. */
function Uncounted({ data, ...on }: ListProps & { data: OverviewData }) {
  const { t } = useTranslation();
  return (
    <>
      <OpenBlock title={t("home.notices")} items={data.notices} {...on} />
      <OpenBlock title={t("home.suggestions")} items={data.suggestions} {...on} />
    </>
  );
}

function Look({ api, tick, children }: Props & { children: (data: OverviewData) => ReactNode }) {
  const { t } = useTranslation();
  const { data, failed, load } = useOverview(api, tick);
  return (
    <section className="home" aria-label={t("home.title")}>
      {failed && (
        <p className="bad" role="alert">
          {t("home.loadFailed")}{" "}
          <button type="button" onClick={load}>
            {t("home.retry")}
          </button>
        </p>
      )}
      {data ? children(data) : !failed && <p className="muted">{t("home.loading")}</p>}
    </section>
  );
}

function Blocks({ api, tick, data }: Props & { data: OverviewData }) {
  const { t } = useTranslation();
  const { waiting, notices, suggestions, done, reports } = data;
  const now = useRunning(api, tick);
  // what just ended is listed below, as done
  const running = (now.data?.running ?? []).filter((r) => !r.ended);
  const empty = ![waiting, notices, suggestions, running, done, reports].some((x) => x.length > 0);
  return (
    <>
      {empty && !now.failed && <p className="muted">{t("home.nothingOpen")}</p>}
      <OpenBlock title={t("home.waiting")} items={waiting} counted api={api} />
      <Uncounted api={api} data={data} />
      {now.failed && (
        <p className="bad" role="alert">
          {t("home.runningFailed")}
        </p>
      )}
      {running.length > 0 && <RunningBlock api={api} items={running} onChanged={now.load} />}
      <MachineLines machines={now.data?.machines ?? []} />
      {done.length > 0 && <Done api={api} items={done} />}
      {reports.length > 0 && <Reports api={api} topics={reports} />}
    </>
  );
}

type Call = () => Promise<unknown>;

/** Several items marked by one click, one after the other; what fails stays listed. */
function useMark() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const run = async (calls: Call[]) => {
    setBusy(true);
    setFailed(false);
    try {
      for (const call of calls) await call();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
      announceOverviewChange();
    }
  };
  return {
    busy,
    run: (calls: Call[]) => void run(calls),
    problem: failed ? (
      <p className="bad" role="alert">
        {t("home.markFailed")}
      </p>
    ) : null,
  };
}

function Done({ api, items }: { api: ApiClient; items: InboxItem[] }) {
  const { t, i18n } = useTranslation();
  const [all, setAll] = useState(false);
  const mark = useMark();
  const read = (item: InboxItem) => () => api.openInboxItem(item.id);
  const open = (item: InboxItem) => {
    mark.run([read(item)]);
    if (item.ref.module) requestOpen({ module: item.ref.module, props: item.ref.props ?? {} });
  };
  return (
    <Block
      title={t("home.done")}
      count={items.length}
      action={
        <button type="button" disabled={mark.busy} onClick={() => mark.run(items.map(read))}>
          {t("home.allRead")}
        </button>
      }
    >
      {mark.problem}
      <ul className="home-list">
        {(all ? items : items.slice(0, DONE_SHOWN)).map((item) => (
          <Entry
            key={item.id}
            mark={<span className="home-ok">✓</span>}
            title={item.title}
            hint={item.summary || undefined}
            onClick={() => open(item)}
            meta={
              <>
                {item.ref.akte && item.ref.akte.title !== item.title && (
                  <span className="home-akte">{item.ref.akte.title}</span>
                )}
                <AppTag application={item.application} />
                <span className="home-age">{age(item.created_at, t, i18n.language)}</span>
              </>
            }
          />
        ))}
      </ul>
      {!all && items.length > DONE_SHOWN && (
        <button type="button" className="linklike" onClick={() => setAll(true)}>
          {t("home.showAll", { count: items.length })}
        </button>
      )}
    </Block>
  );
}

/** What the machines reported, one line per topic; its findings unfold below it. */
function Reports({ api, topics }: { api: ApiClient; topics: ReportTopic[] }) {
  const { t } = useTranslation();
  const base = useId();
  const [open, setOpen] = useState<string | null>(null);
  const mark = useMark();
  const digests = [...new Set(topics.flatMap((x) => x.items))];
  /** The person's click (D15): the hub starts one read-only task per digest. */
  const look = async (digest: string) => {
    const { task_id } = await api.lookIntoLabFinding(digest);
    requestOpen({ module: "page.tasks", props: { id: task_id } });
  };
  return (
    <Block
      title={t("home.reports")}
      count={topics.length}
      action={
        <button
          type="button"
          disabled={mark.busy}
          onClick={() => mark.run(digests.map((id) => () => api.resolveInboxItem(id)))}
        >
          {t("home.allRead")}
        </button>
      }
    >
      {mark.problem}
      <ul className="home-list">
        {topics.map((x) => (
          <Entry
            key={x.topic}
            title={t(`home.topic.${x.topic}`, { defaultValue: t("home.topic.other") })}
            open={open === x.topic}
            panel={`${base}-${x.topic}`}
            onClick={() => setOpen(open === x.topic ? null : x.topic)}
            meta={
              <>
                <span className="home-akte">{x.nodes.join(", ")}</span>
                <span className="home-age">{x.findings.length}</span>
              </>
            }
          >
            <ul className="home-findings">
              {x.findings.map((f) => (
                <li key={`${f.node} ${f.text} ${f.item}`}>
                  <span className="home-text">
                    {lineOf(x.topic, f, t)}
                    {f.times > 1 && ` (${t("home.times", { count: f.times })})`}
                  </span>
                  <button type="button" disabled={mark.busy} onClick={() => mark.run([() => look(f.item)])}>
                    {t("home.look")}
                  </button>
                </li>
              ))}
            </ul>
          </Entry>
        ))}
      </ul>
    </Block>
  );
}
