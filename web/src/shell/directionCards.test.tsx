import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import type { ApiClient } from "../api/client";
import { AkteProposal, TurnChip } from "../akten/TurnAkte";
import { IterateOffer } from "../chat/IterateOffer";
import { ThemeCard } from "../chat/ThemeCard";
import { WaitingCard } from "../home/WaitingCard";
import i18n from "../i18n";
import { ProposalQueue } from "../instructions/ProposalQueue";
import { MemoryPage } from "../memory/MemoryPage";
import { QuestionCards } from "../memory/QuestionCard";
import { SortBanner } from "../memory/SortBanner";
import { IssuePanel } from "../project/IssuePanel";
import { SubtaskView } from "../project/SubtaskView";
import { WikiTakeOver } from "../project/WikiTakeOver";
import { ProposedSheet } from "../sheets/ProposedSheet";

const RAW = "one\u202etwo";
const SHOWN = "one[U+202E]two";
const noop = () => undefined;
const never = () => new Promise<never>(() => undefined);

/** An api that answers the calls named here; every other call stays open. */
const answers = (calls: Record<string, unknown>) =>
  new Proxy(calls, {
    get: (all, name: string) => async () => (name in all ? all[name] : never()),
  }) as unknown as ApiClient;

const fix = {
  id: "f1", issue_id: "t1", summary: RAW, state: "passed", edits: [], files: [], branch: null, base_commit: null, commit: null,
  diff: `+${RAW}`, diff_sha256: "d", tests: null, rollout: null, error: null, created_at: null,
};
const note = {
  id: "a", text: RAW, status: "disputed", evidence: "doc", confidence: 1, source_type: "chat", source_ref: {}, version: 1,
  confirmed_count: 0, last_confirmed_at: null, disputed_with: "b", superseded_by: null, created_at: null, updated_at: null,
};
const turn = { message_id: 5, project_id: "p1", title: RAW, ablage: RAW, change_set_id: "cs1" };
const task = { id: "t1", kind: "task", status: "todo", revision: 1 };
const issue = (over: object) => (
  <IssuePanel api={answers({ issueFixes: { fixes: [], ...over } })} task={task as never} isAdmin onChanged={noop} onError={noop} />
);

/** Every card outside the trusted surface whose click approves its text (the dossier of a hand-over
 *  is in HandoversPage.test.tsx): what is drawn, how often the text stands on it, and the click that
 *  opens it when it needs one. */
const CARDS: [string, () => ReactElement, number, string?][] = [
  ["an instruction proposal", () => (
    <ProposalQueue
      api={answers({})}
      proposals={[{
        id: "p", action: "add", kind: "style", text: RAW, example: RAW, reason: RAW, evidence: { quote: RAW }, diff: { before: {}, after: {} }, origin: "chat",
      } as never]}
      onChanged={noop}
      onError={noop}
    />
  ), 4],
  ["a waiting fix on Home", () => (
    <WaitingCard api={answers({})} item={{ kind: "fix", fix } as never} onOpen={noop} onDecided={noop} onError={noop} />
  ), 2],
  ["a waiting fix in the issue panel", () => issue({ fixes: [fix] }), 2],
  ["the plan of an issue", () => issue({
    plan: { summary: RAW, steps: [{ path: RAW, symbol: RAW, do: RAW }], test: { path: RAW, do: RAW } },
  }), 6],
  ["the sub-tasks of a large task", () => (
    <SubtaskView
      api={answers({
        largeTask: {
          large_task: { id: "lt", number: "3", title: "T", branch: "b", state: "blocked", scope: null, scope_text: { en: "S" } },
          subtasks: [{
            id: "s1", number: "3.1", title: RAW, layer: "web", state: "waiting", next: "", goal: RAW, files: [RAW], new_files: [], accept: [RAW],
            result: null, depends_on: [],
          }],
          rollout: { ready: false },
        },
      })}
      nodeId="lt"
      isAdmin
    />
  ), 4],
  ["a suggested case", () => (
    <AkteProposal api={answers({})} filing={{ ...turn, state: "proposed" } as never} onDecided={noop} />
  ), 2],
  ["a suggested place for a turn", () => (
    <TurnChip api={answers({})} conversationId="c" filing={{ ...turn, state: "suggested" } as never} onChanged={noop} />
  ), 2],
  ["a memory question", () => (
    <QuestionCards
      api={answers({})}
      questions={[{
        id: "q", topic: "", origin: "chat", status: "open", candidates: [{ id: "a", text: RAW }, { id: "b", text: RAW }], resolution: null,
      } as never]}
      onDone={noop}
    />
  ), 2],
  ["two notes that contradict", () => (
    <MemoryPage
      api={answers({
        memory: {
          items: [note, { ...note, id: "b", disputed_with: "a" }], counts: { disputed: 2 }, blocked: 0, enabled: true,
          embedder: { id: "e", transitional: false }, running: false, runs: [], questions: [],
        },
        memoryTags: { tags: [] },
      })}
    />
  ), 4],
  ["notes to sort into applications", () => (
    <SortBanner api={answers({ memorySort: { suggestions: [{ id: "a", text: RAW, kind: "fact", current: null, suggested: "dev" }] } })} tick={0} onDone={noop} />
  ), 1, i18n.t("memory.sort.show", { lng: "en" })],
  ["a document for the handbook", () => (
    <WikiTakeOver api={answers({ wikiTakeOverPreview: { path: RAW, new_page: true, unchanged: false, version: 1, chars: 3 } })} nodeId="n" onError={noop} />
  ), 1, i18n.t("wiki.takeOver", { lng: "en" })],
  ["the next iteration", () => (
    <IterateOffer
      api={answers({})}
      offer={{ task_id: "t", task_number: "1", task_title: RAW, iteration: 2, based_on: "r", based_on_number: null, feedback: "", requirements: [RAW] } as never}
    />
  ), 2],
  ["a theme in an answer", () => (
    <ThemeCard theme={{ key: "k", name: RAW, layout: { kind: "columns" }, bar: { position: "left", items: [] }, chrome: {}, motion: {} } as never} />
  ), 1],
  ["a proposed sheet", () => (
    <ProposedSheet
      api={answers({
        proposedSheet: {
          sheet_id: "s", title: RAW, state: "closed", version: null, change: null,
          proposal: { id: "p", kind: "sheet_edit", status: "refused", capability: "c", input: {}, reason: "", preview: "" },
        },
      })}
      proposal="p"
      onChanged={noop}
    />
  ), 2],
];

describe("a card outside the trusted surface", () => {
  beforeEach(() => void i18n.changeLanguage("en"));

  it.each(CARDS)("writes direction characters as their numbers: %s", async (_name, card, times, open) => {
    const { container } = render(card());
    if (open) fireEvent.click(await screen.findByRole("button", { name: open }));
    await waitFor(() => expect(container.textContent!.split(SHOWN).length - 1).toBeGreaterThanOrEqual(times));
    expect(container.textContent).not.toContain("\u202e");
  });
});
