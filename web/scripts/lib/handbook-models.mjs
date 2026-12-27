// What the pictures of the settings sections about models show: the pools and house models of the invented
// nodes, the table of applications, the ratings of the bench, the chat policy and one flow. The answers have
// the shape and the limits of hub/src/topcoat_hub/api/scheduling.py, bench/ and blocks/.
const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

const BIG = "qwen3-30b-a3b-q4_k_m";
const SMALL = "gemma-3-12b-q4_k_m";
const EMBED = "bge-m3";

const WORDS = {
  en: { flow: "Answer, check, improve" },
  de: { flow: "Antworten, prüfen, verbessern" },
};

// --- distribution -------------------------------------------------------------------------------

const model = (name, gb, loaded, more) => ({
  name, loaded, available: true, kinds: ["chat"], kinds_source: "gguf", capabilities: { tools: null, embedding: null }, profile: {},
  size_mb: Math.round(gb * 954), tps: null, tags: [], kinds_found: more?.kinds ?? ["chat"], kinds_found_source: more?.kinds_source ?? "gguf", ...more,
});
const big = (loaded, tps) => model(BIG, 12, loaded, { capabilities: { tools: true, embedding: null }, tps, tags: ["chat", "qwen3moe", "30B", "A3B", "moe", "Q4_K_M", "40k ctx"] });
const small = (loaded, tps, more) => model(SMALL, 7, loaded, { tps, tags: ["chat", "gemma3", "12B", "Q4_K_M", "128k ctx"], ...more });
const embed = (loaded) => model(EMBED, 0.6, loaded, { kinds: ["embedding"], kinds_source: "proven", capabilities: { tools: null, embedding: true }, tags: ["embedding", "bert", "8k ctx"] });

const POOLS = {
  nodes: [
    { node: "node-amd", node_id: uuid(1), connected: true, restricted: true, max_loaded: 1, house: BIG, house_rank: 1, worker: false, on_demand: false, models: [small(false, 31.4, { available: false }), big(true, 42.6)] },
    { node: "node-nvidia", node_id: uuid(2), connected: true, restricted: false, max_loaded: 2, house: SMALL, house_rank: 2, worker: true, on_demand: false, models: [embed(true), small(true, 27.8)] },
  ],
  default_model: BIG,
};

const families = (...models) => models.map((m) => `family:${m.replace(/-(q\d|iq\d|mxfp4|f16).*$/i, "").toLowerCase()}`).sort();
const NODES = [
  { id: uuid(1), name: "node-amd", state: "available", connected: true, kind: "compute", loaded: [BIG], models: [SMALL, BIG], families: families(SMALL, BIG) },
  { id: uuid(2), name: "node-nvidia", state: "available", connected: true, kind: "compute", loaded: [EMBED, SMALL], models: [EMBED, SMALL], families: families(SMALL) },
  { id: uuid(3), name: "tools-docker", state: "available", connected: true, kind: "tools", loaded: [], models: [], families: [] },
];

const KEYS = ["chat", "research", "dev", "admin", "project", "voice", "check", "background", "api", "embed"];
function table() {
  const free = (name, node) => ({ model: name, node, reason: `the first house model that can take it now (${node})`, why: "first_free_house", why_args: { node } });
  const preview = Object.fromEntries(KEYS.map((key) => [key, free(BIG, "node-amd")]));
  preview.background = free(SMALL, "node-nvidia");
  preview.api = { model: null, node: null, reason: "requests of the /v1 gateway name their model", why: "api", why_args: {} };
  preview.embed = { model: null, node: "node-nvidia", reason: "embeddings go to the nodes of this row, else the workers first, then the rest", why: "embed", why_args: {} };
  return {
    keys: KEYS, system_keys: ["check", "background", "api", "embed"], channel_keys: ["voice"], priorities: ["high", "normal", "low"],
    rows: { chat: { priority: "high", nodes: ["node-amd", "node-nvidia"] }, research: { priority: "normal", nodes: ["node-amd", "node-nvidia"] }, background: { priority: "low", nodes: ["node-nvidia"] } },
    preview, house_rows: KEYS.filter((k) => k !== "api" && k !== "embed"),
  };
}

// --- the bench ----------------------------------------------------------------------------------

const SUITES = [
  ["answer", "Short answers", "answer", 8, 1], ["json", "Structured output (JSON)", "extract", 10, 2], ["review", "Spotting a wrong statement", "review", 6, 1],
  ["instruct", "Following instructions", "answer", 8, 2], ["reason", "Reasoning with numbers", "answer", 10, 2], ["context", "Facts in a long text", "answer", 8, 2],
  ["tools", "Choosing and filling a tool call", "tools", 8, 2], ["german", "German", "answer", 6, 1], ["review2", "Spotting subtle errors", "review", 16, 2],
].map(([key, title, fn, cases, version]) => ({ key, title, function: fn, version, cases }));

