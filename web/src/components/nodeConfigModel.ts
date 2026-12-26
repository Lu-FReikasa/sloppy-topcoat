/**
 * The node configuration as a form: pure conversion between the stored config and the form
 * state. Keys the form does not show are kept as they are, so saving never drops them.
 */

export type Backend = "auto" | "cuda" | "vulkan" | "cpu";
export type MemoryMode = "refuse" | "warn" | "off";
export type LayersMode = "fit" | "all" | "fixed";

/** Context lengths the slider steps through (powers of two, the node's own range). */
export const CONTEXT_STEPS = [
  512, 1024, 2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144, 524288, 1048576,
];

/** GPU layers "all" (llama-server -ngl 999, as the node's own benchmark uses). */
export const ALL_LAYERS = 999;

export interface ContextEntry {
  model: string;
  length: number;
}

export interface BackendEntry {
  model: string;
  /** "" = the node's backend */
  backend: "" | "cuda" | "vulkan" | "cpu";
  layersMode: LayersMode;
  layers: number;
  /** null = off; a number = the expert weights of that many first layers stay in RAM */
  moeLayers: number | null;
  noHost: boolean;
  /** "" = llama.cpp's default (f16); keys and values alike */
  kvCacheType: KVCacheType;
  /**
   * The entry's other keys (cpu_tensors, lazy_mode, moe_cache_mib …) that the form has no field
   * for: kept as they are, so saving the form never drops them.
   */
  extra?: Record<string, unknown>;
}

/** The model_backends keys the form edits itself; everything else passes through as extra. */
const FORM_BACKEND_KEYS = new Set(["backend", "gpu_layers", "n_cpu_moe", "no_host", "kv_cache_type"]);

export type KVCacheType = "" | "f16" | "q8_0" | "q4_0";

export interface WatcherRule {
  kind: "process" | "path";
  value: string;
}

export interface NodeForm {
  backend: Backend;
  llamacppRelease: string;
  /** null = automatic (the node's own choice from its benchmark) */
  threads: number | null;
  /** null = the node's built-in default */
  defaultContext: number | null;
  /** null = the node's built-in maximum */
  maxContext: number | null;
  jinja: boolean;
  contexts: ContextEntry[];
  parallel: number;
  memoryMode: MemoryMode;
  /** 0 = automatic: the larger of 4096 MB and 12 % of the RAM */
  memoryReserveMb: number;
  /**
   * VRAM a load leaves free when llama.cpp fits the layers to the card (runner.fit_margin_mb,
   * --fit-target, #673); null = automatic (llama.cpp's 1024 MB; Topcoat's fit estimate 300 MB)
   */
  vramMarginMb: number | null;
  backends: BackendEntry[];
  graceSeconds: number;
  cooldownSeconds: number;
  rules: WatcherRule[];
}

type Json = Record<string, unknown>;

function obj(value: unknown): Json {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Json)
    : {};
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

const BACKENDS: Backend[] = ["auto", "cuda", "vulkan", "cpu"];

/** The form state for a stored config. Missing values take the node's documented defaults. */
export function formFromConfig(config: Json | null): NodeForm {
  const runner = obj(config?.runner);
  const watcher = obj(config?.watcher);
  const guard = obj(runner.memory_guard);
  const backend = BACKENDS.includes(runner.backend as Backend) ? (runner.backend as Backend) : "auto";
  const mode = guard.mode;
  return {
    backend,
    llamacppRelease: typeof runner.llamacpp_release === "string" ? runner.llamacpp_release : "",
    threads: num(runner.threads),
    defaultContext: num(runner.default_context_length),
    maxContext: num(runner.max_context_length),
    jinja: runner.jinja !== false,
    contexts: Object.entries(obj(runner.model_context_lengths)).map(([model, length]) => ({
      model,
      length: Number(length),
    })),
    parallel: num(runner.n_parallel) ?? 1,
    memoryMode: mode === "refuse" || mode === "warn" || mode === "off" ? mode : "refuse",
    memoryReserveMb: num(guard.reserve_mb) ?? 0,
    vramMarginMb: (num(runner.fit_margin_mb) ?? 0) > 0 ? num(runner.fit_margin_mb) : null,
    backends: Object.entries(obj(runner.model_backends)).map(([model, value]) => {
      const entry = obj(value);
      const layers = num(entry.gpu_layers);
      const layersMode: LayersMode =
        layers === null ? "fit" : layers >= ALL_LAYERS ? "all" : "fixed";
      return {
        model,
        backend:
          entry.backend === "cuda" || entry.backend === "vulkan" || entry.backend === "cpu"
            ? entry.backend
            : "",
        layersMode,
        layers: layers ?? 0,
        moeLayers: num(entry.n_cpu_moe),
        noHost: entry.no_host === true,
        kvCacheType:
          entry.kv_cache_type === "f16" ||
          entry.kv_cache_type === "q8_0" ||
          entry.kv_cache_type === "q4_0"
            ? entry.kv_cache_type
            : "",
        extra: Object.fromEntries(Object.entries(entry).filter(([k]) => !FORM_BACKEND_KEYS.has(k))),
      };
    }),
    graceSeconds: num(watcher.grace_seconds) ?? 5,
    cooldownSeconds: num(watcher.cooldown_seconds) ?? 60,
    rules: (Array.isArray(watcher.rules) ? watcher.rules : []).flatMap((rule): WatcherRule[] => {
      const r = obj(rule);
      if (typeof r.process === "string") return [{ kind: "process", value: r.process }];
      if (typeof r.path_prefix === "string") return [{ kind: "path", value: r.path_prefix }];
      return [];
    }),
  };
}

