import { describe, expect, it } from "vitest";
import { PLAY_LEAD_S } from "./audio";
import { pcmLevel, Speakers, testWav, wavInfo, YOU_HANGOVER_MS } from "./level";

describe("speech levels (V5)", () => {
  it("reads the length and level of the hub's WAV frames and refuses anything else", () => {
    const info = wavInfo(testWav(250, 0.5));
    expect(info?.ms).toBeCloseTo(250, 0);
    expect(info?.level).toBeCloseTo(0.5, 2);
    expect(wavInfo(new TextEncoder().encode("RIFF").buffer)).toBeNull();
    expect(pcmLevel(new ArrayBuffer(0))).toBe(0);
  });

  it("queues the assistant's frames behind each other, as the player does", () => {
    let now = 1000;
    const lead = PLAY_LEAD_S * 1000;
    const s = new Speakers(() => now);
    s.played(testWav(200, 0.3));
    s.played(testWav(200, 0.3));
    expect(s.speaker).toBeNull(); // the player starts the first frame after a gap ahead
    now += lead;
    expect(s.speaker).toBe("assistant");
    now += 390;
    expect(s.speaker).toBe("assistant");
    now += 20;
    expect(s.speaker).toBeNull();
    expect(s.until).toBeNull();
  });

  it("forgets what was queued when the player stops, and hears the person through short gaps", () => {
    let now = 0;
    const s = new Speakers(() => now);
    s.played(testWav(1000, 0.3));
    s.silenced();
    expect(s.speaker).toBeNull();
    const pcm = testWav(100, 0.3).slice(44);
    s.heard(pcm);
    now += YOU_HANGOVER_MS - 1;
    expect(s.speaker).toBe("you");
    now += 2;
    expect(s.speaker).toBeNull();
  });
});
