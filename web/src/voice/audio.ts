/**
 * The microphone and the loudspeaker behind interfaces (CLAUDE.md "Hardware"): the controller and
 * its tests use fakes; the Web Audio parts below are UNVERIFIED on real hardware (a browser's
 * microphone permission, WebView2 in the desktop client).
 */

/** The rate the hub's speech to text wants (whisper: 16 kHz mono). */
export const SPEECH_RATE = 16000;
const SAMPLES_PER_CHUNK = 4096; // ~85 ms at 48 kHz: small enough to stream (#60)
const PCM_MAX = 0x7fff;
const BYTES_PER_SAMPLE = 2;

export interface Microphone {
  /** Start recording; every chunk is raw 16-bit little-endian mono PCM at the returned rate.
   *  Rejects when the person (or the browser) refuses the microphone. */
  start(onChunk: (pcm: ArrayBuffer) => void): Promise<number>;
  stop(): void;
}

export interface Player {
  /** Queue one WAV behind what plays; settles when it has been heard (or stopped). */
  play(wav: ArrayBuffer): Promise<void>;
  /** Stop at once and drop what waits (barge-in). */
  stop(): void;
  /** Hold what plays where it is, and let it go on from there (the person may be speaking). */
  pause(): void;
  resume(): void;
  /** What was played since the last call, for the diagnostics (#438); a player may not count. */
  takeStats?(): PlayerStats;
}

/** Fewer samples by averaging (the voice band is far below 8 kHz: no filter needed for whisper). */
export function downsample(input: Float32Array, from: number, to: number): Float32Array {
  if (to >= from) return input;
  const ratio = from / to;
  const out = new Float32Array(Math.floor(input.length / ratio));
  return out.map((_, i) => {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    const part = input.subarray(start, Math.max(end, start + 1));
    return part.reduce((a, b) => a + b, 0) / part.length;
  });
}

/** Float samples (-1..1) as 16-bit little-endian PCM. */
export function toPcm16(samples: Float32Array): ArrayBuffer {
  const view = new DataView(new ArrayBuffer(samples.length * BYTES_PER_SAMPLE));
  samples.forEach((v, i) => {
    const clipped = Math.max(-1, Math.min(1, v));
    view.setInt16(i * BYTES_PER_SAMPLE, Math.round(clipped * PCM_MAX), true);
  });
  return view.buffer;
}

/** The browser's microphone. UNVERIFIED on real hardware. A ScriptProcessor, not an AudioWorklet:
 *  a worklet needs a module URL, which the hub's CSP and the desktop client's web view would have
 *  to allow; the processor runs everywhere the GUI runs. */
export class WebMicrophone implements Microphone {
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private node: ScriptProcessorNode | null = null;
  /** counts starts and stops: a stream granted after a stop (Esc while the browser still asked)
   *  is closed at once, so the microphone is never left on */
  private generation = 0;

  async start(onChunk: (pcm: ArrayBuffer) => void): Promise<number> {
    this.stop();
    const generation = this.generation;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (generation !== this.generation) {
      stream.getTracks().forEach((t) => t.stop());
      throw new DOMException("the recording was stopped before the microphone started", "AbortError");
    }
    const ctx = new AudioContext();
    const source = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(SAMPLES_PER_CHUNK, 1, 1);
    node.onaudioprocess = (e) => {
      const samples = downsample(e.inputBuffer.getChannelData(0), ctx.sampleRate, SPEECH_RATE);
      onChunk(toPcm16(samples));
    };
    source.connect(node);
    node.connect(ctx.destination); // a processor runs only while connected; it writes silence
    this.stream = stream;
    this.ctx = ctx;
    this.node = node;
    return SPEECH_RATE;
  }

  stop(): void {
    this.generation++;
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void closeQuietly(this.ctx);
    this.node = null;
    this.stream = null;
    this.ctx = null;
  }
}

async function closeQuietly(ctx: AudioContext | null): Promise<void> {
  try {
    await ctx?.close();
  } catch {
    /* already closed */
  }
}

/** How far ahead the first frame after a gap is scheduled (s): the next frame may come a little
 *  late without being heard as a gap (#438: a live answer played choppy without it). */
export const PLAY_LEAD_S = 0.2;
const WAV_HEADER = 44;
const PCM_SCALE = 0x8000;

/** The samples of a 16-bit PCM WAV as the hub sends it (44-byte header, `data` right after
 *  `fmt `), the channels interleaved; null for anything else (that is decoded by the browser). */
export function wavPcm(wav: ArrayBuffer): { rate: number; channels: number; samples: Float32Array } | null {
  if (wav.byteLength < WAV_HEADER) return null;
  const view = new DataView(wav);
  const tag = (at: number) => String.fromCharCode(...new Uint8Array(wav, at, 4));
  if (tag(0) !== "RIFF" || tag(8) !== "WAVE" || tag(12) !== "fmt " || tag(36) !== "data") return null;
  const format = view.getUint16(20, true);
  const channels = view.getUint16(22, true);
  const rate = view.getUint32(24, true);
  const bits = view.getUint16(34, true);
  if (format !== 1 || bits !== 16 || channels < 1 || rate <= 0) return null;
  const n = Math.floor(Math.min(view.getUint32(40, true), wav.byteLength - WAV_HEADER) / 2);
  const samples = new Float32Array(n);
  for (let i = 0; i < n; i++) samples[i] = view.getInt16(WAV_HEADER + i * 2, true) / PCM_SCALE;
  return { rate, channels, samples };
}

