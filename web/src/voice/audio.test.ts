import { afterEach, describe, expect, it, vi } from "vitest";
import { PLAY_LEAD_S, WebMicrophone, WebPlayer, downsample, toPcm16, wavPcm, type PlayerContext } from "./audio";
import { testWav } from "./level";

describe("audio helpers", () => {
  it("averages 48 kHz down to 16 kHz", () => {
    const out = downsample(new Float32Array([0.3, 0.3, 0.3, -0.6, -0.6, -0.6]), 48000, 16000);
    expect(Array.from(out).map((v) => Math.round(v * 10) / 10)).toEqual([0.3, -0.6]);
  });

  it("leaves a rate that is already low alone", () => {
    const input = new Float32Array([0.1, 0.2]);
    expect(downsample(input, 16000, 16000)).toBe(input);
  });

  it("writes clipped 16-bit little-endian samples", () => {
    const view = new DataView(toPcm16(new Float32Array([0, 1, -1, 2])));
    expect([0, 1, 2, 3].map((i) => view.getInt16(i * 2, true))).toEqual([0, 32767, -32767, 32767]);
  });
});

describe("the browser microphone", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("closes a stream the browser grants after the recording was stopped", async () => {
    const track = { stop: vi.fn() };
    let grant: (s: unknown) => void = () => undefined;
    vi.stubGlobal("navigator", {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => (grant = resolve)) },
    });
    const mic = new WebMicrophone();
    const started = mic.start(() => undefined);
    mic.stop(); // Esc while the browser still asks for the microphone
    grant({ getTracks: () => [track] });
    await expect(started).rejects.toThrow();
    expect(track.stop).toHaveBeenCalled();
  });
});

/** An audio context whose clock the test sets; it records when each source was started. */
class FakeContext {
  currentTime = 0;
  destination = {} as AudioNode;
  starts: { at: number; first: number; length: number }[] = [];
  decodes: ((b: AudioBuffer) => void)[] = [];
  running = true;
  constructor(readonly rate?: number) {}

  async suspend(): Promise<void> {
    this.running = false;
  }

  async resume(): Promise<void> {
    this.running = true;
  }

  createBuffer(channels: number, length: number, rate: number): AudioBuffer {
    const data = Array.from({ length: channels }, () => new Float32Array(length));
    return {
      duration: length / rate,
      length,
      sampleRate: rate,
      numberOfChannels: channels,
      copyToChannel: (src: Float32Array, c: number) => data[c]!.set(src),
      getChannelData: (c: number) => data[c]!,
    } as unknown as AudioBuffer;
  }

  createBufferSource(): AudioBufferSourceNode {
    const source = {
      buffer: null as AudioBuffer | null,
      onended: null as (() => void) | null,
      connect: () => undefined,
      start: (at: number) => {
        const b = source.buffer!;
        this.starts.push({ at, first: b.getChannelData(0)[0] ?? 0, length: b.length });
      },
      stop: () => source.onended?.(),
    };
    return source as unknown as AudioBufferSourceNode;
  }

  decodeAudioData(): Promise<AudioBuffer> {
    return new Promise((resolve) => this.decodes.push(resolve));
  }
}

const settle = () => new Promise((r) => setTimeout(r, 0));

describe("the loudspeaker", () => {
  it("reads the hub's WAV as samples and refuses anything else", () => {
    const pcm = wavPcm(testWav(10, 0.5, 24000));
    expect(pcm?.rate).toBe(24000);
    expect(pcm?.channels).toBe(1);
    expect(pcm?.samples).toHaveLength(240);
    expect(Math.abs(pcm!.samples[0]!)).toBeCloseTo(0.5, 2);
    expect(wavPcm(new TextEncoder().encode("RIFF").buffer)).toBeNull();
    const float = testWav(10, 0.5);
    new DataView(float).setUint16(20, 3, true); // IEEE float: the browser decodes it
    expect(wavPcm(float)).toBeNull();
  });

  it("starts ahead after a gap and joins the next frames on without one", async () => {
    let ctx: FakeContext | null = null;
    const player = new WebPlayer((rate) => (ctx = new FakeContext(rate)) as unknown as PlayerContext);
    void player.play(testWav(80, 0.3, 24000));
    void player.play(testWav(80, 0.3, 24000));
    await settle();
    expect(ctx!.rate).toBe(24000); // the context runs at the model's rate: nothing is resampled
    expect(ctx!.starts.map((s) => s.at)).toEqual([PLAY_LEAD_S, PLAY_LEAD_S + 0.08]);
    expect(player.takeStats()).toEqual({ frames: 2, underruns: 0, gapMaxMs: 0 });
  });

  it("holds what plays and lets it go on; after a stop the next answer is heard", async () => {
    let ctx: FakeContext | null = null;
    const player = new WebPlayer((rate) => (ctx = new FakeContext(rate)) as unknown as PlayerContext);
    player.pause(); // nothing played yet: nothing to hold
    void player.play(testWav(80, 0.3, 24000));
    await settle();
    player.pause();
    expect(ctx!.running).toBe(false);
    player.resume();
    expect(ctx!.running).toBe(true);
    player.pause();
    player.stop();
    expect(ctx!.running).toBe(true);
  });

  it("counts a frame that came after the audio ran dry, and starts it ahead again", async () => {
    let ctx: FakeContext | null = null;
    const player = new WebPlayer((rate) => (ctx = new FakeContext(rate)) as unknown as PlayerContext);
    void player.play(testWav(80, 0.3, 24000));
    await settle();
    ctx!.currentTime = 0.4; // the first frame ended at 0.28
    void player.play(testWav(80, 0.3, 24000));
    await settle();
    expect(ctx!.starts[1]!.at).toBeCloseTo(0.4 + PLAY_LEAD_S);
    expect(player.takeStats()).toEqual({ frames: 2, underruns: 1, gapMaxMs: 120 });
    expect(player.takeStats()).toEqual({ frames: 0, underruns: 0, gapMaxMs: 0 }); // afresh
  });

  it("keeps the order of play even when an earlier WAV takes longer to prepare", async () => {
    let ctx: FakeContext | null = null;
    const player = new WebPlayer((rate) => (ctx = new FakeContext(rate)) as unknown as PlayerContext);
    const other = testWav(80, 0.3, 24000);
    new DataView(other).setUint16(34, 24, true); // 24-bit: the browser has to decode it
    void player.play(other);
    void player.play(testWav(40, 0.6, 24000));
    await settle();
    expect(ctx!.starts).toEqual([]); // the second waits for the first, though it is ready
    ctx!.decodes[0]!(ctx!.createBuffer(1, 1920, 24000));
    await settle();
    expect(ctx!.starts.map((s) => s.length)).toEqual([1920, 960]);
    expect(ctx!.starts[1]!.at).toBeCloseTo(PLAY_LEAD_S + 0.08);
  });

  it("drops what waits when it is stopped", async () => {
    let ctx: FakeContext | null = null;
    const player = new WebPlayer((rate) => (ctx = new FakeContext(rate)) as unknown as PlayerContext);
    const other = testWav(80, 0.3, 24000);
    new DataView(other).setUint16(34, 24, true);
    const first = player.play(other);
    const second = player.play(testWav(40, 0.6, 24000));
    await settle();
    player.stop();
    ctx!.decodes[0]!(ctx!.createBuffer(1, 1920, 24000));
    await expect(first).resolves.toBeUndefined();
    await expect(second).resolves.toBeUndefined();
    expect(ctx!.starts).toEqual([]);
  });
});
