import { describe, expect, it, vi } from "vitest";
import { FakeMicrophone, FakePlayer, FakeVoiceLink } from "./fake";
import { VoiceError } from "./link";
import { DIAG_KEPT, LiveTalk, LOOK_AGAIN_MS } from "./live";
import { testWav } from "./level";

function setup() {
  const link = new FakeVoiceLink();
  const mic = new FakeMicrophone();
  const player = new FakePlayer();
  const said = vi.fn();
  const talk = new LiveTalk({ link, mic, player }, { conversationId: "c1", language: "de" }, said);
  return { link, mic, player, talk, said };
}

const settle = () => new Promise((r) => setTimeout(r, 0));

describe("live mode", () => {
  it("streams the microphone once the model listens and plays each frame as it comes", async () => {
    const { link, mic, player, talk } = setup();
    talk.toggle();
    expect(talk.state.state).toBe("connecting");
    expect(mic.on).toBe(false); // the microphone waits for the model
    await settle();
    expect(talk.state.state).toBe("on");
    expect(mic.on).toBe(true);
    expect(link.lives[0]!.opts).toMatchObject({ conversationId: "c1", language: "de", rate: 16000 });
    expect(link.lives[0]!.heard).toBeGreaterThan(0);
    link.frame("Hallo");
    link.frame("du");
    expect(player.played).toBe(2);
    talk.toggle(); // off: hang up, the microphone stops at once
    expect(mic.on).toBe(false);
    await settle();
    expect(link.lives[0]!.ended).toBe("hung up");
    expect(talk.state).toMatchObject({ state: "off", problem: null, agent: null, speaker: null });
  });

  it("says why it could not start: no node, a busy one, a refused microphone", async () => {
    const { link, mic, talk } = setup();
    link.failLive = new VoiceError("no_voice_node", "none");
    talk.start();
    await settle();
    expect(talk.state).toMatchObject({ state: "off", problem: "noNode", agent: null });
    link.failLive = new VoiceError("busy", "gaming");
    talk.start();
    await settle();
    expect(talk.state.problem).toBe("busy");
    link.failLive = new VoiceError("gpu_missing", "the node sees no GPU");
    talk.start();
    await settle();
    expect(talk.state.problem).toBe("gpuMissing");
    mic.denied = true;
    talk.start();
    await settle();
    expect(talk.state).toMatchObject({ state: "off", problem: "micDenied", agent: null });
    expect(link.lives.at(-1)!.ended).toBe("cancelled");
  });

  it("has the page look again after a line: the question and its answer are stored a moment later", async () => {
    const { link, talk, said } = setup();
    talk.start();
    await settle();
    vi.useFakeTimers();
    try {
      link.lives[0]!.handlers.onSaid?.("person", "Hallo?");
      expect(said).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(LOOK_AGAIN_MS[1]);
      expect(said).toHaveBeenCalledTimes(3);
      // the answer is done: the page shows it, also when it was never followed
      link.agentAnswer({ firstWordMs: 900, filler: false, card: false });
      expect(said).toHaveBeenCalledTimes(4);
      link.lives[0]!.handlers.onSaid?.("person", "Und?");
      const { handlers } = link.lives[0]!;
      talk.dispose();
      handlers.onSaid?.("person", "zu spät"); // was on its way when the page closed
      vi.advanceTimersByTime(60_000);
      expect(said).toHaveBeenCalledTimes(5);
    } finally {
      vi.useRealTimers();
    }
  });

  it("tells the page when a line of the transcript was written, and stops everything on dispose", async () => {
    const { link, mic, player, talk, said } = setup();
    talk.start();
    await settle();
    link.lives[0]!.handlers.onSaid?.("person", "wie spät ist es");
    expect(said).toHaveBeenCalledTimes(1);
    talk.dispose();
    expect(mic.on).toBe(false);
    expect(player.stops).toBe(1);
    expect(link.lives[0]!.ended).toBe("cancelled");
  });

  it("starts nothing any more once its page has closed: nobody could end that talk", async () => {
    const { link, mic, talk } = setup();
    talk.dispose();
    talk.start();
    await settle();
    expect(link.lives).toHaveLength(0);
    expect(mic.on).toBe(false);
  });

  it("leaves the microphone off when it was hung up before the hub was ready", async () => {
    const { link, mic, talk } = setup();
    const opened = vi.spyOn(mic, "start");
    talk.start();
    talk.stop(); // the hub's "ready" is on its way already
    await settle();
    expect(opened).not.toHaveBeenCalled();
    expect(link.lives[0]!.ended).toBe("hung up");
    expect(talk.state).toMatchObject({ state: "off", problem: null });
  });

  it("calls it no problem when it was hung up while the browser asked for the microphone", async () => {
    const { mic, talk } = setup();
    let refuse: (err: unknown) => void = () => undefined;
    vi.spyOn(mic, "start").mockReturnValue(new Promise((_, no) => (refuse = no)));
    talk.start();
    await Promise.resolve();
    // the refusal arrives before the hub's word that the talk is over
    refuse(new DOMException("the recording was stopped before the microphone started", "AbortError"));
    talk.stop();
    await settle();
    expect(talk.state).toMatchObject({ state: "off", problem: null });
  });

  it("holds, goes on with or drops the answer when the hub says so", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    try {
      const { link, player, talk } = setup();
      talk.start();
      await vi.advanceTimersByTimeAsync(0);
      link.frame("Der Termin ist morgen.", testWav(2000, 0.5));
      await vi.advanceTimersByTimeAsync(1000);
      expect(talk.state.speaker).toBe("assistant");
      link.playback("pause");
      expect(player.paused).toBe(true);
      expect(talk.state.speaker).toBeNull();
      await vi.advanceTimersByTimeAsync(3000);
      link.playback("resume"); // it was only an echo: the second half is heard now
      expect(player.paused).toBe(false);
      expect(player.stops).toBe(0);
      expect(talk.state.speaker).toBe("assistant");
      await vi.advanceTimersByTimeAsync(1500);
      expect(talk.state.speaker).toBeNull();
      link.playback("pause");
      link.playback("stop"); // it was the person
      expect(player.stops).toBe(1);
      expect(player.paused).toBe(false);
      talk.dispose();
    } finally {
      vi.useRealTimers();
    }
  });

  it("lets the loudspeaker go when the connection drops while it is held", async () => {
    const { link, player, talk } = setup();
    talk.start();
    await settle();
    link.playback("pause");
    link.lives[0]!.handlers.onEnded(new VoiceError("closed", "the connection to the hub ended"));
    expect(talk.state.state).toBe("off");
    expect(player.paused).toBe(false); // else the next talk is silent
    talk.dispose();
  });

  it("plays the agent's answer like the model's voice and keeps how it went until it ends (#253)", async () => {
    const { link, player, talk } = setup();
    talk.start();
    await settle();
    link.frame("Moment, ich schaue nach.");
    link.agentAnswer({ firstWordMs: 1800, filler: true, card: true });
    expect(player.played).toBe(1);
    expect(talk.state.agent).toEqual({ firstWordMs: 1800, filler: true, card: true });
    talk.stop();
    await settle();
    expect(talk.state.agent).toBeNull();
  });

  it("says who speaks: the person while the microphone hears speech, the assistant while its loud frames play (V5)", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    try {
      const { link, mic, talk } = setup();
      talk.start();
      await vi.advanceTimersByTimeAsync(0);
      expect(talk.state.speaker).toBeNull(); // the first chunk is room silence
      mic.speak();
      expect(talk.state.speaker).toBe("you");
      link.frame("", testWav(80, 0)); // Haru's silent frame queues play time, says nothing
      link.frame("Ja", testWav(400, 0.3));
      expect(talk.state.speaker).toBe("you");
      // the player starts after a gap PLAY_LEAD_S ahead: the silent frame at 200 ms, the loud one at 280
      await vi.advanceTimersByTimeAsync(300);
      expect(talk.state.speaker).toBe("both");
      await vi.advanceTimersByTimeAsync(100); // the person stopped 350 ms ago
      expect(talk.state.speaker).toBe("assistant");
      await vi.advanceTimersByTimeAsync(300); // the frame has been played out (at 680 ms)
      expect(talk.state.speaker).toBeNull();
      talk.dispose();
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the newest diagnostics of the dialogue, readable after it ended (#438)", async () => {
    const { link, talk } = setup();
    talk.start();
    await settle();
    link.diag({ event: "start", one_voice: true });
    for (let i = 0; i < DIAG_KEPT + 5; i++) link.diag({ event: "utterance", n: i, route: "haru" });
    expect(talk.state.diag).toHaveLength(DIAG_KEPT);
    expect(talk.state.diag.at(-1)).toEqual({ event: "utterance", n: DIAG_KEPT + 4, route: "haru" });
    talk.stop();
    await settle();
    expect(talk.state.diag).toHaveLength(DIAG_KEPT);
    talk.start(); // a new dialogue starts afresh
    expect(talk.state.diag).toEqual([]);
    talk.dispose();
  });

  it("adds how the frames played to an admin's diagnostics when the dialogue ends (#438)", async () => {
    const link = new FakeVoiceLink();
    const player = Object.assign(new FakePlayer(), {
      takeStats: vi.fn(() => ({ frames: 40, underruns: 2, gapMaxMs: 130 })),
    });
    const talk = new LiveTalk({ link, mic: new FakeMicrophone(), player }, { conversationId: "c1" });
    talk.start();
    expect(player.takeStats).toHaveBeenCalledTimes(1); // started afresh
    await settle();
    link.diag({ event: "start" });
    talk.stop();
    await settle();
    expect(talk.state.diag.at(-1)).toEqual({ event: "player", frames: 40, underruns: 2, gap_max_ms: 130 });
    talk.dispose();
  });

  it("adds no player line where the hub sent no diagnostics (not an admin)", async () => {
    const link = new FakeVoiceLink();
    const player = Object.assign(new FakePlayer(), {
      takeStats: () => ({ frames: 1, underruns: 0, gapMaxMs: 0 }),
    });
    const talk = new LiveTalk({ link, mic: new FakeMicrophone(), player }, { conversationId: "c1" });
    talk.start();
    await settle();
    talk.stop();
    await settle();
    expect(talk.state.diag).toEqual([]);
    talk.dispose();
  });
});
