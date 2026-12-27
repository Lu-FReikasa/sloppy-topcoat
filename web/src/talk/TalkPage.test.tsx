import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { requestCompose, takeCompose } from "../desktop/compose";
import { setPendingPrompt, takePendingPrompt } from "../chat/pending";
import { takeShow } from "../files/bus";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { inOverlay } from "../test/overlay";
import { controlledSse, sseResponse } from "../test/sse";
import { FakeMicrophone, FakePlayer, FakeVoiceLink } from "../voice/fake";
import { VoiceDepsContext } from "../voice/usePushToTalk";
import type {
  ActivityItem,
  ChatMessage,
  Conversation,
  ConversationDetail,
} from "../types";
import { NEW_CHAT_EVENT } from "../chat/startChat";
import { TalkPage, sectionBreaks, visibleMessages } from "./TalkPage";

const CONV: Conversation = {
  id: "c1",
  title: "x",
  model: null,
  node: null,
  created_at: "2026-01-01T10:00:00Z",
  updated_at: "2026-01-01T10:00:00Z",
};

function msg(
  id: number,
  role: "user" | "assistant",
  content: string,
  extra = {},
): ChatMessage {
  return {
    id,
    role,
    content,
    model: role === "assistant" ? "gemma-12b" : null,
    node: role === "assistant" ? "node-amd" : null,
    fallback_from: null,
    status: "complete",
    error: null,
    prompt_tokens: null,
    completion_tokens: 12,
    first_token_ms: 400,
    duration_ms: 3100,
    context_trimmed: 0,
    created_at: "2026-01-01T10:00:00Z",
    ...extra,
  };
}

