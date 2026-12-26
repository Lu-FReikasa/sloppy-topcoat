/**
 * The voice link to the hub (D127, docs/HUB-API.md "Voice"): one WebSocket over the person's TLS
 * connection. Audio goes up in chunks while the key is held, the transcript comes back; answer text
 * goes up sentence by sentence, one WAV per sentence comes back. Built for streaming (#60): the
 * recording is sent while it is made, speech is asked for while the answer is still written, and
 * everything can be cancelled at once (barge-in).
 */

import { SESSION } from "../auth";

export interface Transcript {
  text: string;
  language: string;
}

export class VoiceError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/** One recording: chunks go up while the key is held, `end` asks for its text. */
export interface Recording {
  readonly id: string;
  send(chunk: ArrayBuffer): void;
  end(): Promise<Transcript>;
  cancel(): void;
}

/** One text being spoken: `onAudio` gets each sentence's WAV in order; `done` settles at the end
 *  (or when it was cancelled). */
export interface Speech {
  readonly id: string;
  readonly done: Promise<void>;
  cancel(): void;
}

export interface SpeakOptions {
  /** This voice, whatever the persona says ("" = the node's own): to hear a voice before choosing. */
  voice?: string;
  conversationId?: string;
  incognito?: boolean;
}

/** What a live dialogue (#251) tells the page: the model listens, a frame of its voice (a short
 *  WAV, with the text it began to say), a line of the transcript, the end (with why, if it failed). */
export interface LiveHandlers {
  onReady: () => void;
  onAudio: (wav: ArrayBuffer, text: string, seq: number) => void;
  onSaid?: (who: "person" | "assistant", text: string) => void;
  /** The text agent answered an utterance (#253); its spoken pieces came through `onAudio`. */
  onAgent?: (answer: AgentAnswer) => void;
  /** One event of the dialogue's diagnostics (#438); the hub sends them to an admin only. */
  onPlayback?: (action: PlaybackAction) => void;
  onDiag?: (event: DiagEvent) => void;
  onEnded: (error: VoiceError | null) => void;
}

/** What the hub reports of a live dialogue (docs/HUB-API.md, `diag`): `start`, one `utterance`
 *  per cut (its route and timings) and `end`. Never any spoken text. */
export interface DiagEvent {
  event: string;
  [field: string]: unknown;
}

/** How the agent's answer to one utterance went: the time from the end of the utterance to its
 *  first spoken word, whether a filler was spoken, whether a card waits for a click. */
export interface AgentAnswer {
  firstWordMs: number | null;
  filler: boolean;
  card: boolean;
  error?: string;
  /** "moved": the answer goes on in the background; "done": it was announced later (D127) */
  background?: "moved" | "done";
}

/** What the hub wants of the loudspeaker while the person speaks into an answer (D127). */
export type PlaybackAction = "pause" | "resume" | "stop";

export interface LiveOptions {
  rate: number;
  language?: string;
  conversationId?: string;
  incognito?: boolean;
}

/** One live dialogue: microphone chunks go up as they come; `end` hangs up (the model answers what
 *  it heard), `cancel` stops at once. */
export interface LiveCall {
  readonly id: string;
  send(chunk: ArrayBuffer): void;
  end(): void;
  cancel(): void;
}

export interface VoiceLink {
  /** A live dialogue with the node's full-duplex speech model (#251). */
  live(opts: LiveOptions, handlers: LiveHandlers): LiveCall;
  listen(opts: { rate: number; language?: string; incognito?: boolean }): Recording;
  speak(text: string, opts: SpeakOptions, onAudio: (wav: ArrayBuffer, seq: number) => void): Speech;
  /** Stop every recording and everything that waits to be spoken (the person speaks again). */
  cancelAll(): void;
  /** Ask the dialogue node to load its model ahead of a talk (the Voice page opened); no answer. */
  warm(opts: { language?: string; conversationId?: string }): void;
  close(): void;
}

/** What the link needs of a WebSocket (a fake in tests). */
export interface SocketLike {
  binaryType: BinaryType;
  readonly readyState: number;
  onopen: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  send(data: string | ArrayBuffer): void;
  close(code?: number, reason?: string): void;
}

type SocketFactory = (url: string) => SocketLike;

interface Waiting {
  resolve: (t: Transcript) => void;
  reject: (e: VoiceError) => void;
}

interface Speaking {
  onAudio: (wav: ArrayBuffer, seq: number) => void;
  resolve: () => void;
  reject: (e: VoiceError) => void;
}

