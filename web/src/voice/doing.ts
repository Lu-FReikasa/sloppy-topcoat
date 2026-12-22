// What the assistant is doing in a live talk, for its figure: from what the page already knows
// (who speaks, how the agent's answer goes), no model and no hub is asked.
import type { Mood } from "../persona/figures";
import type { LiveSnapshot } from "./live";

/** What only a talk has: it waits for a word, hears one, says one. */
export type VoiceAct = "listening" | "hearing" | "speaking";

export interface VoiceDoing {
  mood: Mood;
  act?: VoiceAct;
}

/** The figure's state in a live talk. */
export function voiceDoing(live: Pick<LiveSnapshot, "state" | "problem" | "speaker" | "agent" | "asked">): VoiceDoing {
  if (live.problem) return { mood: "error" };
  if (live.state === "off") return { mood: "idle" };
  if (live.state === "connecting") return { mood: "thinking" };
  // both at once: it is being interrupted, and still speaks
  if (live.speaker === "assistant" || live.speaker === "both") return { mood: "idle", act: "speaking" };
  if (live.speaker === "you") return { mood: "idle", act: "hearing" };
  if (live.asked) return { mood: "thinking" };
  // the answer takes longer and goes on in the background (D127)
  if (live.agent?.background === "moved") return { mood: "working" };
  if (live.agent?.card) return { mood: "waiting" };
  return { mood: "idle", act: "listening" };
}