function setup(
  detail: ConversationDetail,
  list: Conversation[] = [CONV],
  extra: Record<string, unknown> = {},
) {
  const mock = mockFetch({
    "GET /api/conversations": list,
    [`GET /api/conversations/${detail.id}`]: detail,
    [`GET /api/conversations/${detail.id}/memory`]: [],
    ...extra,
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  // the window opens a new chat by default (#814): these tests open the chat on purpose
  render(<TalkPage api={api} conversationId={detail.id} />);
  return mock;
}

beforeEach(() => {
  window.location.hash = "";
});

afterEach(() => {
  takeShow();
  takeCompose("chat");
});

const RUNNING_CHECK = {
  id: "k1",
  conversation_id: "c1",
  message_id: 2,
  status: "planning",
  planned: false,
  parts: [],
  verdict: null,
  verdict_state: null,
  created_at: null,
};
const DONE_CHECK = {
  ...RUNNING_CHECK,
  status: "done",
  planned: true,
  verdict: "Die Version ist nicht belegt; die Recherche fand 3.3.",
  verdict_state: "worded",
  parts: [
    {
      kind: "second_look",
      question: "Hält die Antwort den Werkzeugergebnissen stand?",
      state: "done",
      reason: null,
      summary: null,
      withheld: [],
      review: {
        verdict: "hint",
        findings: [{ claim: "3.2 ist aktuell", reason: "kein Beleg", evidence: null }],
      },
    },
    {
      kind: "research",
      question: "Ist 3.2 die aktuelle Version?",
      state: "done",
      reason: null,
      summary: "Version 3.3 ist aktuell.",
      withheld: [],
      review: null,
    },
  ],
};

describe("TalkPage", () => {
  it("offers the preview and the store click under a theme in an answer", async () => {
    const theme = {
      key: "dusk",
      name: "Dusk",
      layout: { kind: "tile" },
      bar: { position: "left", items: ["programs"] },
      chrome: { buttons: ["close"], titlebar: "top" },
      motion: { style: "none", ms: 0 },
    };
    const mock = setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Ein Theme bitte"),
          msg(2, "assistant", "```json\n" + JSON.stringify(theme) + "\n```"),
        ],
      },
      [CONV],
      { "PUT /api/ui/themes/dusk": theme },
    );
    fireEvent.click(await screen.findByRole("button", { name: "Theme anlegen" }));
    await waitFor(() =>
      expect(
        mock.calls.some((c) => c.method === "PUT" && c.url === "/api/ui/themes/dusk"),
      ).toBe(true),
    );
    expect(screen.getByRole("button", { name: "Vorschau" })).toBeTruthy();
  });

  it("shows the history without models, nodes or timings", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Hello?"),
        msg(2, "assistant", "Hello **there**"),
      ],
    });
    expect((await screen.findByText("there")).tagName).toBe("STRONG");
    expect(screen.getByText("Hello?")).toBeTruthy();
    expect(screen.queryByText(/gemma-12b/)).toBeNull();
    expect(screen.queryByText(/Tokens/)).toBeNull();
    expect(screen.queryByText(/3,1 s/)).toBeNull();
    expect(screen.getAllByTestId("day-separator")).toHaveLength(1);
    expect(screen.queryByTestId("evidence-mark")).toBeNull();
  });

  it("shows the secretary's work card under the message that handed the task on", async () => {
    setup(
      {
        ...CONV,
        application: "chat",
        messages: [
          msg(1, "user", "Lass Recherche zwei Backup-Werkzeuge vergleichen"),
          msg(2, "assistant", "Ich habe das an Recherche weitergegeben."),
          msg(3, "user", "Danke", { created_at: "2026-01-01T10:05:00Z" }),
        ],
      },
      [CONV],
      {
        "GET /api/conversations/c1/orders?language=de": [
          {
            id: "o1",
            employee: "research",
            employee_title: "Recherche",
            topic: "Zwei Backup-Werkzeuge vergleichen",
            status: "done",
            report_when_done: false,
            created_at: "2026-01-01T10:00:01Z",
            chat_message_id: 2,
            summary: "Werkzeug A wird gepflegt.",
            withheld: [],
            direct_conversation_id: null,
          },
        ],
      },
    );
    const cardEl = await screen.findByTestId("work-card");
    expect(cardEl.textContent).toContain("Zwei Backup-Werkzeuge vergleichen");
    expect(cardEl.textContent).toContain("Werkzeug A wird gepflegt.");
    // it stands in the row of message 2, before the next message
    const rows = Array.from(document.querySelectorAll(".talk-row"));
    const row = rows.find((r) => r.contains(cardEl));
    expect(row?.textContent).toContain("Ich habe das an Recherche weitergegeben.");
    expect(row?.textContent).not.toContain("Danke");
  });

  it("asks for no work cards in another program's conversation", async () => {
    const mock = setup({
      ...CONV,
      application: "dev",
      messages: [msg(1, "user", "Hallo"), msg(2, "assistant", "Hallo zurück")],
    });
    await screen.findByText("Hallo zurück");
    expect(mock.calls.some((c) => c.url.includes("/orders"))).toBe(false);
  });

  it("shows the Akte of each turn and a new Akte's card in Clipper's conversation (D138)", async () => {
    setup(
      {
        ...CONV,
        application: "chat",
        messages: [
          msg(1, "user", "The backup failed"),
          msg(2, "assistant", "I asked Administration."),
          msg(3, "user", "Jellyfin buffers"),
          msg(4, "assistant", "Shall I open an Akte?"),
        ],
      },
      [CONV],
      {
        "GET /api/conversations/c1/akten": {
          filings: [
            {
              message_id: 2,
              state: "filed",
              by: "routing",
              project_id: "a1",
              title: "Backup",
              ablage: "Homelab",
              change_set_id: null,
            },
            {
              message_id: 4,
              state: "proposed",
              by: "routing",
              project_id: null,
              title: "Jellyfin",
              ablage: "Media",
              change_set_id: "cs1",
            },
          ],
        },
      },
    );
    const chip = await screen.findByTestId("akten-chip");
    const rows = Array.from(document.querySelectorAll(".talk-row"));
    expect(rows.find((r) => r.contains(chip))?.textContent).toContain("I asked Administration.");
    expect(chip.textContent).toContain("Homelab › Backup");
    // the new Akte is a card inside the answer, not a chip
    const card = screen.getByTestId("akten-proposal");
    expect(card.closest(".talk-assistant")?.textContent).toContain("Shall I open an Akte?");
    expect(screen.getAllByTestId("akten-chip")).toHaveLength(1);
  });

  it("asks for no Akten in another program's conversation", async () => {
    const mock = setup({
      ...CONV,
      application: "dev",
      messages: [msg(1, "user", "Hallo"), msg(2, "assistant", "Hallo zurück")],
    });
    await screen.findByText("Hallo zurück");
    expect(mock.calls.some((c) => c.url.includes("/akten"))).toBe(false);
  });

  it("puts the window's actions and the origin in the header above the stream (#173)", async () => {
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "GET /api/conversations/c1": { ...CONV, messages: [msg(1, "user", "Hello?")] },
      "GET /api/conversations/c1/memory": [],
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <TalkPage
        api={api}
        conversationId="c1"
        headerActions={<button type="button">Hand over</button>}
      />,
    );
    await screen.findByText("Hello?");
    const head = screen.getByTestId("talk-head");
    const stream = screen.getByRole("log");
    const action = screen.getByRole("button", { name: "Hand over" });
    expect(head.contains(action)).toBe(true);
    expect(head.contains(screen.getByTestId("chat-origin"))).toBe(true);
    // the header is not part of the stream, so a scrolled message never slides under it
    expect(stream.contains(head)).toBe(false);
    expect(stream.contains(action)).toBe(false);
  });

  it("says in the header from the first answer that read the screen on: no internet, no memory (D131)", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Was ist offen?"),
        msg(2, "assistant", "Ich sehe den Editor.", { screen_read: true }),
        msg(3, "user", "Und jetzt?"),
      ],
    });
    const mark = await screen.findByTestId("screen-read-mark");
    expect(mark.textContent).toBe("Bildschirm gelesen, kein Gedächtnis");
    // in the origin's one line, not a line of its own
    expect(screen.getByTestId("chat-origin").contains(mark)).toBe(true);
    // the origin beside it says what holds now, not "internet on"
    expect(screen.getByTestId("talk-head").textContent).toContain("Internet aus");
    expect(screen.getByTestId("talk-head").textContent).not.toContain("Internet an");
  });

  it("keeps the header to one short line: the tool list, in the person's language, behind Tools", async () => {
    const tools = {
      groups: [
        { key: "docker", label: "Docker containers, their logs and compose projects" },
        { key: "brand-new", label: "Brand-new group" },
      ],
      nodes: [],
      internet: { node: null },
    };
    const mock = setup({ ...CONV, messages: [msg(1, "user", "Hello?")] }, [CONV], {
      "GET /api/chat/tools": tools,
      "GET /api/chat/tools?application=chat": tools,
    });
    await screen.findByText("Hello?");
    await waitFor(() => expect(mock.calls.some((c) => c.url.startsWith("/api/chat/tools"))).toBe(true));
    const origin = screen.getByTestId("chat-origin");
    const button = screen.getByTestId("chat-origin-tools-button");
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByTestId("chat-origin-tools")).toBeNull();
    expect(button.textContent).toBe("Werkzeuge");
    expect(origin.textContent).toMatch(/Internet (an|aus)/);
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const list = screen.getByTestId("chat-origin-tools");
    expect(button.getAttribute("aria-controls")).toBe(list.id);
    await waitFor(() => expect(list.textContent).toContain("Docker-Container"));
    // the hub's English label is the fallback for a group the GUI has no name for
    expect(list.textContent).toContain("Brand-new group");
    expect(list.textContent).not.toContain("Docker containers, their logs");
    fireEvent.click(button);
    expect(screen.queryByTestId("chat-origin-tools")).toBeNull();
  });

  it("shows no screen mark in a chat that never read the screen", async () => {
    setup({ ...CONV, messages: [msg(1, "user", "Hello?"), msg(2, "assistant", "Hi", { screen_read: false })] });
    await screen.findByText("Hi");
    expect(screen.queryByTestId("screen-read-mark")).toBeNull();
  });

  it("asks nothing about reviews while no chat is open yet", async () => {
    const mock = mockFetch({
      "GET /api/conversations": [],
      "POST /api/conversations": CONV,
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<TalkPage api={api} />);
    await screen.findByLabelText("Schreib mir …");
    expect(mock.calls.some((c) => c.url.includes("/conversations//"))).toBe(
      false,
    );
  });

  it("lets a cut-off answer go on", async () => {
    const mock = setup({
      ...CONV,
      messages: [
        msg(1, "user", "Tell me"),
        msg(2, "assistant", "Once upon", { status: "truncated" }),
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Fortsetzen" }));
    await waitFor(() =>
      expect(
        mock.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.startsWith("/api/conversations/c1/continue"),
        ),
      ).toBe(true),
    );
  });

  it("asks for the last answer again", async () => {
    const mock = setup({
      ...CONV,
      messages: [
        msg(1, "user", "Tell me"),
        msg(2, "assistant", "Once upon a time"),
      ],
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Neu antworten" }),
    );
    await waitFor(() =>
      expect(
        mock.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.startsWith("/api/conversations/c1/regenerate"),
        ),
      ).toBe(true),
    );
  });

  it("shows the old answer again when the hub refuses a regenerate", async () => {
    setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Tell me"),
          msg(2, "assistant", "Once upon a time"),
        ],
      },
      [CONV],
      {
        "POST /api/conversations/c1/regenerate": new Response(
          JSON.stringify({
            detail: { code: "no_node", message: "no node is free" },
          }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        ),
      },
    );
    await screen.findByText("Once upon a time");
    fireEvent.click(
      await screen.findByRole("button", { name: "Neu antworten" }),
    );
    await waitFor(() =>
      expect(screen.queryByText("Once upon a time")).toBeNull(),
    );
    expect(await screen.findByText("Once upon a time")).toBeTruthy();
  });

  it("offers no 'continue' for a complete answer and nothing after the person's own message", async () => {
    setup({
      ...CONV,
      messages: [msg(1, "user", "Hi"), msg(2, "assistant", "Hello")],
    });
    expect(
      await screen.findByRole("button", { name: "Neu antworten" }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Fortsetzen" })).toBeNull();
    cleanup();
    setup({ ...CONV, messages: [msg(1, "user", "Hi")] });
    await screen.findByText("Hi");
    expect(screen.queryByRole("button", { name: "Neu antworten" })).toBeNull();
  });

  it("opens on a new chat, not the newest one, and makes it only with its first message (#814)", async () => {
    const created = { ...CONV, id: "c9" };
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "GET /api/conversations/c1": { ...CONV, messages: [msg(1, "user", "Old question")] },
      "POST /api/conversations": created,
      "GET /api/conversations/c9": { ...created, messages: [] },
      "GET /api/conversations/c9/memory": [],
      "POST /api/conversations/c9/messages": () => sseResponse([["done", { message: msg(2, "assistant", "Hi") }]]),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const listed: string[] = [];
    const onList = () => listed.push("asked");
    window.addEventListener("topcoat:conversations", onList);
    render(<TalkPage api={api} />);
    const box = await screen.findByLabelText("Schreib mir …");
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    // a new, empty chat: the last one is not opened, and nothing is made yet
    expect(screen.queryByText("Old question")).toBeNull();
    expect(mock.calls.some((c) => c.url === "/api/conversations/c1")).toBe(false);
    expect(mock.calls.some((c) => c.method === "POST" && c.url === "/api/conversations")).toBe(false);
    expect((box as HTMLTextAreaElement).disabled).toBe(false);
    expect(screen.getByText("Sag, was dich besch\u00e4ftigt.")).toBeTruthy();
    expect(screen.getByTestId("chat-origin")).toBeTruthy();

    fireEvent.change(box, { target: { value: "First words" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() =>
      expect(mock.calls.some((c) => c.method === "POST" && c.url === "/api/conversations/c9/messages")).toBe(true),
    );
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
    // Start's list of open chats looks again at once
    expect(listed.length).toBeGreaterThan(0);
    window.removeEventListener("topcoat:conversations", onList);
  });

  it("Start's own 'New chat' turns a chat it made back into a new one, made again only with a message (#813)", async () => {
    const created = { ...CONV, id: "c9" };
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "POST /api/conversations": created,
      "GET /api/conversations/c9": { ...created, messages: [msg(1, "user", "First words")] },
      "GET /api/conversations/c9/memory": [],
      "POST /api/conversations/c9/messages": () => sseResponse([["done", { message: msg(2, "assistant", "Hi") }]]),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<TalkPage api={api} />);
    const box = await screen.findByLabelText("Schreib mir …");
    fireEvent.change(box, { target: { value: "First words" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByText("First words")).toBeTruthy();
    // another application's event leaves it alone
    act(() => {
      window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: "research" }));
    });
    expect(screen.getByText("First words")).toBeTruthy();
    act(() => {
      window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: "chat" }));
    });
    expect(await screen.findByText("Sag, was dich besch\u00e4ftigt.")).toBeTruthy();
    expect(screen.queryByText("First words")).toBeNull();
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
  });

  it("Start's own 'New chat' drops a new section the made chat had asked for (#813)", async () => {
    const created = { ...CONV, id: "c9" };
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "POST /api/conversations": created,
      "GET /api/conversations/c9": {
        ...created,
        messages: [msg(1, "user", "First words"), msg(2, "assistant", "Hi")],
      },
      "GET /api/conversations/c9/memory": [],
      "GET /api/conversations/c9/segments": { enabled: true, idle_seconds: 1200, segments: [] },
      "POST /api/conversations/c9/messages": () => sseResponse([["done", { message: msg(2, "assistant", "Hi") }]]),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<TalkPage api={api} />);
    const box = await screen.findByLabelText("Schreib mir …");
    fireEvent.change(box, { target: { value: "First words" } });
    fireEvent.keyDown(box, { key: "Enter" });
    fireEvent.click(await screen.findByRole("button", { name: "Neuer Abschnitt" }));
    expect(await screen.findByTestId("section-pending")).toBeTruthy();
    act(() => {
      window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: "chat" }));
    });
    expect(await screen.findByText("Sag, was dich besch\u00e4ftigt.")).toBeTruthy();
    expect(screen.queryByTestId("section-pending")).toBeNull();
  });

  it("a new chat sent twice in a row is made once and gets the text once (#814)", async () => {
    let release: () => void = () => undefined;
    const made = new Promise<void>((r) => (release = r));
    const mock = mockFetch({
      "GET /api/conversations": [],
      "POST /api/conversations": async () => {
        await made;
        return jsonResponse({ ...CONV, id: "c9" }, 201);
      },
      "GET /api/conversations/c9": { ...CONV, id: "c9", messages: [] },
      "GET /api/conversations/c9/memory": [],
      "POST /api/conversations/c9/messages": () => sseResponse([["done", { message: msg(2, "assistant", "Hi") }]]),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<TalkPage api={api} />);
    const box = (await screen.findByLabelText("Schreib mir …")) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "First words" } });
    fireEvent.keyDown(box, { key: "Enter" });
    // the input empties at once: a second Enter while the chat is made sends nothing again
    expect(box.value).toBe("");
    fireEvent.keyDown(box, { key: "Enter" });
    await act(async () => {
      release();
      await new Promise((r) => setTimeout(r, 50));
    });
    await waitFor(() =>
      expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations/c9/messages")).toHaveLength(1),
    );
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
  });

  it("a new chat the hub refuses to make keeps the words and says so (#814)", async () => {
    const mock = mockFetch({
      "GET /api/conversations": [],
      "POST /api/conversations": () => jsonResponse({ detail: "no" }, 503),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(<TalkPage api={api} />);
    const box = (await screen.findByLabelText("Schreib mir …")) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "First words" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByText("Das hat gerade nicht geklappt. Versuch es gleich noch einmal.")).toBeTruthy();
    expect(box.value).toBe("First words");
  });

  describe("a message on its way (one Enter, one message)", () => {
    const PNG = new File(
      [Uint8Array.from("\x89PNG\r\n\x1a\n", (c) => c.charCodeAt(0))],
      "a.png",
      { type: "image/png" },
    );
    const wait = (ms = 50) => act(() => new Promise<void>((r) => setTimeout(r, ms)));
    const done = (id: number, text: string) => () =>
      sseResponse([["done", { message: msg(id, "assistant", text) }]]);
    const type = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
    const enter = (box: HTMLElement) => fireEvent.keyDown(box, { key: "Enter" });
    const newChat = () =>
      act(() => {
        window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: "chat" }));
      });
    async function paste(box: HTMLElement) {
      fireEvent.paste(box, {
        clipboardData: { items: [{ kind: "file", getAsFile: () => PNG }], files: [PNG] },
      });
      await waitFor(() => expect(document.querySelector("img")).toBeTruthy());
    }

    /** A new chat whose making the test lets through (`answers[n]`), c1 first, then c2 ... */
    async function freshPage(refuse = false) {
      const answers: (() => void)[] = [];
      const routes: Record<string, unknown> = {
        "GET /api/conversations": [],
        "POST /api/conversations": async () => {
          const id = `c${answers.length + 1}`;
          await new Promise<void>((r) => answers.push(r));
          return refuse ? jsonResponse({ detail: "no" }, 503) : jsonResponse({ ...CONV, id }, 201);
        },
      };
      for (const id of ["c1", "c2"]) {
        routes[`GET /api/conversations/${id}`] = { ...CONV, id, messages: [] };
        routes[`GET /api/conversations/${id}/memory`] = [];
        routes[`POST /api/conversations/${id}/messages`] = done(9, `Answer in ${id}`);
      }
      const mock = mockFetch(routes);
      render(<TalkPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />);
      const box = (await screen.findByRole("textbox")) as HTMLTextAreaElement;
      const sent = () =>
        mock.calls
          .filter((c) => c.method === "POST" && c.url.endsWith("/messages"))
          .map((c) => {
            const body = c.body as { content: string; images?: string[] };
            return [c.url.split("/")[3], body.content, body.images?.length ?? 0];
          });
      return { answers, box, sent };
    }

    it("a new chat with a picture and two Enters sends the picture once", async () => {
      const { answers, box, sent } = await freshPage();
      await paste(box);
      type(box, "what is this?");
      enter(box);
      enter(box);
      await wait();
      answers.forEach((go) => go());
      await wait();
      expect(answers).toHaveLength(1);
      expect(sent()).toEqual([["c1", "what is this?", 1]]);
    });

    it("words typed while the new chat is made stay in the input and go out with the next Enter", async () => {
      const { answers, box, sent } = await freshPage();
      type(box, "first");
      enter(box);
      type(box, "second");
      enter(box);
      expect(box.value).toBe("second");
      await wait();
      answers.forEach((go) => go());
      await screen.findByText("Answer in c1");
      expect(sent()).toEqual([["c1", "first", 0]]);
      expect(box.value).toBe("second");
    });

    it("a refused new chat gives the picture back too", async () => {
      const { answers, box, sent } = await freshPage(true);
      await paste(box);
      type(box, "what is this?");
      enter(box);
      await wait();
      expect(document.querySelector("img")).toBeNull();
      answers.forEach((go) => go());
      await waitFor(() => expect(box.value).toBe("what is this?"));
      expect(document.querySelector("img")).toBeTruthy();
      expect(sent()).toEqual([]);
    });

    it("'New chat' while the first chat is made stays on the new one; the message still goes out", async () => {
      const { answers, box, sent } = await freshPage();
      type(box, "first");
      enter(box);
      await wait();
      newChat();
      answers[0]!();
      await wait();
      expect(sent()).toEqual([["c1", "first", 0]]);
      expect(screen.queryByText("Answer in c1")).toBeNull();
      expect(screen.getByText("Sag, was dich besch\u00e4ftigt.")).toBeTruthy();
      // and what is written now makes a chat of its own
      type(box, "other");
      enter(box);
      await wait();
      answers[1]!();
      expect(await screen.findByText("Answer in c2")).toBeTruthy();
      expect(sent()).toEqual([
        ["c1", "first", 0],
        ["c2", "other", 0],
      ]);
    });

    it("the late first chat does not end the wait of the second one", async () => {
      const { answers, box, sent } = await freshPage();
      type(box, "first");
      enter(box);
      await wait();
      newChat();
      type(box, "other");
      enter(box);
      await wait();
      answers[0]!();
      await wait();
      type(box, "too early");
      enter(box);
      await wait();
      expect(answers).toHaveLength(2);
      answers[1]!();
      expect(await screen.findByText("Answer in c2")).toBeTruthy();
      expect(sent().map((s) => s[1])).toEqual(["first", "other"]);
    });

    it("after a rest two quick Enters ask for one section, and the window goes on in it", async () => {
      let sections = 0;
      let go: () => void = () => undefined;
      const s1 = { ...CONV, id: "s1", continues_id: "c1" };
      const mock = setup(
        { ...CONV, messages: [msg(1, "user", "Old question"), msg(2, "assistant", "Old answer")] },
        [CONV],
        {
          "POST /api/conversations/c1/section": async () => {
            sections += 1;
            await new Promise<void>((r) => (go = r));
            return jsonResponse({ created: true, conversation: s1 });
          },
          "POST /api/conversations/s1/section": { created: false, conversation: s1 },
          "GET /api/conversations/s1": { ...s1, messages: [] },
          "POST /api/conversations/s1/messages": done(11, "New answer"),
        },
      );
      await screen.findByText("Old answer");
      const box = screen.getByRole("textbox") as HTMLTextAreaElement;
      type(box, "first");
      enter(box);
      type(box, "second");
      enter(box);
      await wait();
      expect(sections).toBe(1);
      // nothing else starts from the old chat meanwhile
      expect(screen.getByRole("button", { name: "Neu antworten" })).toHaveProperty("disabled", true);
      go();
      expect(await screen.findByText("New answer")).toBeTruthy();
      expect(box.value).toBe("second");
      enter(box);
      await wait();
      expect(sections).toBe(1);
      expect(
        mock.calls
          .filter((c) => c.method === "POST" && c.url.endsWith("/messages"))
          .map((c) => [c.url, (c.body as { content: string }).content]),
      ).toEqual([
        ["/api/conversations/s1/messages", "first"],
        ["/api/conversations/s1/messages", "second"],
      ]);
    });
  });

  it("opens the chat it is given (a link, the list, a hand-over), not a new one", async () => {
    setup({ ...CONV, messages: [msg(1, "user", "Old question")] });
    expect(await screen.findByText("Old question")).toBeTruthy();
  });

  it("shows the traffic light of the second look and the sources behind the answer on click", async () => {
    setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Is the laptop on?"),
          msg(2, "assistant", "Yes, it stays on.", {
            memory_refs: [
              {
                id: "n1",
                text: "Laptop stays on",
                evidence: "doc",
                status: "active",
              },
            ],
          }),
        ],
      },
      [CONV],
      {
        "GET /api/conversations/c1/review-lights": {
          lights: { "2": "ok" },
          waiting: [],
        },
      },
    );
    const mark = await screen.findByTestId("evidence-mark");
    expect(mark.textContent).toBe("geprüft");
    expect(mark.getAttribute("data-light")).toBe("ok");
    expect(screen.queryByText("Laptop stays on")).toBeNull();
    fireEvent.click(mark);
    expect(screen.getByText("Laptop stays on")).toBeTruthy();
    expect(screen.getByText(/aus deinen Notizen/)).toBeTruthy();
  });

  it.each([
    ["waiting", { lights: {}, waiting: [2] }, "wartet auf die Zweitprüfung"],
    ["hint", { lights: { "2": "hint" }, waiting: [] }, "kleine Mängel"],
    ["error", { lights: { "2": "error" }, waiting: [] }, "Fehler gefunden"],
  ])("shows the %s light under an answer", async (light, body, label) => {
    setup(
      {
        ...CONV,
        messages: [msg(1, "user", "Hi"), msg(2, "assistant", "Hello")],
      },
      [CONV],
      { "GET /api/conversations/c1/review-lights": body },
    );
    const mark = await screen.findByTestId("evidence-mark");
    expect(mark.textContent).toBe(label);
    expect(mark.getAttribute("data-light")).toBe(light);
  });

  it("says openly which node answered when it was not the expected one", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Hi"),
        msg(2, "assistant", "Hello", {
          node: "node-laptop",
          fallback_from: "node-amd",
        }),
      ],
    });
    const mark = await screen.findByTestId("evidence-mark");
    expect(mark.textContent).toBe("über node-laptop");
    fireEvent.click(mark);
    expect(screen.getByText(/node-amd nicht verfügbar/)).toBeTruthy();
  });

  it("answers a failed run with one calm sentence, not the error", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Hi"),
        msg(2, "assistant", "", {
          status: "error",
          error: "upstream 502 node-amd",
        }),
      ],
    });
    expect(await screen.findByText(/nicht geklappt/)).toBeTruthy();
    expect(screen.queryByText(/502/)).toBeNull();
  });
});

