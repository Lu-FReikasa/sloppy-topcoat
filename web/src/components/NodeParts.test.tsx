import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { NodePart } from "../types";
import { PartsSection } from "./NodeParts";

afterEach(cleanup);

const OK: NodePart = {
  name: "docker-read-proxy",
  kind: "docker-read-proxy",
  state: "ok",
  version: "0.2.40",
};
const MISSING: NodePart = {
  name: "model-runner",
  kind: "model-runner",
  state: "missing",
  detail: "socket /run/topcoat-mr/runner.sock does not exist",
};

describe("the parts of a node (#845)", () => {
  it("shows nothing for a node without parts", () => {
    render(<PartsSection parts={[]} />);
    expect(screen.queryByTestId("node-parts")).toBeNull();
  });

  it("lists each part with its state and no warning when all answer", () => {
    render(<PartsSection parts={[OK]} />);
    expect(screen.getByTestId("node-part-docker-read-proxy").textContent).toContain(
      "0.2.40",
    );
    expect(screen.queryByTestId("node-parts-warning")).toBeNull();
  });

  it("warns and names the part and what it turns off when one does not answer", () => {
    render(<PartsSection parts={[OK, MISSING]} />);
    expect(screen.getByTestId("node-parts-warning").textContent).toContain(
      "model-runner",
    );
    const row = screen.getByTestId("node-part-model-runner").textContent ?? "";
    expect(row).toContain("läuft nicht");
    expect(row).toContain("Modelle können nicht laden");
    expect(row).toContain("runner.sock");
  });
});