type HubMessage =
  | { type: "ready"; transcribe: boolean; speak: boolean; dialogue?: boolean }
  | { type: "live_ready"; id: string; rate: number }
  | { type: "live_audio"; id: string; seq: number; text: string; bytes: number }
  | { type: "said"; id: string; who: "person" | "assistant"; text: string }
  | { type: "agent_audio"; id: string; seq: number; text: string; bytes: number }
  | {
      type: "agent_answer";
      id: string;
      first_word_ms: number | null;
      filler: boolean;
      card?: boolean;
      error?: string;
      background?: "moved" | "done";
    }
  | { type: "playback"; id: string; action: PlaybackAction }
  | { type: "live_ended"; id: string; frames: number; error?: { code: string; message: string } }
  | ({ type: "diag"; id: string } & DiagEvent)
  | { type: "transcript"; id: string; text: string; language: string }
  | { type: "audio"; id: string; seq: number; format: string; bytes: number }
  | { type: "spoken"; id: string }
  | { type: "cancelled"; id: string }
  | { type: "error"; id: string | null; code: string; message: string }
  | { type: "pong" };

/** The hub's close code for a missing or wrong token; a normal close. */
const CLOSE_UNAUTHORIZED = 4401;
const CLOSE_NORMAL = 1000;

let counter = 0;
const nextId = (kind: string) => `${kind}${++counter}`;

export class WsVoiceLink implements VoiceLink {
  private socket: SocketLike | null = null;
  private ready = false;
  private outbox: (string | ArrayBuffer)[] = [];
  private transcripts = new Map<string, Waiting>();
  private speeches = new Map<string, Speaking>();
  private lives = new Map<string, LiveHandlers>();
  /** the audio message whose WAV is the next binary frame (of a speech or of a live dialogue) */
  private expecting: { id: string; seq: number; text?: string } | null = null;

  constructor(
    private readonly url: string,
    private readonly token: string,
    private readonly open: SocketFactory = (u) => new WebSocket(u),
  ) {}

  private connect(): void {
    if (this.socket) return;
    const ws = this.open(this.url);
    ws.binaryType = "arraybuffer";
    this.socket = ws;
    this.ready = false;
    // a sign-in session's cookie came with the upgrade (D130): then there is no sign-in frame
    ws.onopen = () => {
      if (this.token !== SESSION) ws.send(JSON.stringify({ type: "auth", token: this.token }));
    };
    ws.onmessage = (ev) => this.receive(ev.data);
    ws.onerror = () => undefined; // onclose follows and says what is lost
    ws.onclose = (ev) => {
      if (this.socket !== ws) return;
      this.socket = null;
      this.ready = false;
      this.outbox = [];
      this.expecting = null;
      const err =
        ev.code === CLOSE_UNAUTHORIZED
          ? new VoiceError("unauthorized", "the hub did not accept the sign-in")
          : new VoiceError("closed", "the connection to the hub ended");
      this.transcripts.forEach((w) => w.reject(err));
      this.speeches.forEach((s) => s.reject(err));
      this.lives.forEach((l) => l.onEnded(err));
      this.transcripts.clear();
      this.speeches.clear();
      this.lives.clear();
    };
  }

  private post(message: object | ArrayBuffer): void {
    this.connect();
    const frame = message instanceof ArrayBuffer ? message : JSON.stringify(message);
    if (this.ready && this.socket) this.socket.send(frame);
    else this.outbox.push(frame);
  }

  private receive(data: unknown): void {
    if (data instanceof ArrayBuffer) {
      const at = this.expecting;
      this.expecting = null;
      if (!at) return;
      const live = this.lives.get(at.id);
      if (live) live.onAudio(data, at.text ?? "", at.seq);
      else this.speeches.get(at.id)?.onAudio(data, at.seq);
      return;
    }
    let msg: HubMessage;
    try {
      msg = JSON.parse(String(data)) as HubMessage;
    } catch {
      return;
    }
    this.handlers[msg.type]?.(msg as never);
  }