describe("report cards", () => {
  it("shows the card folded next to the closing sentences", async () => {
    const card = {
      version: 1,
      task_id: "t1",
      status: "complete",
      incomplete: false,
      incomplete_reason: null,
      summary: "Alles in Ordnung.",
      findings: [],
      assumptions: [],
      proposal: null,
      evidence: [],
      notes: [],
    };
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Prüf bitte Plex"),
        msg(2, "assistant", "card", { kind: "report", report: card }),
        msg(
          3,
          "assistant",
          "Plex läuft, ich habe nichts Auffälliges gefunden.",
        ),
      ],
    });
    expect(await screen.findByText("Ergebnis der Prüfung")).toBeTruthy();
    expect(screen.getByText(/nichts Auffälliges/)).toBeTruthy();
  });

  it("is one answer: no looking-now bubble, the card follows the answer", async () => {
    const card = {
      version: 1,
      task_id: "t1",
      status: "complete",
      incomplete: false,
      incomplete_reason: null,
      summary: "Alles in Ordnung.",
      findings: [],
      assumptions: [],
      proposal: null,
      evidence: [],
      notes: [],
    };
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Prüf bitte Plex"),
        msg(2, "assistant", "Schau ich mir an."),
        msg(3, "assistant", "card", { kind: "report", report: card }),
        msg(4, "assistant", "Plex läuft, nichts Auffälliges.", {
          agent_task_id: "t1",
        }),
      ],
    });
    const answer = await screen.findByText(/nichts Auffälliges/);
    expect(screen.queryByText("Schau ich mir an.")).toBeNull();
    const report = screen.getByText("Ergebnis der Prüfung");
    expect(
      answer.compareDocumentPosition(report) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

describe("a check's proposal under the answer (#842)", () => {
  const card = {
    version: 1,
    task_id: "t1",
    status: "complete",
    incomplete: false,
    incomplete_reason: null,
    summary: "Nichts freigegeben.",
    findings: [],
    assumptions: [],
    proposal: null,
    evidence: [],
    notes: [],
    proposals_for: "t1",
  };
  const release = {
    id: "p1",
    task_id: "t1",
    origin: "agent",
    kind: "folder_release",
    node: "node-nvidia",
    capability: "files.release",
    input: { path: "C:\\TopcoatTest\\logs" },
    reason: "Die Logs lesen",
    effect: "",
    who_notices: "",
    way_back: "",
    evidence: [],
    preview: null,
    hash: "h",
    status: "pending",
    expires_at: null,
    decided_at: null,
    result: null,
    created_at: null,
  };

  function expectOneCardOutsideTheFold() {
    const cards = screen.getAllByTestId("task-proposals");
    expect(cards).toHaveLength(1);
    expect(cards[0]!.closest("details")).toBeNull();
    expect(
      screen.getByTestId("proposal-folder-release").textContent,
    ).toContain("C:\\TopcoatTest\\logs");
  }

  it("shows the card of the answer's check unfolded, and once", async () => {
    setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Gib mir eine Karte für den Ordner"),
          msg(2, "assistant", "card", { kind: "report", report: card }),
          msg(3, "assistant", "Die Karte zur Freigabe wartet unter der Antwort.", {
            agent_task_id: "t1",
          }),
        ],
      },
      [CONV],
      { "GET /api/agent/tasks/t1/proposals": [release] },
    );
    await screen.findByTestId("task-proposals");
    expectOneCardOutsideTheFold();
  });

  it("shows it unfolded for a report that stands on its own, too", async () => {
    setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Gib mir eine Karte für den Ordner"),
          msg(2, "assistant", "card", { kind: "report", report: card }),
        ],
      },
      [CONV],
      { "GET /api/agent/tasks/t1/proposals": [release] },
    );
    await screen.findByTestId("task-proposals");
    expectOneCardOutsideTheFold();
  });
});

