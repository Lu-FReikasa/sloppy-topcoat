import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { VoiceInfo } from "../types";
import { GpuProblemLine, VoiceSection } from "./NodeVoice";

afterEach(cleanup);

const VOICE: VoiceInfo = {
  transcribe: {
    engine: "whisper",
    backend: "cpu",
    installed: true,
    models: ["ggml-base"],
  },
  speak: { installed: true, voices: ["thorsten"] },
  dialogue: {
    installed: false,
    backend: "vulkan",
    device: "auto",
    models: ["haru-4b"],
    voices: [],
    warm_ttl_seconds: 300,
    state: "warm",
    model: "haru-4b",
    since: "2026-01-01T12:00:00Z",
    warm_until: "2026-01-01T12:05:00Z",
  },
};

describe("the voice section of a node (D127 speed plan)", () => {
  it("lists the voice models and says what runs now", () => {
    render(<VoiceSection voice={VOICE} />);
    const section = screen.getByTestId("node-voice");
    expect(section.textContent).toContain("ggml-base");
    expect(section.textContent).toContain("thorsten");
    expect(section.textContent).toContain("haru-4b");
    expect(screen.getByTestId("node-voice-now").textContent).toMatch(
      /haru-4b ist geladen und wartet bis/,
    );
    expect(section.textContent).toContain("5 Min. nach einem Gespräch");
    // the dialogue build is missing; its voices are none yet
    expect(section.textContent).toContain("(noch nicht installiert)");
    expect(section.textContent).toContain("keine");
  });

  it("says when a conversation runs and when nothing is loaded", () => {
    const talking = {
      ...VOICE.dialogue!,
      state: "talking" as const,
      voice: "thorsten",
    };
    const { rerender } = render(<VoiceSection voice={{ dialogue: talking }} />);
    expect(screen.getByTestId("node-voice-now").textContent).toMatch(
      /^Seit .* läuft ein Gespräch \(haru-4b, thorsten\)/,
    );
    rerender(
      <VoiceSection
        voice={{ dialogue: { ...talking, state: "off", warm_ttl_seconds: 0 } }}
      />,
    );
    expect(screen.getByTestId("node-voice-now").textContent).toBe(
      "Gerade ist kein Dialogmodell geladen.",
    );
    expect(screen.getByTestId("node-voice").textContent).toContain(
      "nach jedem Gespräch entladen",
    );
  });

  it("shows nothing on a node without voice", () => {
    const { container } = render(<VoiceSection voice={null} />);
    expect(container.textContent).toBe("");
  });
});

describe("the GPU warning", () => {
  it("is a red line with the node's reason, and nothing without a problem", () => {
    const { rerender, container } = render(
      <GpuProblemLine
        problem={{
          code: "detection_failed",
          message: "nvml: driver/library version mismatch",
        }}
      />,
    );
    const line = screen.getByRole("alert");
    expect(line.textContent).toMatch(
      /Grafikkarte nicht lesen.*version mismatch/,
    );
    rerender(
      <GpuProblemLine problem={{ code: "no_gpu_for_backend", message: "x" }} />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(
      /sieht aber gerade keine/,
    );
    rerender(<GpuProblemLine problem={null} />);
    expect(container.textContent).toBe("");
  });
});