/** What the player saw since the last look: the frames played, how often the audio ran dry after
 *  it had begun (each one an audible gap), and the longest of those gaps (ms). */
export interface PlayerStats {
  frames: number;
  underruns: number;
  gapMaxMs: number;
}

/** The parts of an AudioContext the player uses (a fake in the tests). */
export interface PlayerContext {
  readonly currentTime: number;
  readonly destination: AudioNode;
  createBuffer(channels: number, length: number, rate: number): AudioBuffer;
  createBufferSource(): AudioBufferSourceNode;
  decodeAudioData(data: ArrayBuffer): Promise<AudioBuffer>;
  suspend(): Promise<void>;
  resume(): Promise<void>;
}

/** The loudspeaker: WAVs one after the other without a gap, strictly in the order `play` was
 *  called (one chain, so a frame that is quicker to prepare never jumps ahead). After a gap the
 *  next one starts `PLAY_LEAD_S` ahead, so a frame that comes a little late still joins on. The
 *  hub's PCM is copied into the buffer as it is: no decoding and resampling per frame (clicks at
 *  the frame borders). UNVERIFIED on real hardware. */
export class WebPlayer implements Player {
  private ctx: PlayerContext | null = null;
  private endsAt = 0;
  private playing = new Set<AudioBufferSourceNode>();
  private generation = 0;
  private chain: Promise<unknown> = Promise.resolve();
  private stats: PlayerStats = { frames: 0, underruns: 0, gapMaxMs: 0 };

  /** `context` makes the audio context; by default one at the rate of the first WAV, so the
   *  model's frames play without resampling. */
  constructor(private readonly context: (rate?: number) => PlayerContext = webContext) {}

  play(wav: ArrayBuffer): Promise<void> {
    const generation = this.generation;
    const scheduled = this.chain.then(() => this.schedule(wav, generation));
    this.chain = scheduled.catch(() => undefined);
    return scheduled.then((s) => s?.ended);
  }

  /** Puts one WAV on the timeline; resolves once it is scheduled, with when it has been heard. */
  private async schedule(wav: ArrayBuffer, generation: number): Promise<{ ended: Promise<void> } | null> {
    const pcm = wavPcm(wav);
    const ctx = (this.ctx ??= this.context(pcm?.rate));
    const buffer = pcm ? toBuffer(ctx, pcm) : await ctx.decodeAudioData(wav.slice(0));
    if (generation !== this.generation) return null; // stopped while it was prepared
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    const now = ctx.currentTime;
    let at = this.endsAt;
    if (at <= now) {
      if (this.stats.frames > 0 && this.endsAt > 0) {
        this.stats.underruns++;
        this.stats.gapMaxMs = Math.max(this.stats.gapMaxMs, Math.round((now - this.endsAt) * 1000));
      }
      at = now + PLAY_LEAD_S;
    }
    this.endsAt = at + buffer.duration;
    this.stats.frames++;
    this.playing.add(source);
    const ended = new Promise<void>((resolve) => {
      source.onended = () => {
        this.playing.delete(source);
        resolve();
      };
    });
    source.start(at);
    return { ended };
  }

  /** The stats since the last call (and starts them afresh). */
  takeStats(): PlayerStats {
    const stats = this.stats;
    this.stats = { frames: 0, underruns: 0, gapMaxMs: 0 };
    return stats;
  }

  /** The context's clock stands still, so everything scheduled keeps its place. */
  pause(): void {
    void this.ctx?.suspend().catch(() => undefined);
  }

  resume(): void {
    void this.ctx?.resume().catch(() => undefined);
  }

  stop(): void {
    this.generation++;
    this.playing.forEach((s) => {
      try {
        s.stop();
      } catch {
        /* not started yet */
      }
    });
    this.playing.clear();
    this.endsAt = 0;
    this.resume(); // it may have been held: the next answer must be heard
  }
}

function webContext(rate?: number): PlayerContext {
  try {
    return rate ? new AudioContext({ sampleRate: rate }) : new AudioContext();
  } catch {
    return new AudioContext(); // a rate the browser does not take: it resamples
  }
}

function toBuffer(ctx: PlayerContext, pcm: { rate: number; channels: number; samples: Float32Array }): AudioBuffer {
  const length = Math.floor(pcm.samples.length / pcm.channels);
  const buffer = ctx.createBuffer(pcm.channels, Math.max(1, length), pcm.rate);
  for (let c = 0; c < pcm.channels; c++) {
    const channel = new Float32Array(length);
    for (let i = 0; i < length; i++) channel[i] = pcm.samples[i * pcm.channels + c] ?? 0;
    buffer.copyToChannel(channel, c);
  }
  return buffer;
}