describe("visibleMessages", () => {
  it("keeps what was said and drops progress lines, cards and empty answers", () => {
    const messages = [
      msg(1, "user", "a"),
      msg(2, "assistant", "tool runs", { kind: "progress" }),
      msg(3, "assistant", "card", { kind: "report" }), // no card data: nothing to show
      msg(4, "assistant", "", {}),
      msg(5, "assistant", "b", { kind: "say" }),
    ];
    expect(visibleMessages(messages).map((m) => m.id)).toEqual([1, 5]);
  });

  it("shows a hand-over's dossier like the person's message", () => {
    const messages = [msg(1, "user", "Hand-over from chat.", { kind: "handover_dossier" })];
    expect(visibleMessages(messages).map((m) => m.id)).toEqual([1]);
  });

  describe("background work", () => {
    const MESSAGES = [msg(1, "user", "Hallo?"), msg(2, "assistant", "Hallo.")];

    it("says that the summary is still being brought up to date, and nothing otherwise", async () => {
      setup({ ...CONV, messages: MESSAGES }, [CONV], {
        "GET /api/conversations/c1/background": { state: "waiting" },
      });
      const note = await screen.findByTestId("background-work");
      expect(note.textContent).toContain("weiterschreiben");
    });

    it("shows no note when the background is idle or the hub cannot say", async () => {
      setup({ ...CONV, messages: MESSAGES }, [CONV], {
        "GET /api/conversations/c1/background": { state: "idle" },
      });
      await screen.findByText("Hallo.");
      await waitFor(() =>
        expect(screen.queryByTestId("background-work")).toBeNull(),
      );
    });
  });

  describe("sections", () => {
    const seg = (
      first: number,
      last: number,
      from: string,
      to: string,
      summary: string | null,
    ) => ({
      first_message_id: first,
      last_message_id: last,
      started_at: from,
      ended_at: to,
      messages: last - first + 1,
      current: false,
      summary,
    });
    const SEGMENTS = {
      enabled: true,
      idle_seconds: 1200,
      segments: [
        seg(
          1,
          2,
          "2026-01-01T10:00:00Z",
          "2026-01-01T10:01:00Z",
          "Plex läuft auf node-a.",
        ),
        {
          ...seg(3, 4, "2026-01-01T12:00:00Z", "2026-01-01T12:01:00Z", null),
          current: true,
        },
      ],
    };
    const MESSAGES = [
      msg(1, "user", "Wo läuft Plex?"),
      msg(2, "assistant", "Auf node-a."),
      msg(3, "user", "Und das Backup?"),
      msg(4, "assistant", "Nachts."),
    ];

    it("marks where a new section begins and offers the summary of the one before", async () => {
      setup({ ...CONV, messages: MESSAGES }, [CONV], {
        "GET /api/conversations/c1/segments": SEGMENTS,
      });
      const cut = await screen.findByTestId("section-break");
      expect(cut.textContent).toContain("Neuer Abschnitt");
      expect(cut.textContent).toContain("nach 119 Min. Pause");
      expect(cut.textContent).toContain("Plex läuft auf node-a.");
      // it sits right before the first message of the new section
      expect(cut.parentElement?.textContent).toContain("Und das Backup?");
    });

    it("keeps the newer sections and thread when an older answer comes late", async () => {
      const late: ((r: Response) => void)[] = [];
      const firstLate = (newer: unknown) => {
        let asked = 0;
        return () =>
          asked++ === 0
            ? new Promise<Response>((resolve) => late.push(resolve))
            : jsonResponse(newer);
      };
      const thread = (title: string) => ({
        enabled: true,
        idle_seconds: 1200,
        sections: [
          { id: "c0", title, started_at: "2025-12-31T10:00:00Z", ended_at: "2025-12-31T10:05:00Z",
            messages: 2, summary: null, current: false },
          { id: "c1", title: "x", started_at: "2026-01-01T10:00:00Z", ended_at: null,
            messages: 4, summary: null, current: true },
        ],
      });
      setup({ ...CONV, messages: MESSAGES }, [CONV], {
        "GET /api/conversations/c1/segments": firstLate(SEGMENTS),
        "GET /api/conversations/c1/thread": firstLate(thread("Newer")),
      });
      await screen.findByTestId("section-break");
      const earlier = await screen.findByRole("button", { name: "Frühere Abschnitte anzeigen" });
      expect(late).toHaveLength(2);
      await act(async () => {
        late[0]?.(jsonResponse({ ...SEGMENTS, enabled: false }));
        late[1]?.(jsonResponse({ ...thread("Older"), enabled: false }));
        await new Promise((r) => setTimeout(r, 0));
      });
      expect(screen.getByTestId("section-break")).toBeTruthy();
      expect(earlier.isConnected).toBe(true);
    });

    it("shows no marks when the hub does not split conversations", async () => {
      setup({ ...CONV, messages: MESSAGES }, [CONV], {
        "GET /api/conversations/c1/segments": { ...SEGMENTS, enabled: false },
      });
      await screen.findByText("Und das Backup?");
      await waitFor(() =>
        expect(screen.queryByTestId("section-break")).toBeNull(),
      );
      expect(
        screen.queryByRole("button", { name: "Neuer Abschnitt" }),
      ).toBeNull();
    });

    it("marks a new section as pending and sends the next message into a new chat", async () => {
      const next = { ...CONV, id: "c2", continues_id: "c1" };
      const mock = setup({ ...CONV, messages: MESSAGES }, [CONV], {
        "GET /api/conversations/c1/segments": SEGMENTS,
        "POST /api/conversations/c1/section": {
          created: true,
          conversation: next,
        },
        "POST /api/conversations/c2/messages": new Response("", {
          status: 500,
        }),
      });
      fireEvent.click(
        await screen.findByRole("button", { name: "Neuer Abschnitt" }),
      );
      expect(await screen.findByTestId("section-pending")).toBeTruthy();
      // the window is empty: the old section is not shown under the new one
      expect(screen.queryByText("Und das Backup?")).toBeNull();
      // nothing is created until a message is written
      expect(mock.calls.some((c) => c.url.endsWith("/section"))).toBe(false);
      fireEvent.change(screen.getByRole("textbox"), {
        target: { value: "Etwas Neues" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Senden" }));
      await waitFor(() =>
        expect(
          mock.calls.some(
            (c) =>
              c.url === "/api/conversations/c1/section" &&
              JSON.stringify(c.body) === JSON.stringify({ force: true }),
          ),
        ).toBe(true),
      );
      await waitFor(() =>
        expect(
          mock.calls.some((c) => c.url === "/api/conversations/c2/messages"),
        ).toBe(true),
      );
    });

    it("shows the chats a chat continues above it, with the summary on the line between", async () => {
      const earlier = {
        ...CONV,
        id: "c0",
        messages: [
          msg(10, "user", "Frage von gestern"),
          msg(11, "assistant", "Antwort von gestern"),
        ],
      };
      setup(
        {
          ...CONV,
          messages: [
            msg(20, "user", "Frage von heute", {
              created_at: "2026-01-01T12:00:00Z",
            }),
          ],
        },
        [CONV, { ...CONV, id: "c0" }],
        {
          "GET /api/conversations/c0": earlier,
          "GET /api/conversations/c0/memory": [],
          "GET /api/conversations/c1/thread": {
            enabled: true,
            idle_seconds: 1200,
            more: false,
            sections: [
              {
                id: "c0",
                title: "",
                messages: 2,
                started_at: "2026-01-01T10:00:00Z",
                ended_at: "2026-01-01T10:05:00Z",
                summary: "Es ging um gestern.",
                current: false,
              },
              {
                id: "c1",
                title: "",
                messages: 1,
                started_at: "2026-01-01T12:00:00Z",
                ended_at: "2026-01-01T12:00:00Z",
                summary: null,
                current: true,
              },
            ],
          },
        },
      );
      // the window starts with the open chat only
      await screen.findByText("Frage von heute");
      expect(screen.queryByText("Antwort von gestern")).toBeNull();
      fireEvent.click(
        await screen.findByRole("button", {
          name: "Frühere Abschnitte anzeigen",
        }),
      );
      const cut = await screen.findByTestId("section-break");
      expect(cut.textContent).toContain("Es ging um gestern.");
      expect(cut.textContent).toContain("nach 115 Min. Pause");
      expect(screen.getByText("Antwort von gestern")).toBeTruthy();
      expect(cut.parentElement?.textContent).toContain("Frage von heute");
    });

    it("cuts at a user request without naming a pause", () => {
      const msgs = [
        msg(1, "user", "a"),
        msg(2, "assistant", "b"),
        msg(3, "user", "c"),
      ];
      const segments = [
        seg(1, 2, "2026-01-01T10:00:00Z", "2026-01-01T10:00:30Z", null),
        seg(3, 3, "2026-01-01T10:02:00Z", "2026-01-01T10:02:00Z", "S"),
      ];
      expect(sectionBreaks(msgs, segments, 1200)).toEqual([
        { index: 2, summary: null, pauseMinutes: 0 },
      ]);
      // one section only: nothing to mark; a section that starts at the top: nothing either
      expect(sectionBreaks(msgs, segments.slice(0, 1), 1200)).toEqual([]);
      expect(sectionBreaks([msg(5, "user", "x")], segments, 1200)).toEqual([]);
    });
  });
});

function item(id: number, o: Partial<ActivityItem> = {}): ActivityItem {
  return {
    id,
    kind: "tool",
    status: "ok",
    title: "docker.ps @ node-a",
    detail: null,
    data: {},
    at: "2026-01-01T10:00:01Z",
    ms: 120,
    ...o,
  };
}

const META = {
  conversation_id: "c1",
  user_message: null,
  continues: null,
  memory: [],
  message_id: 2,
  model: "m",
  node: "node-a",
  fallback_from: null,
  fallback_state: null,
  context: { length: 0, estimated_prompt_tokens: 0, trimmed: 0 },
  checking: "forced",
  internet: true,
  quality: "balanced",
};

describe("the chain of what the hub does (E7-01)", () => {
  it("is one folded line above a finished answer", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Wie geht es dem Server?"),
        msg(2, "assistant", "Alles ruhig.", {
          activity: [item(1), item(2, { title: "logs.search" })],
        }),
      ],
    });
    const chain = await screen.findByTestId("activity");
    expect(chain.hasAttribute("open")).toBe(false);
    expect(chain.textContent).toContain("2");
    expect(screen.getByText("Alles ruhig.")).toBeTruthy();
  });

  it("stays compact when a call failed: the summary line names the failure", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Prüf Plex"),
        msg(2, "assistant", "Teils erreicht.", {
          activity: [
            item(1),
            item(2, { status: "failed", detail: "unreachable" }),
          ],
        }),
      ],
    });
    const chain = await screen.findByTestId("activity");
    expect(chain.hasAttribute("open")).toBe(false);
    expect(chain.querySelector("summary")?.textContent).toContain("fehlgeschlagen: 1");
    expect(screen.getByRole("alert").textContent).toContain("unreachable");
  });

  it("shows no chain for an answer that has none", async () => {
    setup({
      ...CONV,
      messages: [msg(1, "user", "Hi"), msg(2, "assistant", "Hallo")],
    });
    await screen.findByText("Hallo");
    expect(screen.queryByTestId("activity")).toBeNull();
  });

  it("grows live, with the pause and note controls while a check runs", async () => {
    const live = controlledSse();
    setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Prüf Plex"),
          msg(2, "assistant", "", { status: "running" }),
        ],
      },
      [CONV],
      { "GET /api/chat/messages/2/stream?offset=0": () => live.response },
    );
    await screen.findByLabelText("Schreib mir …");
    live.push("meta", META, 0);
    live.push(
      "activity",
      { op: "add", item: item(1, { status: "running" }) },
      1,
    );
    const chain = await screen.findByTestId("talk-chain");
    expect(
      chain.querySelector("[data-testid=activity]")?.hasAttribute("open"),
    ).toBe(true);
    expect(await screen.findByTestId("check-controls")).toBeTruthy();
    // the plain done-steps list is only the fallback for a hub that sends no chain
    expect(screen.queryByTestId("done-steps")).toBeNull();
    live.push("activity", { op: "update", item: item(1, { status: "ok" }) }, 2);
    live.push(
      "activity",
      { op: "add", item: item(2, { status: "failed", detail: "timeout" }) },
      3,
    );
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("zu lange"),
    );
    live.push(
      "done",
      {
        message: msg(2, "assistant", "Fertig.", {
          activity: [item(1), item(2)],
        }),
      },
      4,
    );
    live.close();
    expect(await screen.findByText("Fertig.")).toBeTruthy();
    await waitFor(() => expect(screen.queryByTestId("talk-chain")).toBeNull());
  });

  it("offers to do what the answer only announced", async () => {
    setup({
      ...CONV,
      messages: [
        msg(1, "user", "Prüf Plex"),
        msg(2, "assistant", "Ich schaue mir das jetzt an.", {
          activity: [
            item(1, {
              kind: "announce",
              status: "failed",
              title: "",
              detail: "Ich schaue",
            }),
          ],
        }),
      ],
    });
    expect(await screen.findByTestId("announce-note")).toBeTruthy();
  });
});

