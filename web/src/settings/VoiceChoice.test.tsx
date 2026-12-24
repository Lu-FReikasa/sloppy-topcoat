import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { mockFetch } from "../test/mockFetch";
import type { VoiceDeps } from "../voice/controller";
import { VoiceDepsContext } from "../voice/usePushToTalk";
import { VoiceChoice } from "./VoiceChoice";

function setup(voice: string) {
  let kept = voice;
  const m = mockFetch({
    "GET /api/voice/names": ["de_DE-thorsten-medium", "pokka-de"],
    "GET /api/ui/prefs": () => new Response(JSON.stringify({ voice: kept })),
    "PUT /api/ui/prefs": (init: RequestInit | undefined) => {
      kept = (JSON.parse(String(init?.body)) as { voice: string }).voice;
      return new Response(JSON.stringify({ voice: kept }));
    },
  });
  const speak = vi.fn((_text: string, _opts: unknown, onAudio: (wav: ArrayBuffer, seq: number) => void) => {
    onAudio(new ArrayBuffer(4), 0);
    return { done: Promise.resolve(), cancel: () => undefined };
  });
  const play = vi.fn(async () => undefined);
  const deps = { link: { speak, close: vi.fn() }, player: { play, stop: vi.fn() } } as unknown as VoiceDeps;
  render(
    <VoiceDepsContext.Provider value={() => deps}>
      <VoiceChoice api={new ApiClient({ token: "t", fetchImpl: m.fetch })} />
    </VoiceDepsContext.Provider>,
  );
  return { speak, play };
}
const box = () => screen.getByRole<HTMLSelectElement>("combobox");

describe("the voice of the spoken answers", () => {
  it("offers the voices of the nodes and keeps the choice at once", async () => {
    setup("");
    await screen.findByRole("option", { name: "pokka-de" });
    expect(box().value).toBe("");
    expect(screen.getAllByRole("option")).toHaveLength(3);
    fireEvent.change(box(), { target: { value: "pokka-de" } });
    expect((await screen.findByRole("status")).textContent).toContain("Gespeichert");
    expect(box().value).toBe("pokka-de");
  });

  it("keeps a chosen voice whose node is off, and says a sentence only when asked", async () => {
    const { speak, play } = setup("gone-voice");
    await waitFor(() => expect(box().value).toBe("gone-voice"));
    expect(speak).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Probe hören" }));
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1));
    // the voice chosen here, not the one the persona would bring
    expect(speak.mock.calls[0]?.[1]).toEqual({ voice: "gone-voice" });
    await waitFor(() => expect(box().disabled).toBe(false));
  });
});
