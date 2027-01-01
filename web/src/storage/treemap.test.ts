import { describe, expect, it } from "vitest";
import { scanRootProblem, withScanRoots } from "./scan";
import { treemap } from "./treemap";

describe("treemap", () => {
  it("gives each size its share of the area, inside the frame", () => {
    const sizes = [60, 30, 10, 0];
    const boxes = treemap(sizes, { x: 0, y: 0, w: 200, h: 100 });
    expect(boxes.map((b) => Math.round(b.w * b.h))).toEqual([12000, 6000, 2000, 0]);
    for (const b of boxes) {
      expect(b.x + b.w).toBeLessThanOrEqual(200.001);
      expect(b.y + b.h).toBeLessThanOrEqual(100.001);
    }
  });

  it("draws nothing for an empty folder", () => {
    expect(treemap([0, 0], { x: 0, y: 0, w: 10, h: 10 }).every((b) => b.w === 0)).toBe(true);
  });
});

describe("chosen folders", () => {
  it("allows a whole drive and refuses what the node refuses", () => {
    expect(scanRootProblem("D:\\")).toBeNull();
    expect(scanRootProblem("/")).toBeNull();
    expect(scanRootProblem("\\\\server\\share")).toBe("unc");
    expect(scanRootProblem("data")).toBe("notAbsolute");
    expect(scanRootProblem("/a/../b")).toBe("dots");
  });

  it("switches the scan on with the first folder and off with the last", () => {
    const on = withScanRoots({ capabilities: ["system.info"] }, ["D:\\"]);
    expect(on.capabilities).toEqual(["system.info", "storage.scan"]);
    expect(on.allowed_actions).toEqual(["capability.invoke"]);
    expect(withScanRoots(on, []).capabilities).toEqual(["system.info"]);
  });
});
