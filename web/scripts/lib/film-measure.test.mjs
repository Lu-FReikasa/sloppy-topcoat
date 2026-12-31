import { expect, it } from "vitest";
import { measure } from "./film-measure.mjs";

it("tells size, edge, change and the loop of a film", () => {
  const a = "    \n ## \n    ";
  const b = "    \n  ##\n    ";
  expect(measure([a, b, a], 100)).toMatchObject({
    different: 2, width: [2, 2], height: [1, 1], at_edge: 1, empty: 0, repeats_after_ms: 200, biggest_jump_percent: 67,
  });
});
