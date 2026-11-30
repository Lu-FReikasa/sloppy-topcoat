import { describe, expect, it, vi } from "vitest";
import { FakeMicrophone, FakePlayer, FakeVoiceLink } from "./fake";
import { VoiceError } from "./link";
import { LiveTalk } from "./live";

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
    expect(talk.state).toEqual({ state: "off", problem: null, agent: null });
  });

  it("says why it could not start: no node, a busy one, a refused microphone", async () => {
    const { link, mic, talk } = setup();
    link.failLive = new VoiceError("no_voice_node", "none");
    talk.start();
    await settle();
    expect(talk.state).toEqual({ state: "off", problem: "noNode", agent: null });
    link.failLive = new VoiceError("busy", "gaming");
    talk.start();
    await settle();
    expect(talk.state.problem).toBe("busy");
    mic.denied = true;
    talk.start();
    await settle();
    expect(talk.state).toEqual({ state: "off", problem: "micDenied", agent: null });
    expect(link.lives.at(-1)!.ended).toBe("cancelled");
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
});
