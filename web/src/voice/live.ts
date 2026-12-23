/**
 * Live mode (D127, issue #251): a spoken conversation. The microphone streams for as long as live
 * mode is on and the answer plays as it comes; the person can speak into it, and the hub then says
 * whether it pauses, goes on or stops. Push to talk stays next to it.
 *
 * The microphone hears the loudspeakers too (the browser's echo cancellation helps, headphones are
 * better), so the page shows a headphones hint while it is on. The hub writes the transcript into
 * the conversation; nothing here sends a message, and nothing spoken confirms a card (D15, D83).
 */

import { SPEECH_RATE, type Microphone, type Player } from "./audio";
import { Speakers, type Speaker } from "./level";
import { VoiceError, type AgentAnswer, type DiagEvent, type LiveCall, type PlaybackAction, type VoiceLink } from "./link";

export type LiveState = "off" | "connecting" | "on";

/** What went wrong, as an i18n key under `voice.problem`. */
export type LiveProblem = "micDenied" | "noNode" | "busy" | "gpuMissing" | "connection" | "failed";

export interface LiveSnapshot {
  state: LiveState;
  problem: LiveProblem | null;
  /** how the text agent's last answer went (#253), while live mode is on */
  agent: AgentAnswer | null;
  /** who speaks now (V5): the person, the assistant, both, or nobody */
  speaker: Speaker;
  /** the person has finished speaking and nothing came back yet (the figure thinks then) */
  asked: boolean;
  /** the newest diagnostics of this dialogue, oldest first (an admin's client only, #438) */
  diag: readonly DiagEvent[];
}

/** A pause this long after the person's last word means they are done, not between two words. */
export const DONE_SPEAKING_MS = 500;
/** No answer after this long: what was heard asked for none. */
export const NO_ANSWER_MS = 15_000;
/** The hub says that it heard a line before the question and its answer are stored: the page looks
 *  again this much later, so that it follows the answer while it is written. */
export const LOOK_AGAIN_MS = [700, 2500] as const;

/** How many diagnostics events the page keeps. */
export const DIAG_KEPT = 30;

interface LiveDeps {
  link: VoiceLink;
  mic: Microphone;
  player: Player;
}

export interface LiveTarget {
  conversationId?: string;
  incognito?: boolean;
  language?: string;
}

const PROBLEMS: Record<string, LiveProblem> = {
  no_voice_node: "noNode",
  not_allowed: "noNode",
  not_implemented: "noNode",
  node_offline: "noNode",
  busy: "busy",
  gpu_missing: "gpuMissing",
  closed: "connection",
  unauthorized: "connection",
};

function problemOf(err: unknown): LiveProblem {
  if (err instanceof VoiceError) return PROBLEMS[err.code] ?? "failed";
  if (err instanceof DOMException && ["NotAllowedError", "SecurityError", "NotFoundError"].includes(err.name)) {
    return "micDenied";
  }
  return "failed";
}

export class LiveTalk {
  private snapshot: LiveSnapshot = { state: "off", problem: null, agent: null, speaker: null, asked: false, diag: [] };
  private listeners = new Set<() => void>();
  private call: LiveCall | null = null;
  /** the dialogue the person hung up: it may still answer, but the microphone stays off */
  private hungUp: LiveCall | null = null;
  private readonly speakers: Speakers;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private askTimer: ReturnType<typeof setTimeout> | null = null;
  private lookTimers: ReturnType<typeof setTimeout>[] = [];
  private disposed = false;

  constructor(
    private readonly deps: LiveDeps,
    private target: LiveTarget,
    /** the conversation has something new, or will in a moment (the page shows it again) */
    private readonly onSaid: () => void = () => undefined,
    private readonly now: () => number = () => Date.now(),
  ) {
    this.speakers = new Speakers(now);
  }

  get state(): LiveSnapshot {
    return this.snapshot;
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private set(next: Partial<LiveSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...next };
    this.listeners.forEach((l) => l());
  }

  /** Says who speaks now, and looks again when that can change by itself. */
  private follow(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    const speaker = this.call ? this.speakers.speaker : null;
    const before = this.snapshot.speaker;
    if (speaker !== before) {
      this.answered({ speaker });
      if (speaker === null && before === "you") this.wait();
    }
    const until = this.call ? this.speakers.until : null;
    if (until !== null) this.timer = setTimeout(() => this.follow(), Math.max(0, until - this.now()) + 1);
  }

  /** Something came back, or somebody speaks: nobody waits for an answer now. */
  private answered(next: Partial<LiveSnapshot>): void {
    if (this.askTimer !== null) clearTimeout(this.askTimer);
    this.askTimer = null;
    this.set({ ...next, asked: false });
  }