describe("pointing at code (E8-01)", () => {
  const SHOW = item(1, {
    title: "repo.show",
    data: { input: { path: "hub/src/topcoat_hub/trace_tool.py", from: 3 } },
  });

  it("opens the reader once for a live repo.show item, not for an old answer", async () => {
    const live = controlledSse();
    setup(
      {
        ...CONV,
        messages: [
          msg(1, "user", "Zeig mir das"),
          msg(2, "assistant", "Früher.", { activity: [SHOW] }),
          msg(3, "user", "Nochmal"),
          msg(4, "assistant", "", { status: "running" }),
        ],
      },
      [CONV],
      { "GET /api/chat/messages/4/stream?offset=0": () => live.response },
    );
    await screen.findByLabelText("Schreib mir …");
    // the finished answer with the same item pointed at nothing
    expect(takeShow()).toBeNull();
    live.push("meta", { ...META, message_id: 4 }, 0);
    live.push("activity", { op: "add", item: SHOW }, 1);
    await waitFor(() =>
      expect(takeShow()?.path).toBe("hub/src/topcoat_hub/trace_tool.py"),
    );
    // the same item arriving again (an update) points once only
    live.push("activity", { op: "update", item: SHOW }, 2);
    live.close();
    expect(takeShow()).toBeNull();
  });

  it("puts a text another window handed over into the draft", async () => {
    setup({ ...CONV, messages: [msg(1, "user", "Hallo")] });
    const input = (await screen.findByLabelText(
      "Schreib mir …",
    )) as HTMLTextAreaElement;
    requestCompose("chat", "Wie wurde das beantwortet?");
    await waitFor(() => expect(input.value).toBe("Wie wurde das beantwortet?"));
  });

  it("shows ⋯ under a message and no number, the two ways to point at it behind ⋯ (D140)", async () => {
    setup({
      ...CONV,
      messages: [msg(1, "user", "Hallo"), msg(2, "assistant", "Hi")],
    });
    expect(await screen.findAllByRole("button", { name: "Mehr zu dieser Nachricht" })).toHaveLength(2);
    expect(screen.queryByText("#2")).toBeNull();
    expect(screen.queryByRole("button", { name: "In Entwicklung untersuchen" })).toBeNull();
  });

  it("puts one 'Check' in the answer's footer as a small button, not as a bar of its own (#77, D140)", async () => {
    let pressed = false;
    const mock = setup(
      { ...CONV, messages: [msg(1, "user", "Hallo"), msg(2, "assistant", "Hi")] },
      [CONV],
      {
        "POST /api/messages/2/check?language=de": () => {
          pressed = true;
          return jsonResponse(RUNNING_CHECK, 202);
        },
        "GET /api/conversations/c1/checks?language=de": () =>
          jsonResponse(pressed ? [RUNNING_CHECK] : []),
      },
    );
    const ask = await screen.findByRole("button", { name: "Prüfen" });
    // one per answer, in the line with the answer's time and number, none under the question
    expect(screen.getAllByRole("button", { name: "Prüfen" })).toHaveLength(1);
    const footer = ask.closest(".message-line");
    expect(footer?.textContent).not.toContain("#2");
    fireEvent.click(ask);
    await waitFor(() =>
      expect(mock.calls.some((c) => c.method === "POST" && c.url === "/api/messages/2/check?language=de")).toBe(true),
    );
    // the planned check runs: its card stands under the answer, the button waits for it
    const card = await screen.findByTestId("check-card");
    expect(card.textContent).toContain("Prüfung wird geplant");
    expect(screen.getByRole("button", { name: "Wird geprüft …" })).toHaveProperty("disabled", true);
  });

  it("shows a checked answer's verdict and its parts folded, instead of the old note (D140)", async () => {
    setup(
      { ...CONV, messages: [msg(1, "user", "Hallo"), msg(2, "assistant", "Hi")] },
      [CONV],
      {
        "GET /api/conversations/c1/checks?language=de": [DONE_CHECK],
        "GET /api/conversations/c1/reviews": [
          {
            id: "r1",
            conversation_id: "c1",
            message_id: 2,
            verdict: "hint",
            findings: [{ claim: "3.2 ist aktuell", reason: "kein Beleg", evidence: null }],
            reviewer_model: "m",
            reviewer_node: null,
            same_model: false,
            author_model: "a",
            author_node: null,
            seen: false,
            created_at: null,
          },
        ],
      },
    );
    const verdict = await screen.findByTestId("check-verdict");
    expect(verdict.textContent).toBe("Die Version ist nicht belegt; die Recherche fand 3.3.");
    const parts = screen.getAllByTestId("check-part");
    expect(parts.map((p) => p.querySelector(".check-part-who")?.textContent)).toEqual([
      "Zweiter Blick",
      "Recherche",
    ]);
    expect(parts[0]!.textContent).toContain("3.2 ist aktuell");
    expect(parts[1]!.textContent).toContain("Version 3.3 ist aktuell.");
    expect(screen.getByTestId("check-card-state").textContent).toBe("Geprüft");
    expect(screen.getByRole("button", { name: "Prüfen" })).toHaveProperty("disabled", false);
  });

  it("shows no verdict line when the model could not word one (D140)", async () => {
    setup(
      { ...CONV, messages: [msg(1, "user", "Hallo"), msg(2, "assistant", "Hi")] },
      [CONV],
      {
        "GET /api/conversations/c1/checks?language=de": [
          { ...DONE_CHECK, verdict: null, verdict_state: "none" },
        ],
      },
    );
    await screen.findByTestId("check-card");
    expect(screen.queryByTestId("check-verdict")).toBeNull();
    expect(screen.getAllByTestId("check-part")).toHaveLength(2);
  });
});

