import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import { offersClipper } from "../test/figureFixtures";
import { mockFetch } from "../test/mockFetch";
import { inOverlay } from "../test/overlay";
import type { ChatMessage, Conversation } from "../types";
import { FakeMicrophone, FakePlayer, FakeVoiceLink } from "./fake";
import { testWav } from "./level";
import { DONE_SPEAKING_MS } from "./live";
import { ShownContext } from "./shown";
import { VoiceDepsContext } from "./usePushToTalk";
import { VoicePage } from "./VoicePage";

const VOICE: Conversation = {
  id: "v1",
  title: "Abendplanung",
  model: null,
  node: null,
  persona_ref: "p1",
  channel: "voice",
  created_at: "2026-12-05T10:00:00Z",
  updated_at: "2026-12-05T10:00:00Z",
};

const PERSONAS = {
  templates: [{ id: "p1", name: "Mira", status: "active" }],
  own: [],
  default_id: "p1",
};

function msg(id: number, role: "user" | "assistant", content: string): ChatMessage {
  return {
    id,
    role,
    content,
    model: null,
    node: null,
    fallback_from: null,
    status: "complete",
    error: null,
    prompt_tokens: null,
    completion_tokens: null,
    first_token_ms: null,
    duration_ms: null,
    context_trimmed: 0,
    created_at: "2026-12-05T10:00:00Z",
  };
}

function setup({
  list = [VOICE],
  dialogue = true,
  isAdmin = false,
  asleep = null,
}: { list?: Conversation[]; dialogue?: boolean; isAdmin?: boolean; asleep?: string | null } = {}) {
  const link = new FakeVoiceLink();
  const mic = new FakeMicrophone();
  const mock = mockFetch({
    "GET /api/conversations?channel=voice": list,
    "GET /api/conversations/v1": { ...VOICE, messages: [msg(1, "user", "Was steht heute an?"), msg(2, "assistant", "Zwei Termine.")] },
    "GET /api/conversations/v2": { ...VOICE, id: "v2", title: "", messages: [] },
    "POST /api/conversations": { ...VOICE, id: "v2", title: "" },
    "GET /api/personas": PERSONAS,
    ...offersClipper,
    "GET /api/voice": { transcribe: !asleep, speak: !asleep, dialogue, asleep },
  });
  const api = new ApiClient({ token: "t", fetchImpl: mock.fetch });
  const deps = () => ({ link, mic, player: new FakePlayer() });
  const page = (shown: boolean) => (
    <ShownContext.Provider value={shown}>
      <VoiceDepsContext.Provider value={deps}>
        <VoicePage api={api} isAdmin={isAdmin} id={list.length ? "v1" : undefined} />
      </VoiceDepsContext.Provider>
    </ShownContext.Provider>
  );
  const { rerender } = render(page(true));
  return { mock, link, mic, hide: () => rerender(page(false)) };
}

async function talkKey(): Promise<HTMLButtonElement> {
  const key = (await screen.findByRole("button", { name: /Sprechen/ })) as HTMLButtonElement;
  await waitFor(() => expect(key.disabled).toBe(false));
  return key;
}