/** The stored config with the form's values written in. Other keys are kept as they are. */
export function applyForm(config: Json, form: NodeForm): Json {
  const runner: Json = { ...obj(config.runner) };
  runner.backend = form.backend;
  setOrDelete(runner, "llamacpp_release", form.llamacppRelease.trim() || null);
  setOrDelete(runner, "threads", form.threads);
  setOrDelete(runner, "default_context_length", form.defaultContext);
  setOrDelete(runner, "max_context_length", form.maxContext);
  runner.jinja = form.jinja;
  runner.n_parallel = form.parallel;
  runner.model_context_lengths = Object.fromEntries(
    form.contexts.filter((c) => c.model.trim()).map((c) => [c.model.trim(), c.length]),
  );
  const guard: Json = { ...obj(runner.memory_guard), mode: form.memoryMode };
  setOrDelete(guard, "reserve_mb", form.memoryReserveMb > 0 ? form.memoryReserveMb : null);
  runner.memory_guard = guard;
  setOrDelete(runner, "fit_margin_mb", form.vramMarginMb);
  runner.model_backends = Object.fromEntries(
    form.backends
      .filter((b) => b.model.trim())
      .map((b) => [b.model.trim(), backendEntry(b)] as const)
      .filter(([, entry]) => Object.keys(entry).length > 0),
  );

  const watcher: Json = { ...obj(config.watcher) };
  watcher.grace_seconds = form.graceSeconds;
  watcher.cooldown_seconds = form.cooldownSeconds;
  watcher.rules = form.rules
    .filter((r) => r.value.trim())
    .map((r) => (r.kind === "process" ? { process: r.value.trim() } : { path_prefix: r.value.trim() }));

  return { ...config, runner, watcher };
}

function backendEntry(b: BackendEntry): Json {
  const entry: Json = { ...(b.extra ?? {}) };
  if (b.backend) entry.backend = b.backend;
  if (b.layersMode === "all") entry.gpu_layers = ALL_LAYERS;
  if (b.layersMode === "fixed") entry.gpu_layers = b.layers;
  if (b.moeLayers !== null) entry.n_cpu_moe = b.moeLayers;
  if (b.noHost) entry.no_host = true;
  if (b.kvCacheType) entry.kv_cache_type = b.kvCacheType;
  return entry;
}

function setOrDelete(target: Json, key: string, value: unknown): void {
  if (value === null || value === undefined) delete target[key];
  else target[key] = value;
}

/**
 * Problems the form can see before the hub does. An empty list means the form may be saved;
 * the hub still validates against the schema.
 */
export function formProblems(form: NodeForm): string[] {
  const problems: string[] = [];
  if (form.llamacppRelease.trim() && !/^b[0-9]+$/.test(form.llamacppRelease.trim())) {
    problems.push("release");
  }
  // a model may have one row in each list: a context length and a placement
  for (const list of [form.contexts, form.backends]) {
    const seen = new Set<string>();
    for (const row of list) {
      const name = row.model.trim();
      if (!name) problems.push("emptyModel");
      else if (seen.has(name)) problems.push(`duplicate:${name}`);
      seen.add(name);
    }
  }
  for (const r of form.rules) {
    if (!r.value.trim()) problems.push("emptyRule");
  }
  return [...new Set(problems)];
}

/**
 * True when the change makes the node restart its runner (loaded models are unloaded, residents
 * loaded again). Keep in step with the node's `RunnerConfig.Equal`.
 */
export function restartNeeded(before: Json | null, after: Json): boolean {
  return placementKey(obj(before?.runner)) !== placementKey(obj(after.runner));
}

/** What a runner restart depends on, with the node's defaults for what is missing. */
function placementKey(runner: Json): string {
  const guard = obj(runner.memory_guard);
  return JSON.stringify([
    runner.type ?? null,
    runner.model_dirs ?? [],
    runner.part || null,
    runner.backend ?? "auto",
    runner.llamacpp_release || null,
    runner.threads || null,
    backendsKey(obj(runner.model_backends)),
    guard.mode ?? "refuse",
    guard.reserve_mb || null, // 0 = automatic, as without it
    runner.fit_margin_mb || null,
    runner.max_context_length || null,
  ]);
}

/** The placements without what changes nothing: the order of the keys, and "off" next to absent. */
function backendsKey(models: Json): unknown {
  const sorted = (o: Json) => Object.entries(o).sort(([a], [b]) => (a < b ? -1 : 1));
  return sorted(models).map(([model, entry]) => [
    model,
    sorted(obj(entry)).filter(([, value]) => value !== false && value !== ""),
  ]);
}