describe("the choices that stay in the calm view", () => {
  it("changes how much trouble the answer takes and keeps export and the internet at hand", async () => {
    const mock = setup(
      {
        ...CONV,
        messages: [msg(1, "user", "Hi"), msg(2, "assistant", "Hello")],
      },
      [CONV],
      {
        "GET /api/chat/settings": {
          user: { quality: "balanced", internet: true },
          hub: {},
          effective_model: "gemma-12b",
        },
        "PATCH /api/conversations/c1": { ...CONV, quality: "thorough" },
      },
    );
    const options = await screen.findByTestId("talk-options");
    const select = options.querySelector("select") as HTMLSelectElement;
    expect(select.value).toBe("balanced");
    expect(options.textContent).toContain("Export");
    fireEvent.change(select, { target: { value: "thorough" } });
    await waitFor(() =>
      expect(
        mock.calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/conversations/c1" &&
            (c.body as { quality?: string }).quality === "thorough",
        ),
      ).toBe(true),
    );
  });
});

// transcript -> new section -> message renders the whole page several times: its waitFor allows 5 s
// on a loaded runner, so the test itself needs more than vitest's default 5 s (CI on #450)
const SLOW_PATH_MS = 15_000;

describe("push to talk (D127)", () => {
  const link = new FakeVoiceLink();
  const voiceDeps = () => ({ link, mic: new FakeMicrophone(), player: new FakePlayer() });

  function talkSetup(voice: { transcribe: boolean; speak: boolean; dialogue?: boolean }, answer = "Es ist zehn Uhr. Schönen Abend!") {
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "GET /api/conversations/c1": {
        ...CONV,
        messages: [msg(1, "user", "Hi"), msg(2, "assistant", "Hallo")],
      },
      "GET /api/conversations/c1/memory": [],
      "GET /api/voice": voice,
      "POST /api/conversations/c1/section": { created: false, conversation: CONV },
      "POST /api/conversations/c1/messages": () =>
        sseResponse([
          ["meta", { ...META, message_id: 4 }],
          ["delta", { text: answer }],
          ["done", { message: msg(4, "assistant", answer) }],
        ]),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={api} conversationId="c1" />
      </VoiceDepsContext.Provider>,
    );
    return mock;
  }

  afterEach(() => {
    link.transcripts = [];
    link.spoken = [];
  });

  it("is not offered when no node can listen", async () => {
    talkSetup({ transcribe: false, speak: false });
    await screen.findByText("Hallo");
    expect(screen.queryByRole("button", { name: "Gedrückt halten zum Sprechen" })).toBeNull();
  });

  it("holding the key sends what was said as the message and reads the answer out", async () => {
    const mock = talkSetup({ transcribe: true, speak: true });
    link.transcripts.push("Wie spät ist es?");
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    fireEvent.pointerUp(key, { pointerId: 1 });
    // transcript -> new section -> message: several renders of the whole page, which took more
    // than waitFor's default 1 s on a loaded CI runner (114 ms locally)
    await waitFor(
      () =>
        expect(
          mock.calls.find((c) => c.method === "POST" && c.url === "/api/conversations/c1/messages")
            ?.body,
        ).toMatchObject({ content: "Wie spät ist es?" }),
      { timeout: 5000 },
    );
    expect(await screen.findByText("Es ist zehn Uhr. Schönen Abend!")).toBeTruthy();
    await waitFor(() =>
      expect(link.spoken.map((s) => s.text)).toEqual(["Es ist zehn Uhr.", "Schönen Abend!"]),
    );
    expect(link.spoken[0]!.opts.conversationId).toBe("c1");
  }, SLOW_PATH_MS);

  it.each(["the mouse", "Ctrl+Space"])("Esc in the overlay drops what is said while %s holds the key", async (by) => {
    const mock = talkSetup({ transcribe: true, speak: true });
    link.transcripts.push("Das war nicht für dich");
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    const overlay = inOverlay();
    try {
      const mouse = by === "the mouse";
      if (mouse) fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
      else fireEvent.keyDown(window, { code: "Space", key: " ", ctrlKey: true });
      await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
      act(() => overlay.esc());
      expect(key.getAttribute("aria-pressed")).toBe("false");
      expect(overlay.hidden()).toBe(0);
      if (mouse) fireEvent.pointerUp(key, { pointerId: 1 });
      else fireEvent.keyUp(window, { code: "Space", key: " ", ctrlKey: true });
      await act(() => new Promise((done) => setTimeout(done, 20)));
      expect(link.transcripts).toHaveLength(1); // nobody asked for the text of it
      expect(mock.calls.some((c) => c.method === "POST")).toBe(false);
      // with nothing left to stop, Esc is the overlay's again
      act(() => overlay.esc());
      expect(overlay.hidden()).toBe(1);
    } finally {
      overlay.stop();
    }
  });

  it("live mode is a switch with a headphones hint; the hub's transcript reloads the chat (#251)", async () => {
    const mock = talkSetup({ transcribe: true, speak: true, dialogue: true });
    const on = await screen.findByRole("button", { name: "Live-Gespräch beginnen" });
    fireEvent.click(on);
    expect(await screen.findByText(/Nimm wenn möglich Kopfhörer/)).toBeTruthy();
    const call = link.lives.at(-1)!;
    expect(call.opts).toMatchObject({ conversationId: "c1", language: "de" });
    const loads = () => mock.calls.filter((c) => c.url === "/api/conversations/c1").length;
    const before = loads();
    call.handlers.onSaid?.("person", "Wie spät ist es?");
    await waitFor(() => expect(loads()).toBeGreaterThan(before));
    act(() => link.agentAnswer({ firstWordMs: 1250, filler: false, card: true }));
    expect(await screen.findByText(/erstes Wort nach 1\.3 s\. Eine Karte wartet auf deinen Klick\./)).toBeTruthy();
    // a long answer goes on in the background and is announced later (D127, 2026-12-04)
    act(() => link.agentAnswer({ firstWordMs: null, filler: true, card: false, background: "moved" }));
    expect(await screen.findByText(/arbeitet noch daran und meldet sich/)).toBeTruthy();
    act(() => link.agentAnswer({ firstWordMs: 300, filler: false, card: false, background: "done" }));
    expect(await screen.findByText(/hat die Antwort von eben angesagt/)).toBeTruthy();
    expect(mock.calls.some((c) => c.method === "POST" && c.url === "/api/conversations/c1/messages")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Live-Gespräch beenden" }));
    await waitFor(() => expect(call.ended).toBe("hung up"));
    await waitFor(() => expect(screen.queryByText(/Nimm wenn möglich Kopfhörer/)).toBeNull());
  });

  it("in a new chat, what was said makes the chat and goes out as its first message (#814)", async () => {
    const answer = "Es ist zehn Uhr.";
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "GET /api/voice": { transcribe: true, speak: false },
      "POST /api/conversations": { ...CONV, id: "c9" },
      "GET /api/conversations/c9": { ...CONV, id: "c9", messages: [] },
      "GET /api/conversations/c9/memory": [],
      "POST /api/conversations/c9/messages": () =>
        sseResponse([
          ["meta", { ...META, message_id: 4 }],
          ["delta", { text: answer }],
          ["done", { message: msg(4, "assistant", answer) }],
        ]),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={api} />
      </VoiceDepsContext.Provider>,
    );
    link.transcripts.push("Wie spät ist es?");
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    expect((key as HTMLButtonElement).disabled).toBe(false);
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    fireEvent.pointerUp(key, { pointerId: 1 });
    await waitFor(
      () =>
        expect(mock.calls.find((c) => c.method === "POST" && c.url === "/api/conversations/c9/messages")?.body).toMatchObject({
          content: "Wie spät ist es?",
        }),
      { timeout: 5000 },
    );
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
    expect(await screen.findByText(answer)).toBeTruthy();
  }, SLOW_PATH_MS);

  it.each([false, true])("what is said while a typed first message is on its way waits for it (left by 'New chat': %s)", async (left) => {
    let go: () => void = () => undefined;
    const first = controlledSse();
    let streams = 0;
    const answer = msg(4, "assistant", "Eins.");
    const mock = mockFetch({
      "GET /api/conversations": [],
      "GET /api/voice": { transcribe: true, speak: false },
      "POST /api/conversations": async () => {
        await new Promise<void>((r) => (go = r));
        return jsonResponse({ ...CONV, id: "c9" }, 201);
      },
      "GET /api/conversations/c9": { ...CONV, id: "c9", messages: [] },
      "GET /api/conversations/c9/memory": [],
      "POST /api/conversations/c9/section": { created: false, conversation: { ...CONV, id: "c9" } },
      "POST /api/conversations/c9/messages": () =>
        streams++ === 0
          ? first.response
          : sseResponse([["done", { message: msg(6, "assistant", "Zwei.") }]]),
    });
    render(
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />
      </VoiceDepsContext.Provider>,
    );
    const sent = () =>
      mock.calls
        .filter((c) => c.method === "POST" && c.url === "/api/conversations/c9/messages")
        .map((c) => (c.body as { content: string }).content);
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    const box = screen.getByLabelText("Schreib mir …");
    fireEvent.change(box, { target: { value: "Getippt" } });
    fireEvent.keyDown(box, { key: "Enter" });
    link.transcripts.push("Gesagt");
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    fireEvent.pointerUp(key, { pointerId: 1 });
    await waitFor(() => expect(link.transcripts).toEqual([]), { timeout: 5000 });
    await act(() => new Promise<void>((r) => setTimeout(r, 50)));
    if (left) {
      act(() => {
        window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: "chat" }));
      });
    }
    go();
    await waitFor(() => expect(sent()).toEqual(["Getippt"]));
    first.push("done", { message: answer });
    first.close();
    if (left) await act(() => new Promise<void>((r) => setTimeout(r, 100)));
    else await waitFor(() => expect(sent()).toEqual(["Getippt", "Gesagt"]), { timeout: 5000 });
    expect(sent()).toHaveLength(left ? 1 : 2);
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
  }, SLOW_PATH_MS);

  it.each([false, true])("what is still being said when the new chat is there goes into that chat (left by 'New chat': %s)", async (left) => {
    let go: () => void = () => undefined;
    const first = controlledSse();
    let streams = 0;
    const mock = mockFetch({
      "GET /api/conversations": [],
      "GET /api/voice": { transcribe: true, speak: false },
      "POST /api/conversations": async () => {
        await new Promise<void>((r) => (go = r));
        return jsonResponse({ ...CONV, id: "c9" }, 201);
      },
      "GET /api/conversations/c9": { ...CONV, id: "c9", messages: [] },
      "GET /api/conversations/c9/memory": [],
      "POST /api/conversations/c9/section": { created: false, conversation: { ...CONV, id: "c9" } },
      "POST /api/conversations/c9/messages": () =>
        streams++ === 0
          ? first.response
          : sseResponse([["done", { message: msg(6, "assistant", "Zwei.") }]]),
    });
    render(
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} />
      </VoiceDepsContext.Provider>,
    );
    const sent = () =>
      mock.calls
        .filter((c) => c.method === "POST" && c.url === "/api/conversations/c9/messages")
        .map((c) => (c.body as { content: string }).content);
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    const box = screen.getByLabelText("Schreib mir …");
    fireEvent.change(box, { target: { value: "Getippt" } });
    fireEvent.keyDown(box, { key: "Enter" });
    link.transcripts.push("Gesagt");
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    go(); // the chat is there while the key is still held
    await waitFor(() => expect(sent()).toEqual(["Getippt"]), { timeout: 5000 });
    fireEvent.pointerUp(key, { pointerId: 1 });
    await waitFor(() => expect(link.transcripts).toEqual([]), { timeout: 5000 });
    await act(() => new Promise<void>((r) => setTimeout(r, 50)));
    if (left) {
      // it waits for the answer of the chat the person leaves: it is not said into the new one
      act(() => {
        window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT, { detail: "chat" }));
      });
    }
    first.push("done", { message: msg(4, "assistant", "Eins.") });
    first.close();
    if (left) await act(() => new Promise<void>((r) => setTimeout(r, 100)));
    else await waitFor(() => expect(sent()).toEqual(["Getippt", "Gesagt"]), { timeout: 5000 });
    expect(sent()).toHaveLength(left ? 1 : 2);
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
  }, SLOW_PATH_MS);

  it("in a new chat the hub refuses to make, what was said waits in the input (#814)", async () => {
    const mock = mockFetch({
      "GET /api/conversations": [],
      "GET /api/voice": { transcribe: true, speak: false },
      "POST /api/conversations": () => jsonResponse({ detail: "no" }, 503),
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    render(
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={api} />
      </VoiceDepsContext.Provider>,
    );
    link.transcripts.push("Wie spät ist es?");
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    fireEvent.pointerUp(key, { pointerId: 1 });
    const box = (await screen.findByLabelText("Schreib mir …")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.value).toBe("Wie spät ist es?"), { timeout: 5000 });
    expect(mock.calls.some((c) => c.method === "POST" && c.url.endsWith("/messages"))).toBe(false);
  }, SLOW_PATH_MS);

  it("Ctrl+Space works as the key too, even while typing", async () => {
    const mock = talkSetup({ transcribe: true, speak: false });
    link.transcripts.push("Hallo Topcoat");
    const box = await screen.findByLabelText("Schreib mir …");
    await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    fireEvent.keyDown(box, { code: "Space", key: " ", ctrlKey: true });
    await screen.findByText("Ich höre zu …");
    fireEvent.keyUp(box, { code: "Space", key: " ", ctrlKey: true });
    await waitFor(
      () => expect(mock.calls.some((c) => c.url === "/api/conversations/c1/messages")).toBe(true),
      { timeout: 5000 }, // as above: the same path, slow on a loaded runner
    );
  }, SLOW_PATH_MS);

  it("what was said while an answer was written never goes into another chat", async () => {
    const live = controlledSse();
    const other: Conversation = { ...CONV, id: "c2", title: "Anderes" };
    const mock = mockFetch({
      "GET /api/conversations": [CONV, other],
      "GET /api/conversations/c1": {
        ...CONV,
        messages: [msg(1, "user", "Prüf Plex"), msg(2, "assistant", "", { status: "running" })],
      },
      "GET /api/conversations/c2": { ...other, messages: [msg(5, "assistant", "Anderer Chat")] },
      "GET /api/conversations/c1/memory": [],
      "GET /api/conversations/c2/memory": [],
      "GET /api/chat/messages/2/stream?offset=0": () => live.response,
      "GET /api/voice": { transcribe: true, speak: true },
      "POST /api/conversations/c2/section": { created: false, conversation: other },
    });
    const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
    const page = (id: string) => (
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={api} conversationId={id} />
      </VoiceDepsContext.Provider>
    );
    const { rerender } = render(page("c1"));
    live.push("meta", META, 0);
    link.transcripts.push("Und wie spät ist es?");
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    fireEvent.pointerUp(key, { pointerId: 1 });
    await screen.findByText("Ich denke nach …"); // it waits for the answer being written
    rerender(page("c2"));
    await screen.findByText("Anderer Chat");
    await waitFor(() => expect(screen.queryByText("Ich denke nach …")).toBeNull());
    expect(mock.calls.filter((c) => c.method === "POST").map((c) => c.url)).toEqual([]);
    expect(link.spoken).toEqual([]);
  });

  it("shows the second answer of a live talk while it is written, not only the first", async () => {
    const live = { first: controlledSse(), second: controlledSse() };
    let messages = [msg(1, "user", "Eins?"), msg(2, "assistant", "", { status: "running" })];
    const mock = mockFetch({
      "GET /api/conversations": [CONV],
      "GET /api/conversations/c1": () => jsonResponse({ ...CONV, messages }),
      "GET /api/conversations/c1/memory": [],
      "GET /api/voice": { transcribe: true, speak: true, dialogue: true },
      "GET /api/chat/messages/2/stream?offset=0": () => live.first.response,
      "GET /api/chat/messages/4/stream?offset=0": () => live.second.response,
    });
    render(
      <VoiceDepsContext.Provider value={voiceDeps}>
        <TalkPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} conversationId="c1" />
      </VoiceDepsContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Live-Gespräch beginnen" }));
    live.first.push("meta", META, 0);
    live.first.push("delta", { text: "Erste Antwort" }, 1);
    await screen.findByText("Erste Antwort");
    live.first.push("done", { message: msg(2, "assistant", "Erste Antwort") }, 2);
    live.first.close();
    messages = [
      msg(1, "user", "Eins?"),
      msg(2, "assistant", "Erste Antwort"),
      msg(3, "user", "Zwei?"),
      msg(4, "assistant", "", { status: "running" }),
    ];
    await act(async () => link.lives.at(-1)!.handlers.onSaid?.("person", "Zwei?"));
    live.second.push("meta", { ...META, message_id: 4 }, 0);
    live.second.push("delta", { text: "Zweite Antwort" }, 1);
    await screen.findByText("Zweite Antwort", undefined, { timeout: 5000 });
  });

  it("a spoken yes is sent as text and confirms nothing (D15, D83)", async () => {
    const mock = talkSetup({ transcribe: true, speak: true }, "Gut.");
    link.transcripts.push("Ja, mach das");
    const key = await screen.findByRole("button", { name: "Gedrückt halten zum Sprechen" });
    fireEvent.pointerDown(key, { button: 0, pointerId: 1 });
    await waitFor(() => expect(key.getAttribute("aria-pressed")).toBe("true"));
    fireEvent.pointerUp(key, { pointerId: 1 });
    await waitFor(
      () => expect(mock.calls.some((c) => c.url === "/api/conversations/c1/messages")).toBe(true),
      { timeout: 5000 }, // as above: the same path, slow on a loaded runner
    );
    const posts = mock.calls.filter((c) => c.method !== "GET").map((c) => c.url);
    expect(posts).toEqual(["/api/conversations/c1/section", "/api/conversations/c1/messages"]);
  });
});