describe("Voice page (D127 V5)", () => {
  it("asks before it wakes a sleeping node, and starts the talk on the yes", async () => {
    const { link, mock } = setup({ list: [], asleep: "node-nvidia" });
    fireEvent.click(await talkKey());
    expect((await screen.findByRole("alertdialog")).textContent).toContain("node-nvidia schläft");
    expect(link.lives).toHaveLength(0);
    // "not now": nothing starts and no empty conversation is left behind
    fireEvent.click(screen.getByRole("button", { name: "Nicht jetzt" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(mock.calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.click(await talkKey());
    fireEvent.click(await screen.findByRole("button", { name: "Wecken und starten" }));
    await waitFor(() => expect(link.lives).toHaveLength(1));
    expect(link.lives.at(-1)?.opts.conversationId).toBe("v2");
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("takes the wake question back when another conversation is opened", async () => {
    const { link, mock } = setup({ list: [], asleep: "node-nvidia" });
    const made = () => mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations").length;
    fireEvent.click(await talkKey());
    await screen.findByRole("alertdialog");
    fireEvent.click(screen.getByRole("button", { name: "Neues Sprachgespräch" }));
    // a yes would still have made a conversation of its own next to the one that is open now
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(made()).toBe(1);
    fireEvent.click(await talkKey());
    fireEvent.click(await screen.findByRole("button", { name: "Wecken und starten" }));
    await waitFor(() => expect(link.lives).toHaveLength(1));
    expect(link.lives[0]!.opts.conversationId).toBe("v2");
    expect(made()).toBe(1);
  });

  it("gives the focus back to the key that asked, whatever the answer", async () => {
    const { link } = setup({ asleep: "node-nvidia" });
    fireEvent.click(await screen.findByRole("button", { name: /Abendplanung/ }));
    const key = await talkKey();
    for (const answer of ["Nicht jetzt", "Wecken und starten"]) {
      key.focus();
      fireEvent.click(key);
      const yes = await screen.findByRole("button", { name: "Wecken und starten" });
      expect(document.activeElement).toBe(yes);
      // the Enter that pressed the key is still down: it answers nothing
      expect(fireEvent.keyDown(yes, { key: "Enter", repeat: true })).toBe(false);
      fireEvent.click(screen.getByRole("button", { name: answer }));
      expect(document.activeElement).toBe(key);
    }
    await waitFor(() => expect(link.lives).toHaveLength(1));
  });

  it("Esc in the overlay answers the wake question with no, and hides the overlay only without one", async () => {
    const { link } = setup({ asleep: "node-nvidia" });
    const key = await talkKey();
    key.focus();
    const overlay = inOverlay();
    try {
      fireEvent.click(key);
      await screen.findByRole("alertdialog");
      act(() => overlay.esc());
      expect(screen.queryByRole("alertdialog")).toBeNull();
      expect(document.activeElement).toBe(key);
      expect(overlay.hidden()).toBe(0);
      act(() => overlay.esc());
      expect(overlay.hidden()).toBe(1);
      // the person went on elsewhere: the question does not hold the overlay back
      fireEvent.click(key);
      await screen.findByRole("alertdialog");
      key.focus();
      act(() => overlay.esc());
      expect(overlay.hidden()).toBe(2);
      expect(link.lives).toHaveLength(0);
    } finally {
      overlay.stop();
    }
  });

  it("asks anew when the key is pressed again: the old question can no longer be answered", async () => {
    const { link } = setup({ asleep: "node-nvidia" });
    const key = await talkKey();
    fireEvent.click(key);
    await screen.findByRole("alertdialog");
    fireEvent.click(key);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Nicht jetzt" }));
    await act(() => new Promise((done) => setTimeout(done, 20)));
    expect(link.lives).toHaveLength(0);
  });

  it("starts no talk when the page closes at the question or while its conversation is made", async () => {
    const { link, mic } = setup({ list: [], asleep: "node-nvidia" });
    fireEvent.click(await talkKey());
    fireEvent.click(await screen.findByRole("button", { name: "Wecken und starten" }));
    cleanup(); // the new conversation is on its way
    await act(() => new Promise((done) => setTimeout(done, 20)));
    expect(link.lives).toHaveLength(0);
    expect(mic.on).toBe(false);
  });

  it("starts no talk when the page closes before the hub said whether a node sleeps", async () => {
    const { link, mic } = setup();
    fireEvent.click(await talkKey());
    cleanup();
    await act(() => new Promise((done) => setTimeout(done, 20)));
    expect(link.lives).toHaveLength(0);
    expect(mic.on).toBe(false);
  });

  it("hangs up when its window is no longer shown: no microphone stays open out of sight (D152)", async () => {
    const { link, mic, hide } = setup();
    fireEvent.click(await talkKey());
    await waitFor(() => expect(mic.on).toBe(true));
    hide();
    expect(mic.on).toBe(false);
    expect(link.lives).toHaveLength(1);
  });

  it("lists the voice conversations only and shows the transcript with who said it", async () => {
    const { mock } = setup();
    expect(await screen.findByText("Zwei Termine.")).toBeTruthy();
    expect(screen.getByText("Was steht heute an?")).toBeTruthy();
    expect(mock.calls.some((c) => c.url === "/api/conversations?channel=voice")).toBe(true);
    expect(mock.calls.some((c) => c.url === "/api/conversations")).toBe(false);
    expect(screen.getAllByText("Mira").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Als Text öffnen" })).toBeTruthy();
  });

  it("asks the node to load the dialogue model as the page opens, and not without one", async () => {
    const { link } = setup();
    await talkKey();
    expect(link.warmed).toEqual([{ language: "de", conversationId: "v1" }]);
    expect(link.lives).toHaveLength(0);
    cleanup();
    const without = setup({ dialogue: false });
    await screen.findByText("Zwei Termine.");
    expect(without.link.warmed).toEqual([]);
  });

  it("the Talk key makes a voice conversation with the chosen persona and talks in it at once", async () => {
    const { mock, link } = setup({ list: [] });
    const key = await talkKey();
    await screen.findByRole("option", { name: "Mira" });
    fireEvent.click(key);
    await waitFor(() => expect(link.lives).toHaveLength(1));
    expect(mock.calls.find((c) => c.method === "POST" && c.url === "/api/conversations")?.body).toEqual({
      channel: "voice",
      persona_ref: "p1",
    });
    expect(link.lives[0]!.opts.conversationId).toBe("v2");
    expect(await screen.findByRole("button", { name: /Beenden/ })).toBeTruthy();
  });

  it("a second tap while the conversation is made starts no second one", async () => {
    const { mock, link } = setup({ list: [] });
    const key = await talkKey();
    await screen.findByRole("option", { name: "Mira" });
    fireEvent.click(key);
    fireEvent.click(key);
    await waitFor(() => expect(link.lives).toHaveLength(1));
    await screen.findByRole("button", { name: /Beenden/ });
    expect(mock.calls.filter((c) => c.method === "POST" && c.url === "/api/conversations")).toHaveLength(1);
    expect(link.lives).toHaveLength(1);
  });

  it("says who is speaking", async () => {
    const { link, mic } = setup();
    fireEvent.click(await talkKey());
    await waitFor(() => expect(link.lives).toHaveLength(1));
    expect(await screen.findByText("Hört zu")).toBeTruthy();
    act(() => mic.speak());
    expect(await screen.findByText("Du sprichst")).toBeTruthy();
  });

  it("shows Clipper, who does what happens in the talk", async () => {
    const { link, mic } = setup();
    const figure = async () => (await screen.findByRole("figure", { hidden: true })).className;
    expect(await figure()).toBe("clipper clip-idle");
    fireEvent.click(await talkKey());
    await waitFor(async () => expect(await figure()).toBe("clipper clip-idle clip-voice-listening"));
    act(() => mic.speak());
    expect(await figure()).toBe("clipper clip-idle clip-voice-hearing");
    // done speaking and no answer yet: he thinks
    await waitFor(async () => expect(await figure()).toBe("clipper clip-thinking"), { timeout: DONE_SPEAKING_MS + 1500 });
    act(() => link.lives[0]!.handlers.onAudio(testWav(400, 0.3), "Ja.", 0));
    // a frame sounds a moment after it came (PLAY_LEAD_S)
    await waitFor(async () => expect(await figure()).toBe("clipper clip-idle clip-voice-speaking"));
    act(() => link.lives[0]!.handlers.onAgent?.({ firstWordMs: 900, filler: true, card: false, background: "moved" }));
    await waitFor(async () => expect(await figure()).toBe("clipper clip-working"), { timeout: 2000 });
  });

  it("shows the dialogue's diagnostics to an admin only", async () => {
    const admin = setup({ isAdmin: true });
    fireEvent.click(await talkKey());
    await waitFor(() => expect(admin.link.lives).toHaveLength(1));
    act(() => admin.link.diag({ event: "utterance", dialogue: "ab12cd34", n: 1, route: "agent", held_ms: 420 }));
    await waitFor(() => expect(document.querySelector(".voice-diag")?.textContent).toBe("utterance  n=1  route=agent  held_ms=420"));
  });

  it("has no details for a person who is not an admin, and says when no machine holds live talks", async () => {
    setup({ dialogue: false });
    expect(await screen.findByText(/Gerade hält kein Node Live-Gespräche/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Sprechen/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText(/Details des Live-Gesprächs/)).toBeNull();
  });

  it("does not ask to press Talk in an empty list while Talk cannot start", async () => {
    setup({ list: [], dialogue: false });
    expect(await screen.findByText("Noch kein Sprachgespräch.")).toBeTruthy();
    expect(screen.queryByText(/Drück Sprechen, um eins zu beginnen/)).toBeNull();
  });

  it("asks to press Talk in an empty list once Talk can start", async () => {
    setup({ list: [] });
    expect(await screen.findByText("Noch kein Sprachgespräch. Drück Sprechen, um eins zu beginnen.")).toBeTruthy();
  });

  it("keeps the transcript's end in view when the admin's details open, unless the person scrolled up", async () => {
    setup({ isAdmin: true });
    await screen.findByText("Zwei Termine.");
    const log = screen.getByRole("log");
    // jsdom has no layout: a transcript of 1000 px in a box of 200 px
    let top = 800;
    Object.defineProperty(log, "scrollHeight", { configurable: true, get: () => 1000 });
    Object.defineProperty(log, "clientHeight", { configurable: true, get: () => 200 });
    Object.defineProperty(log, "scrollTop", { configurable: true, get: () => top, set: (v: number) => { top = v; } });
    const details = document.querySelector(".voice-details") as HTMLDetailsElement;
    // at the end: the details open and take room, the transcript follows to its end
    top = 790;
    fireEvent.scroll(log);
    top = 600; // what the browser does when the box shrinks: the same top, the end below
    fireEvent(details, new Event("toggle"));
    expect(top).toBe(1000);
    // scrolled up to read: left where it is
    top = 100;
    fireEvent.scroll(log);
    fireEvent(details, new Event("toggle"));
    expect(top).toBe(100);
  });
});
