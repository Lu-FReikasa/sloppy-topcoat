import { describe, expect, it } from "vitest";
import { MOODS } from "../persona/figures";
import { DINO_COLS, DINO_ROWS, SCENES, desert, drawDino } from "./asciiDino";

const length = (beats: readonly (readonly [number, unknown])[]) => beats.reduce((sum, [ms]) => sum + ms, 0);

describe("the dino in characters", () => {
  it("keeps every picture within his box and in plain ASCII", () => {
    for (const scene of SCENES) {
      const pictures = [scene.still, ...scene.beats.map(([, p]) => p)].map(drawDino);
      const behind = scene.behind ? [scene.behind.still, ...scene.behind.beats.map(([, lines]) => lines)] : [];
      for (const rows of [...pictures, ...behind]) {
        expect(rows, scene.name).toHaveLength(DINO_ROWS);
        expect(Math.max(...rows.map((r) => r.length)), scene.name).toBeLessThanOrEqual(DINO_COLS);
        expect(rows.join("")).toMatch(/^[ -~]*$/);
      }
    }
  });

  it("has a scene for every mood and for each part of a talk", () => {
    const on = SCENES.map((s) => s.on);
    for (const mood of MOODS.filter((m) => m !== "idle")) expect(on).toContain(`.clip-${mood}`);
    for (const act of ["listening", "hearing", "speaking"]) expect(on).toContain(`.clip-voice-${act}`);
  });

  it("runs in step with the desert and never touches a cactus he jumps over", () => {
    for (const { behind, beats } of SCENES) if (behind) expect(length(behind.beats)).toBe(length(beats));
    const idle = SCENES[0]!;
    const run = idle.behind!.beats.slice(1, -1);
    const poses = idle.beats.slice(-run.length - 2, -2);
    run.forEach(([, lines], i) => {
      const dino = drawDino(poses[i]![1]);
      for (const row of [8, 9])
        [...(lines[row] ?? "")].forEach((c, col) => {
          if (c !== " ") expect(dino[row]?.[col] ?? " ", `step ${i}, row ${row}, column ${col}`).toBe(" ");
        });
    });
    expect(desert(0)).not.toEqual(desert(1));
  });
});
