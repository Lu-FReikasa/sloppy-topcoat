/**
 * The dev node's settings (config.tools.workshop, D52) as a form: pure conversion both ways.
 * Keys the form does not show are kept as they are, so saving never drops them.
 */

/** The image keys of the runner: the test templates plus the build and browser images. */
export const IMAGE_KEYS = ["make-check", "npm-test", "go-test", "pytest", "build-node", "browser"] as const;
/** The templates that may be given a network (the schema's list: the browser has its own rules). */
export const NETWORK_KEYS = ["make-check", "npm-test", "go-test", "pytest", "build-node"] as const;
export const LIMIT_KEYS = ["memory_mb", "cpu_milli", "tmp_mb", "timeout_seconds", "idle_seconds"] as const;
export type LimitKey = (typeof LIMIT_KEYS)[number];

export interface WorkshopForm {
  dir: string;
  /** one host per line; empty = the node's default (github.com) */
  hosts: string;
  /** "" = the node's default */
  maxRepoMb: string;
  runnerType: "none" | "docker";
  dockerHost: string;
  hostDir: string;
  images: Record<string, string>;
  network: string;
  networkTemplates: string[];
  limits: Record<LimitKey, string>;
}

type Json = Record<string, unknown>;

function obj(value: unknown): Json {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Json)
    : {};
}

const text = (value: unknown) => (typeof value === "string" ? value : "");
const numberText = (value: unknown) => (typeof value === "number" && value > 0 ? String(value) : "");
const strings = (value: unknown) =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];

export function workshopFromConfig(config: Json | null): WorkshopForm {
  const workshop = obj(obj(config?.tools).workshop);
  const runner = obj(workshop.runner);
  const images = obj(runner.images);
  return {
    dir: text(workshop.dir),
    hosts: strings(workshop.allowed_hosts).join("\n"),
    maxRepoMb: numberText(workshop.max_repo_mb),
    runnerType: runner.type === "docker" ? "docker" : "none",
    dockerHost: text(runner.docker_host),
    hostDir: text(runner.host_dir),
    images: Object.fromEntries(IMAGE_KEYS.map((k) => [k, text(images[k])])),
    network: text(runner.network),
    networkTemplates: strings(runner.network_templates),
    limits: Object.fromEntries(LIMIT_KEYS.map((k) => [k, numberText(runner[k])])) as Record<
      LimitKey,
      string
    >,
  };
}

function set(target: Json, key: string, value: unknown): void {
  const empty =
    value === "" ||
    value === null ||
    (Array.isArray(value) && value.length === 0) ||
    (typeof value === "object" && value !== null && Object.keys(value).length === 0);
  if (empty) delete target[key];
  else target[key] = value;
}

/** The stored config with the form's values written in. */
export function applyWorkshop(config: Json, form: WorkshopForm): Json {
  const tools: Json = { ...obj(config.tools) };
  const workshop: Json = { ...obj(tools.workshop) };
  set(workshop, "dir", form.dir.trim());
  set(workshop, "allowed_hosts", form.hosts.split(/[\s,]+/).filter(Boolean));
  set(workshop, "max_repo_mb", form.maxRepoMb.trim() ? Number(form.maxRepoMb) : null);

  const runner: Json = { ...obj(workshop.runner) };
  set(runner, "docker_host", form.dockerHost.trim());
  set(runner, "host_dir", form.hostDir.trim());
  const images: Json = { ...obj(runner.images) };
  for (const key of IMAGE_KEYS) set(images, key, (form.images[key] ?? "").trim());
  set(runner, "images", images);
  set(runner, "network", form.network.trim());
  set(runner, "network_templates", form.networkTemplates);
  for (const key of LIMIT_KEYS) {
    const value = form.limits[key].trim();
    set(runner, key, value ? Number(value) : null);
  }
  // no runner block where there was none and nothing to put in it
  if (workshop.runner !== undefined || form.runnerType === "docker" || Object.keys(runner).length) {
    workshop.runner = { ...runner, type: form.runnerType };
  }

  set(tools, "workshop", workshop);
  const next: Json = { ...config };
  set(next, "tools", tools);
  return next;
}
