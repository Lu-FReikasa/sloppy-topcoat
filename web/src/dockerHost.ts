// #388: a tool node reads Docker through the read proxy's unix socket. The Docker daemon's own
// socket (the default when docker_host is not set) is root-equivalent for whoever can read it;
// the node page says so where docker capabilities are switched on.

const DEFAULT_DOCKER_HOST = "unix:///var/run/docker.sock";
const DAEMON_SOCKETS = new Set(["/var/run/docker.sock", "/run/docker.sock"]);

/** The configured docker_host, or the node's default when none is set. */
export function dockerHostOf(
  config: Record<string, unknown> | null | undefined,
): string {
  const tools = config?.tools;
  const host =
    tools && typeof tools === "object"
      ? (tools as Record<string, unknown>).docker_host
      : undefined;
  return typeof host === "string" && host !== "" ? host : DEFAULT_DOCKER_HOST;
}

/** True when docker capabilities are switched on and they read the daemon's own socket. */
export function readsTheDaemonSocket(
  config: Record<string, unknown> | null | undefined,
): boolean {
  const caps = config?.capabilities;
  if (
    !Array.isArray(caps) ||
    !caps.some((c) => typeof c === "string" && /^(docker|compose)\./.test(c))
  ) {
    return false;
  }
  const host = dockerHostOf(config);
  if (!host.startsWith("unix://")) return false;
  const path = host.slice("unix://".length).replace(/\/{2,}/g, "/");
  return DAEMON_SOCKETS.has(path);
}
