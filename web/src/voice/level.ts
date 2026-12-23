/**
 * Who is speaking in a live dialogue (D127 "One conversation", V5): the person while the
 * microphone hears more than room noise, the assistant while one of its loud frames plays. Both
 * at once is allowed (full duplex). Levels only: nothing of the audio is kept.
 *
 * UNVERIFIED on real hardware: the threshold suits a headset; a room microphone that hears the
 * loudspeakers will count the assistant as the person too (the headphones hint says why).
 */
import { PLAY_LEAD_S } from "./audio";

/** RMS (0..1) above which a piece of audio counts as speech: about -34 dBFS. */
const SPEECH_LEVEL = 0.02;
/** The person still counts as speaking this long after the last loud chunk (gaps between words). */
export const YOU_HANGOVER_MS = 350;
const WAV_HEADER = 44;
const PCM_MAX = 0x8000;

/** The RMS level (0..1) of 16-bit little-endian PCM, from byte `offset` on. */
export function pcmLevel(pcm: ArrayBuffer, offset = 0): number {
  const n = Math.floor((pcm.byteLength - offset) / 2);
  if (n <= 0) return 0;
  const view = new DataView(pcm, offset, n * 2);
  let sum = 0;
  for (let i = 0; i < n; i++) {
    const v = view.getInt16(i * 2, true) / PCM_MAX;
    sum += v * v;
  }
  return Math.sqrt(sum / n);
}

/** Length and level of a mono 16-bit WAV as the hub sends it; null for anything else. */
export function wavInfo(wav: ArrayBuffer): { ms: number; level: number } | null {
  if (wav.byteLength <= WAV_HEADER) return null;
  const view = new DataView(wav);
  const rate = view.getUint32(24, true);
  const channels = view.getUint16(22, true);
  if (rate <= 0 || channels <= 0) return null;
  const samples = (wav.byteLength - WAV_HEADER) / 2 / channels;
  return { ms: (samples / rate) * 1000, level: pcmLevel(wav, WAV_HEADER) };
}

/** A mono 16-bit WAV of `ms` at `level` (a square wave): for tests and the fake hub. */
export function testWav(ms: number, level: number, rate = 16000): ArrayBuffer {
  const samples = Math.round((rate * ms) / 1000);
  const view = new DataView(new ArrayBuffer(WAV_HEADER + samples * 2));
  const text = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + samples * 2, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, samples * 2, true);
  const amp = Math.round(level * 0x7fff);
  for (let i = 0; i < samples; i++) view.setInt16(WAV_HEADER + i * 2, i % 2 ? amp : -amp, true);
  return view.buffer;
}

export type Speaker = "you" | "assistant" | "both" | null;

/** Follows the levels and says who speaks now; `until` is when that may change next. */
export class Speakers {
  private youUntil = 0;
  /** when the queued frames are played out, and when the last loud one of them ends */
  private playEnd = 0;
  private loudFrom = 0;
  private loudUntil = 0;
  /** the player is held since then */
  private heldAt: number | null = null;

  constructor(private readonly now: () => number = () => Date.now()) {}

  /** A chunk of the microphone. */
  heard(pcm: ArrayBuffer): void {
    if (pcmLevel(pcm) >= SPEECH_LEVEL) this.youUntil = this.now() + YOU_HANGOVER_MS;
  }

  /** A frame of the assistant's voice, queued behind what plays. */
  played(wav: ArrayBuffer): void {
    const info = wavInfo(wav);
    if (!info) return;
    // after a gap the player starts the frame PLAY_LEAD_S ahead (#438), so the light waits as long
    const now = this.heldAt ?? this.now();
    const start = this.playEnd > now ? this.playEnd : now + PLAY_LEAD_S * 1000;
    this.playEnd = start + info.ms;
    if (info.level < SPEECH_LEVEL) return;
    if (start > this.loudUntil) this.loudFrom = start;
    this.loudUntil = this.playEnd;
  }

  /** The player was stopped: nothing queued plays any more. */
  silenced(): void {
    this.heldAt = null;
    this.playEnd = this.loudUntil = this.loudFrom = 0;
  }

  /** The player is held: nothing is heard, everything queued keeps its place. */
  paused(): void {
    this.heldAt ??= this.now();
  }

  /** It goes on: what was queued is heard later by the time it stood still. */
  resumed(): void {
    if (this.heldAt === null) return;
    const gone = this.now() - this.heldAt;
    this.heldAt = null;
    this.playEnd += gone;
    this.loudFrom += gone;
    this.loudUntil += gone;
  }

  get speaker(): Speaker {
    const t = this.now();
    const you = t < this.youUntil;
    const assistant = this.heldAt === null && t >= this.loudFrom && t < this.loudUntil;
    return you && assistant ? "both" : you ? "you" : assistant ? "assistant" : null;
  }

  /** The next moment the answer of `speaker` can change by itself, or null when nothing waits. */
  get until(): number | null {
    const t = this.now();
    const voice = this.heldAt === null ? [this.loudFrom, this.loudUntil] : [];
    const next = [this.youUntil, ...voice].filter((x) => x > t);
    return next.length ? Math.min(...next) : null;
  }
}
