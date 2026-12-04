import { describe, expect, it } from "vitest";
import { dockerHostOf, readsTheDaemonSocket } from "./dockerHost";

describe("docker_host warning (#388)", () => {
  const docker = { capabilities: ["docker.ps", "system.info"] };

  it("warns for the default and the daemon's own socket", () => {
    expect(readsTheDaemonSocket(docker)).toBe(true);
    expect(
      readsTheDaemonSocket({
        ...docker,
        tools: { docker_host: "unix:///var/run/docker.sock" },
      }),
    ).toBe(true);
    expect(
      readsTheDaemonSocket({
        ...docker,
        tools: { docker_host: "unix:///run//docker.sock" },
      }),
    ).toBe(true);
  });

  it("is quiet for the read proxy and for nodes without docker capabilities", () => {
    expect(
      readsTheDaemonSocket({
        ...docker,
        tools: { docker_host: "unix:///run/topcoat-docker-read.sock" },
      }),
    ).toBe(false);
    expect(
      readsTheDaemonSocket({ capabilities: ["system.info", "files.read"] }),
    ).toBe(false);
    expect(readsTheDaemonSocket({})).toBe(false);
    expect(readsTheDaemonSocket(null)).toBe(false);
  });

  it("names the default when nothing is set", () => {
    expect(dockerHostOf({})).toBe("unix:///var/run/docker.sock");
    expect(
      dockerHostOf({ tools: { docker_host: "unix:///run/dr.sock" } }),
    ).toBe("unix:///run/dr.sock");
  });
});
