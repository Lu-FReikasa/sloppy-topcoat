import { describe, expect, it } from "vitest";
import { VoiceError, WsVoiceLink, type SocketLike } from "./link";

class FakeSocket implements SocketLike {
  binaryType: BinaryType = "blob";
  readyState = 0;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  sent: (string | ArrayBuffer)[] = [];
  constructor(readonly url: string) {}
  send(data: string | ArrayBuffer) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
  }
  // the hub's side
  opened() {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }
  hub(message: object | ArrayBuffer) {
    const data = message instanceof ArrayBuffer ? message : JSON.stringify(message);
    this.onmessage?.(new MessageEvent("message", { data }));
  }
  json() {
    return this.sent.filter((f) => typeof f === "string").map((f) => JSON.parse(f as string));
  }
}

function linked() {
  const sockets: FakeSocket[] = [];
  const link = new WsVoiceLink("wss://hub.example.lan/api/voice/ws", "tok", (url) => {
    const s = new FakeSocket(url);
    sockets.push(s);
    return s;
  });
  return { link, sockets };
}

describe("WsVoiceLink", () => {
  it("signs in with the first frame and holds the rest until the hub is ready", async () => {
    const { link, sockets } = linked();
    const rec = link.listen({ rate: 16000, language: "de" });
    rec.send(new ArrayBuffer(8));
    const s = sockets[0]!;
    expect(s.binaryType).toBe("arraybuffer");
    s.opened();
    expect(s.json()).toEqual([{ type: "auth", token: "tok" }]);
    s.hub({ type: "ready", transcribe: true, speak: true });
    expect(s.json()[1]).toEqual({ type: "listen", id: rec.id, rate: 16000, language: "de", incognito: false });
    expect(s.sent[2]).toBeInstanceOf(ArrayBuffer);
    const text = rec.end();
    expect(s.json().at(-1)).toEqual({ type: "end", id: rec.id });
    s.hub({ type: "transcript", id: rec.id, text: "hallo", language: "de" });
    await expect(text).resolves.toEqual({ text: "hallo", language: "de" });
  });

  it("gives each WAV to its speech in order and settles when it is spoken", async () => {
    const { link, sockets } = linked();
    const got: [number, number][] = [];
    const speech = link.speak("Eins. Zwei.", { conversationId: "c1" }, (wav, seq) => got.push([seq, wav.byteLength]));
    const s = sockets[0]!;
    s.opened();
    s.hub({ type: "ready", transcribe: true, speak: true });
    expect(s.json()[1]).toMatchObject({ type: "speak", text: "Eins. Zwei.", conversation_id: "c1" });
    s.hub({ type: "audio", id: speech.id, seq: 0, format: "wav", bytes: 3 });
    s.hub(new ArrayBuffer(3));
    s.hub({ type: "audio", id: speech.id, seq: 1, format: "wav", bytes: 5 });
    s.hub(new ArrayBuffer(5));
    s.hub({ type: "spoken", id: speech.id });
    await speech.done;
    expect(got).toEqual([
      [0, 3],
      [1, 5],
    ]);
  });

  it("fails what waits with the hub's error, and everything when the socket closes", async () => {
    const { link, sockets } = linked();
    const rec = link.listen({ rate: 16000 });
    const text = rec.end();
    const speech = link.speak("Hallo.", {}, () => undefined);
    const s = sockets[0]!;
    s.opened();
    s.hub({ type: "ready", transcribe: true, speak: true });
    s.hub({ type: "error", id: rec.id, code: "too_long", message: "too long" });
    await expect(text).rejects.toMatchObject({ code: "too_long" });
    s.onclose?.(new CloseEvent("close", { code: 4401 }));
    await expect(speech.done).rejects.toBeInstanceOf(VoiceError);
    await expect(speech.done).rejects.toMatchObject({ code: "unauthorized" });
    // the next request opens a new socket
    link.speak("Noch einmal.", {}, () => undefined);
    expect(sockets).toHaveLength(2);
  });

  it("cancel without an id stops everything on the hub", () => {
    const { link, sockets } = linked();
    link.speak("Hallo.", {}, () => undefined);
    link.cancelAll();
    const s = sockets[0]!;
    s.opened();
    s.hub({ type: "ready", transcribe: true, speak: true });
    expect(s.json().at(-1)).toEqual({ type: "cancel" });
  });
  it("runs a live dialogue: frames with their WAV, lines of the transcript, the end with why", () => {
    const { link, sockets } = linked();
    const seen: string[] = [];
    const call = link.live(
      { rate: 16000, language: "de", conversationId: "c1" },
      {
        onReady: () => seen.push("ready"),
        onAudio: (wav, text, seq) => seen.push(`audio ${seq} ${text} ${wav.byteLength}`),
        onSaid: (who, text) => seen.push(`${who}: ${text}`),
        onEnded: (err) => seen.push(`ended ${err?.code ?? "ok"}`),
      },
    );
    const s = sockets[0]!;
    s.opened();
    s.hub({ type: "ready", transcribe: true, speak: true, dialogue: true });
    expect(s.json()[1]).toEqual({
      type: "live",
      id: call.id,
      rate: 16000,
      language: "de",
      conversation_id: "c1",
      incognito: false,
    });
    s.hub({ type: "live_ready", id: call.id, rate: 16000 });
    call.send(new ArrayBuffer(4));
    expect(s.sent.at(-1)).toBeInstanceOf(ArrayBuffer);
    s.hub({ type: "live_audio", id: call.id, seq: 0, format: "wav", text: "Hallo", bytes: 6 });
    s.hub(new ArrayBuffer(6));
    s.hub({ type: "said", id: call.id, who: "person", text: "wie spät" });
    call.end();
    expect(s.json().at(-1)).toEqual({ type: "live_end", id: call.id });
    call.send(new ArrayBuffer(4)); // after hanging up nothing more goes up
    expect(s.sent.at(-1)).not.toBeInstanceOf(ArrayBuffer);
    s.hub({ type: "live_ended", id: call.id, frames: 1, error: { code: "busy", message: "gaming" } });
    expect(seen).toEqual(["ready", "audio 0 Hallo 6", "person: wie spät", "ended busy"]);
  });
  it("plays the agent's spoken answer through the dialogue and says how it went (#253)", () => {
    const { link, sockets } = linked();
    const seen: string[] = [];
    const call = link.live(
      { rate: 16000 },
      {
        onReady: () => undefined,
        onAudio: (wav, text, seq) => seen.push(`audio ${seq} ${text} ${wav.byteLength}`),
        onAgent: (a) => seen.push(`agent ${a.firstWordMs} ${a.filler} ${a.card} ${a.background}`),
        onEnded: () => undefined,
      },
    );
    const s = sockets[0]!;
    s.opened();
    s.hub({ type: "ready", transcribe: true, speak: true, dialogue: true });
    s.hub({ type: "live_ready", id: call.id, rate: 16000 });
    s.hub({ type: "agent_audio", id: call.id, seq: 0, format: "wav", text: "Drei Aufgaben.", bytes: 8 });
    s.hub(new ArrayBuffer(8));
    s.hub({ type: "agent_answer", id: call.id, first_word_ms: 1200, filler: false, card: true });
    s.hub({ type: "agent_answer", id: call.id, first_word_ms: null, filler: false, background: "moved" });
    expect(seen).toEqual([
      "audio 0 Drei Aufgaben. 8",
      "agent 1200 false true undefined",
      "agent null false false moved",
    ]);
  });

  it("hands the dialogue's diagnostics to its handler without the socket's fields (#438)", () => {
    const { link, sockets } = linked();
    const seen: unknown[] = [];
    const call = link.live(
      { rate: 16000 },
      { onReady: () => undefined, onAudio: () => undefined, onDiag: (e) => seen.push(e), onEnded: () => undefined },
    );
    const s = sockets[0]!;
    s.opened();
    s.hub({ type: "ready", transcribe: true, speak: true, dialogue: true });
    s.hub({ type: "diag", id: call.id, event: "utterance", n: 1, route: "agent", held_ms: 420 });
    s.hub({ type: "diag", id: "someone-else", event: "end" });
    expect(seen).toEqual([{ event: "utterance", n: 1, route: "agent", held_ms: 420 }]);
  });
});