  /** What each message of the hub does here. */
  private readonly handlers: { [K in HubMessage["type"]]?: (m: Extract<HubMessage, { type: K }>) => void } = {
    ready: () => {
      this.ready = true;
      const queued = this.outbox;
      this.outbox = [];
      queued.forEach((frame) => this.socket?.send(frame));
    },
    transcript: (m) => {
      const w = this.transcripts.get(m.id);
      this.transcripts.delete(m.id);
      w?.resolve({ text: m.text, language: m.language });
    },
    audio: (m) => {
      this.expecting = { id: m.id, seq: m.seq };
    },
    spoken: (m) => this.settle(m.id),
    live_ready: (m) => this.lives.get(m.id)?.onReady(),
    live_audio: (m) => {
      if (m.bytes > 0) this.expecting = { id: m.id, seq: m.seq, text: m.text };
    },
    said: (m) => this.lives.get(m.id)?.onSaid?.(m.who, m.text),
    agent_audio: (m) => {
      if (m.bytes > 0) this.expecting = { id: m.id, seq: m.seq, text: m.text };
    },
    agent_answer: (m) =>
      this.lives.get(m.id)?.onAgent?.({
        firstWordMs: m.first_word_ms,
        filler: m.filler,
        card: m.card === true,
        ...(m.error ? { error: m.error } : {}),
        ...(m.background ? { background: m.background } : {}),
      }),
    playback: (m) => this.lives.get(m.id)?.onPlayback?.(m.action),
    diag: (m) => {
      const { type: _type, id, ...event } = m;
      this.lives.get(id)?.onDiag?.(event as DiagEvent);
    },
    live_ended: (m) => {
      const live = this.lives.get(m.id);
      this.lives.delete(m.id);
      live?.onEnded(m.error ? new VoiceError(m.error.code, m.error.message) : null);
    },
    cancelled: (m) => this.settle(m.id),
    error: (m) => {
      if (!m.id) return;
      const err = new VoiceError(m.code, m.message);
      this.transcripts.get(m.id)?.reject(err);
      this.transcripts.delete(m.id);
      this.speeches.get(m.id)?.reject(err);
      this.speeches.delete(m.id);
      const live = this.lives.get(m.id);
      this.lives.delete(m.id);
      live?.onEnded(err);
    },
  };

  /** A speech that ended (spoken or cancelled), or a recording that was cancelled. */
  private settle(id: string): void {
    const s = this.speeches.get(id);
    this.speeches.delete(id);
    s?.resolve();
    const w = this.transcripts.get(id);
    this.transcripts.delete(id);
    w?.reject(new VoiceError("cancelled", "the recording was cancelled"));
  }

  listen(opts: { rate: number; language?: string; incognito?: boolean }): Recording {
    const id = nextId("u");
    this.post({
      type: "listen",
      id,
      rate: opts.rate,
      language: opts.language ?? "auto",
      incognito: opts.incognito === true,
    });
    let ended = false;
    return {
      id,
      send: (chunk) => {
        if (!ended) this.post(chunk);
      },
      end: () => {
        ended = true;
        return new Promise<Transcript>((resolve, reject) => {
          this.transcripts.set(id, { resolve, reject });
          this.post({ type: "end", id });
        });
      },
      cancel: () => {
        ended = true;
        this.post({ type: "cancel", id });
      },
    };
  }

  live(opts: LiveOptions, handlers: LiveHandlers): LiveCall {
    const id = nextId("l");
    this.lives.set(id, handlers);
    this.post({
      type: "live",
      id,
      rate: opts.rate,
      language: opts.language ?? "de",
      ...(opts.conversationId ? { conversation_id: opts.conversationId } : {}),
      incognito: opts.incognito === true,
    });
    let over = false;
    return {
      id,
      send: (chunk) => {
        if (!over) this.post(chunk);
      },
      end: () => {
        if (over) return;
        over = true;
        this.post({ type: "live_end", id });
      },
      cancel: () => {
        if (over && !this.lives.has(id)) return;
        over = true;
        this.post({ type: "cancel", id });
      },
    };
  }

  speak(text: string, opts: SpeakOptions, onAudio: (wav: ArrayBuffer, seq: number) => void): Speech {
    const id = nextId("s");
    const done = new Promise<void>((resolve, reject) => {
      this.speeches.set(id, { onAudio, resolve, reject });
    });
    this.post({
      type: "speak",
      id,
      text,
      ...(opts.conversationId ? { conversation_id: opts.conversationId } : {}),
      ...(opts.voice !== undefined ? { voice: opts.voice } : {}),
      incognito: opts.incognito === true,
    });
    return { id, done, cancel: () => this.post({ type: "cancel", id }) };
  }

  cancelAll(): void {
    if (!this.socket) return;
    this.post({ type: "cancel" });
  }

  warm(opts: { language?: string; conversationId?: string }): void {
    this.post({
      type: "warm",
      language: opts.language ?? "de",
      ...(opts.conversationId ? { conversation_id: opts.conversationId } : {}),
    });
  }

  close(): void {
    const ws = this.socket;
    if (!ws) return;
    ws.close(CLOSE_NORMAL, "done");
    ws.onclose?.(new CloseEvent("close", { code: CLOSE_NORMAL }));
  }
}