const RUNS = [
  { n: 960, model: BIG, node: "node-amd", tps: 42.1, hours: 26, passed: { answer: 8, json: 9, tools: 8, german: 6 } },
  { n: 961, model: SMALL, node: "node-nvidia", tps: 27.5, hours: 50, passed: { answer: 7, json: 8, tools: 5, german: 6 } },
];
const suite = (key) => SUITES.find((s) => s.key === key);
const result = (run, key) => ({ suite: key, score: run.passed[key] / suite(key).cases, passed: run.passed[key], total: suite(key).cases, tps: run.tps });
const ratings = RUNS.flatMap((run) => Object.keys(run.passed).map((key) => ({
  ...result(run, key), model: run.model, node: run.node, variant: "", function: suite(key).function, version: suite(key).version, current: true,
  failed: [], at: ago(run.hours), run_id: uuid(run.n),
})));
const runs = RUNS.map((run) => ({
  run_id: uuid(run.n), model: run.model, node: run.node, suites: Object.keys(run.passed), variant: "", status: "done",
  started_at: ago(run.hours + 0.2), finished_at: ago(run.hours), progress: {}, results: Object.keys(run.passed).map((key) => result(run, key)), error: null,
}));
const VARIANTS = [
  ["", {}], ["nothink", { chat_template_kwargs: { enable_thinking: false } }], ["think-low", { reasoning_effort: "low" }],
  ["think-high", { reasoning_effort: "high" }], ["cold", { temperature: 0 }], ["warm", { temperature: 0.7 }],
].map(([key, extra]) => ({ name: key || "default", key, extra }));

// --- a flow -------------------------------------------------------------------------------------

const CATALOGUE = {
  types: ["text", "texts", "verdict", "compare", "bool"],
  blocks: {
    ask: { required: ["prompt", "out"], optional: ["system", "pick", "max_tokens", "temperature", "think", "as", "role", "on_fail", "schema", "max_items"] },
    check: { required: ["in", "out"], optional: ["question", "pick", "think", "lint", "decides", "max_tokens"] },
    compare: { required: ["in", "out"], optional: ["mode", "rule", "pick", "think"] },
    revise: { required: ["draft", "out"], optional: ["issues", "instruction", "pick", "think", "max_tokens", "schema"] },
    stop: { required: [], optional: ["reason"] },
  },
  compare_modes: ["pick", "merge", "flag"], ranks: ["best", "fastest", "largest", "loaded", "rated"], suites: SUITES.map((s) => s.key),
  hooks: ["claims", "max_calls", "repeat_guard", "second_reader", "stall_guard", "step_check"], hook_booleans: ["step_check", "claims", "second_reader"],
  hook_numbers: { repeat_guard: [1, 20], stall_guard: [0, 50], max_calls: [1, 60] },
  applications: ["chat", "research", "dev", "admin", "project"], depths: ["quick", "default", "thorough"],
};
function flows(say) {
  const own = {
    name: "answer_checked", title: say.flow, inputs: { question: "text" },
    stack: [
      { b: "ask", prompt: "{{question}}", pick: { rank: "best" }, out: "draft" },
      { b: "check", in: "draft", question: "question", out: "verdict" },
      { b: "revise", draft: "draft", issues: "verdict", out: "result" },
    ],
  };
  return [{ name: own.name, title: own.title, inputs: own.inputs, program: own, builtin: false, serves: [] }];
}

// --- how the chat answers -----------------------------------------------------------------------

const LEVELS = ["fast", "balanced", "thorough"];
const effort = (...values) => ({ effort: Object.fromEntries(LEVELS.map((level, i) => [level, values[i]])) });
const POLICY = { max_tool_calls: effort(12, 16, 30), time_budget: effort(60, 180, 600), second_look: effort(false, false, true) };
const CHAT_POLICY = {
  policy: POLICY,
  levels: Object.fromEntries(LEVELS.map((level) => [level, { ...Object.fromEntries(Object.entries(POLICY).map(([key, value]) => [key, value.effort[level]])), recall: true, write_memory: true, node: "" }])),
  numbers: { max_turns: [1, 100], max_tool_calls: [1, 100], time_budget: [10, 1800] },
};

/** The answers of the hub in one language. */
export function modelsIn(lang) {
  return {
    "/api/scheduling": { nodes: NODES, paused_until: null, embedding_model: "", embedding_choices: [EMBED], customised: true, history: [] },
    "/api/scheduling/pools": POOLS,
    "/api/scheduling/applications": table(),
    "/api/scheduling/policy-history": { changes: [] },
    "/api/scheduling/chat-policy": CHAT_POLICY,
    "/api/agent/settings": { tool_modes: {}, default_tool_mode: "auto", modes: ["auto", "native", "json"] },
    "/api/bench/suites": SUITES,
    "/api/bench/variants": VARIANTS,
    "/api/bench/ratings": ratings,
    "/api/bench/runs": runs,
    "/api/bench/suggestion": { suggestion: null },
    "/api/blocks/programs": flows(WORDS[lang]),
    "/api/blocks/catalogue": CATALOGUE,
  };
}