  private wait(): void {
    this.askTimer = setTimeout(() => {
      this.set({ asked: true });
      this.askTimer = setTimeout(() => this.answered({}), NO_ANSWER_MS);
    }, DONE_SPEAKING_MS);
  }

  private lookAgain(): void {
    this.lookTimers.forEach(clearTimeout);
    this.lookTimers = LOOK_AGAIN_MS.map((ms) => setTimeout(() => this.onSaid(), ms));
  }

  retarget(target: LiveTarget): void {
    this.target = target; // a running dialogue stays with the conversation it began in
  }

  /** Have the node load the dialogue model now, so the first talk does not wait for it (D127
   *  speed plan: the Voice page opened). An incognito page asks for nothing. */
  warm(): void {
    if (this.target.incognito) return;
    this.deps.link.warm({ language: this.target.language, conversationId: this.target.conversationId });
  }

  /** Switch live mode on, or off again. */
  toggle(): void {
    if (this.snapshot.state === "off") this.start();
    else this.stop();
  }

  start(): void {
    if (this.call || this.disposed) return; // a start that was still prepared as the page closed
    this.speakers.silenced();
    this.deps.player.takeStats?.(); // the player's diagnostics count this dialogue only
    this.set({ state: "connecting", problem: null, agent: null, speaker: null, asked: false, diag: [] });
    const call = this.deps.link.live(
      {
        rate: SPEECH_RATE,
        language: this.target.language,
        conversationId: this.target.conversationId,
        incognito: this.target.incognito,
      },
      {
        onReady: () => void this.listen(call),
        onAudio: (wav) => {
          if (this.call === call) {
            this.speakers.played(wav);
            this.follow();
          }
          void this.deps.player.play(wav);
        },
        onSaid: () => {
          if (this.disposed) return; // a line on its way when the page closed
          this.onSaid();
          this.lookAgain();
        },
        onAgent: (answer) => {
          if (this.disposed) return;
          this.onSaid(); // the answer is stored now, also one that was not followed
          if (this.call === call) this.answered({ agent: answer });
        },
        onPlayback: (action) => {
          if (this.call === call) this.playback(action);
        },
        onDiag: (event) => {
          if (this.call === call) this.set({ diag: [...this.snapshot.diag, event].slice(-DIAG_KEPT) });
        },
        onEnded: (err) => this.ended(call, err),
      },
    );
    this.call = call;
  }

  /** The person speaks into the answer: the hub holds it, lets it go on or drops it. */
  private playback(action: PlaybackAction): void {
    if (action === "resume") {
      this.deps.player.resume();
      this.speakers.resumed();
    } else if (action === "pause") {
      this.deps.player.pause();
      this.speakers.paused();
    } else {
      this.deps.player.stop();
      this.speakers.silenced();
    }
    this.follow();
  }

  private async listen(call: LiveCall): Promise<void> {
    // hung up while the hub still woke the node: its "ready" may have been on its way already
    if (this.call !== call || this.hungUp === call) return;
    try {
      await this.deps.mic.start((pcm) => {
        call.send(pcm);
        if (this.call !== call) return;
        this.speakers.heard(pcm);
        this.follow();
      });
    } catch (err) {
      call.cancel();
      // hung up while the browser still asked for the microphone: that is no fault of it
      this.ended(call, this.hungUp === call ? null : err);
      return;
    }
    if (this.call === call) this.set({ state: "on" });
  }

  /** Hang up: the model still answers what it heard, then it ends. */
  stop(): void {
    const call = this.call;
    if (!call) return;
    this.hungUp = call;
    this.deps.mic.stop();
    call.end();
  }

  private ended(call: LiveCall, err: unknown): void {
    if (this.call !== call) return;
    this.call = null;
    this.deps.mic.stop();
    this.deps.player.resume(); // the connection may have dropped while it was held
    this.speakers.silenced();
    this.follow();
    // the diagnostics stay readable after the dialogue ended; the next one starts them afresh. An
    // admin (who got the hub's) also sees how the frames played here: gaps the hub's frame stats
    // do not explain are the network's or the player's
    const stats = this.deps.player.takeStats?.();
    const diag =
      stats && this.snapshot.diag.length > 0
        ? [
            ...this.snapshot.diag,
            { event: "player", frames: stats.frames, underruns: stats.underruns, gap_max_ms: stats.gapMaxMs },
          ].slice(-DIAG_KEPT)
        : this.snapshot.diag;
    this.answered({ state: "off", problem: err ? problemOf(err) : null, agent: null, speaker: null, diag });
  }

  dispose(): void {
    const call = this.call;
    this.call = null;
    this.disposed = true;
    this.lookTimers.forEach(clearTimeout);
    this.lookTimers = [];
    this.deps.mic.stop();
    this.deps.player.stop();
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    if (this.askTimer !== null) clearTimeout(this.askTimer);
    this.askTimer = null;
    call?.cancel();
  }
}