describe("a chat opened with a waiting first message (#339)", () => {
  afterEach(() => window.localStorage.removeItem("topcoat.pendingPrompt"));

  function answering(detail: ConversationDetail) {
    return setup(detail, [CONV], {
      "POST /api/conversations/c1/messages": () =>
        sseResponse([
          ["meta", { ...META, message_id: 2 }],
          ["delta", { text: "Der Bericht sagt …" }],
          ["done", { message: msg(2, "assistant", "Der Bericht sagt …") }],
        ]),
    });
  }

  const posts = (mock: ReturnType<typeof mockFetch>) =>
    mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations/c1/messages");

  it("sends the library's question as the first message, once", async () => {
    setPendingPrompt("c1", "Was steht in »Bericht«?");
    const mock = answering({ ...CONV, messages: [] });
    await screen.findByText("Der Bericht sagt …");
    expect(posts(mock)).toHaveLength(1);
    expect(posts(mock)[0]?.body).toMatchObject({ content: "Was steht in »Bericht«?" });
    expect(takePendingPrompt("c1")).toBeNull();
  });

  it("leaves a message for another chat waiting", async () => {
    setPendingPrompt("c2", "Was steht in »Bericht«?");
    const mock = answering({ ...CONV, messages: [] });
    await waitFor(() => expect(mock.calls.some((c) => c.url === "/api/conversations/c1")).toBe(true));
    await act(async () => {});
    expect(posts(mock)).toHaveLength(0);
    expect(takePendingPrompt("c2")).toBe("Was steht in »Bericht«?");
  });

  it("sends nothing into a chat that already has messages", async () => {
    setPendingPrompt("c1", "Was steht in »Bericht«?");
    const mock = answering({
      ...CONV,
      messages: [msg(1, "user", "Hi"), msg(2, "assistant", "Hallo")],
    });
    await screen.findByText("Hallo");
    expect(posts(mock)).toHaveLength(0);
  });
});
