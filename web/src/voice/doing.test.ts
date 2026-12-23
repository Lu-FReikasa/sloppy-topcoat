import { describe, expect, it } from "vitest";
import { voiceDoing } from "./doing";

const ON = { state: "on", problem: null, speaker: null, agent: null, asked: false } as const;
const ANSWER = { firstWordMs: 800, filler: false, card: false };

describe("what the figure does in a live talk", () => {
  it.each([
    ["rests while no talk is on", { ...ON, state: "off" }, { mood: "idle" }],
    ["thinks while it connects", { ...ON, state: "connecting" }, { mood: "thinking" }],
    ["listens while nobody speaks", ON, { mood: "idle", act: "listening" }],
    ["hears the person", { ...ON, speaker: "you" }, { mood: "idle", act: "hearing" }],
    ["thinks between the question and the answer", { ...ON, asked: true }, { mood: "thinking" }],
    ["speaks, also while it is interrupted", { ...ON, speaker: "both" }, { mood: "idle", act: "speaking" }],
    ["works on an answer that goes on in the background", { ...ON, agent: { ...ANSWER, background: "moved" } }, { mood: "working" }],
    ["waits for the click on a card", { ...ON, agent: { ...ANSWER, card: true } }, { mood: "waiting" }],
    ["shows that the talk failed", { ...ON, state: "off", problem: "connection" }, { mood: "error" }],
  ] as const)("%s", (_what, live, doing) => {
    expect(voiceDoing(live)).toEqual(doing);
  });
});
