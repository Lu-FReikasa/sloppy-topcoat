// The invented home lab of the README's pictures (readme-shots.mjs): English, with the placeholder names
// of CLAUDE.md. Only what a picture shows is written here; everything else a page asks for comes from
// the census data (census-data.mjs), which knows the shape of every answer.
import { fakeAnswer } from "./census-data.mjs";
import { JSON_ROUTES } from "./fake-hub.mjs";

const NOW = Date.now();
const ago = (minutes) => new Date(NOW - minutes * 60_000).toISOString();
const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const base = (path) => fakeAnswer(path, { lang: "en", look: "terminal" });

// --- machines ----------------------------------------------------------------------------------

const BIG = "qwen3-30b-a3b-q4_k_m";
const SMALL = "gemma-3-12b-q4_k_m";
const model = (name, gb, loaded) => ({ name, size_bytes: gb * 1e9, format: "gguf", loaded, vram_used_mb: loaded ? gb * 1050 : null, own: true });
const [ONLINE] = base("/api/nodes");
const machine = (n, name, o) => ({ ...ONLINE, id: uuid(n), name, agent_version: "0.2.21", addresses: [], ...o });
const NODES = [
  machine(1, "node-amd", {
    os: "windows", roles: ["gpu"], cpu: { model: "8-core desktop CPU", cores: 8, threads: 16 }, cpu_util: 14,
    ram_total_mb: 32768, ram_used_mb: 15200, disk_total_mb: 1900000, disk_free_mb: 820000,
    gpus: [{ index: 0, name: "AMD GPU 16 GB", vendor: "amd", vram_total_mb: 16384, vram_used_mb: 13900, gpu_util: 71 }],
    models: [model(BIG, 12, true), model(SMALL, 7, false)],
    loaded: [{ name: BIG, vram_used_mb: 12900, context_length: 32768, n_parallel: 1, port: 8601, backend: "vulkan" }],
  }),
  machine(2, "node-nvidia", {
    roles: ["gpu", "dev"], cpu: { model: "6-core server CPU", cores: 6, threads: 12 }, cpu_util: 32,
    ram_total_mb: 65536, ram_used_mb: 28400, disk_total_mb: 950000, disk_free_mb: 410000,
    gpus: [{ index: 0, name: "NVIDIA GPU 8 GB", vendor: "nvidia", vram_total_mb: 8192, vram_used_mb: 7300, gpu_util: 46 }],
    models: [model(SMALL, 7, true)],
    loaded: [{ name: SMALL, vram_used_mb: 7000, context_length: 16384, n_parallel: 2, port: 8601, backend: "cuda" }],
    runner: { type: "llamaserver", available: true, backend: "cuda", llamacpp_release: "b7000" },
  }),
  machine(3, "tools-docker", {
    roles: ["tools"], cpu: { model: "4 virtual cores", cores: 4, threads: 4 }, cpu_util: 9, ram_total_mb: 16384, ram_used_mb: 9100,
    disk_total_mb: 240000, disk_free_mb: 96000, gpus: [], models: [], loaded: [], runner: null,
  }),
];
const wave = (mid, swing, i, phase) => Math.max(0, Math.min(100, Math.round(mid + swing * Math.sin(i / 7 + phase) + swing * 0.4 * Math.sin(i / 2.3 + phase))));
const METRICS = {
  window_seconds: 1800,
  nodes: Object.fromEntries(NODES.map((n, k) => [n.id, Array.from({ length: 90 }, (_, i) => ({
    t: Math.round(NOW / 1000) - (89 - i) * 20, ram_used_mb: n.ram_used_mb, cpu_util: wave(n.cpu_util, 8, i, k),
    gpu_util: n.gpus.length ? wave(n.gpus[0].gpu_util, 17, i, k + 1) : null, vram_used_mb: n.gpus[0]?.vram_used_mb ?? null,
  }))])),
};
const place = (key, kind, nodes, host = null) => ({ key, name: key, kind, host, configured: true, nodes });
const MACHINES = {
  machines: [place("node-amd", "physical", ["node-amd"]), place("node-nvidia", "physical", ["node-nvidia"]), place("docker", "vm", ["tools-docker"], "node-nvidia")],
  node_machine: { "node-amd": "node-amd", "node-nvidia": "node-nvidia", "tools-docker": "docker" },
  assign: {},
};
const ACTIVITY = {
  nodes: NODES.map((n, i) => ({
    name: n.name, state: "available", compute: i < 2, tool_calls_running: [], tool_calls: [], node_work: [], waiting: [],
    queued: { chat: 0, answer: 0, idle: 0 },
    work: [[{ kind: "chat", model: BIG, seconds: 6 }], [{ kind: "background", model: SMALL, seconds: 48 }], []][i].map((w) => ({ ...w, node: n.name })),
  })),
  roles: [], background_nodes: ["node-nvidia"], digest: { running: 0, waiting: 0 }, pool_waiting: [],
};

// --- a conversation with a check of a server ---------------------------------------------------

const say = (id, role, content, minutes, o = {}) => ({
  ...JSON_ROUTES["/api/conversations/long"].messages[1], id, role, content, model: BIG, node: "node-amd", created_at: ago(minutes),
  prompt_hash: null, persona_ref: null, memory_refs: [], kind: "say", ...o,
});
const TASK = uuid(170);
const evidence = (ref, capability, input, excerpt) => ({ ref, tag: "live", node: "tools-docker", capability, input, excerpt, truncated: false });
const REPORT = {
  version: 1, task_id: TASK, status: "done", incomplete: false, incomplete_reason: null, calls: 3,
  summary: "The container photos was killed three times last night because it reached its memory limit.",
  findings: [
    { claim: "The kernel ended the process at 02:14, 02:31 and 02:52 (out of memory).", tag: "live", evidence: ["E1"] },
    { claim: "The limit is 1 GB; the nightly import needs about 1.6 GB.", tag: "live", evidence: ["E2", "E3"] },
  ],
  assumptions: [],
  proposal: { text: "Raise the memory limit of photos to 2 GB and restart it.", impact: "photos is away for about ten seconds.", rollback: "Set the limit back to 1 GB.", advice_only: true },
  evidence: [
    evidence("E1", "docker.logs", { container: "photos" }, "02:14:07 worker exited: out of memory"),
    evidence("E2", "docker.inspect", { container: "photos" }, "Memory: 1073741824"),
    evidence("E3", "logs.search", { query: "photos import" }, "import peak rss 1.6G"),
  ],
  notes: [],
};
const TALK = [
  say(1, "user", "Why did the photo server restart last night?", 9),
  say(2, "assistant", "Let me look at the container and its logs.", 9, { duration_ms: null, completion_tokens: null }),
  say(3, "assistant", "card", 8, { kind: "report", report: REPORT, agent_task_id: TASK }),
  say(4, "assistant", "It ran out of memory during the nightly import, three times. The limit is 1 GB and the import needs about 1.6 GB, so 2 GB would leave some room.\n\nI have not changed anything. Shall I prepare the change for you to confirm?", 8, { agent_task_id: TASK }),
];
const conversation = (id, title, minutes, count) => ({ ...JSON_ROUTES["/api/conversations"][1], id, title, created_at: ago(minutes), updated_at: ago(minutes), message_count: count, application: "chat", open: true, pinned: false, done_at: null });
const TALKS = [
  conversation("photos", "Photo server restarts", 8, 4),
  conversation("c2", "Compare backup tools", 75, 12),
  conversation("c3", "Setlist for Saturday", 190, 8),
  conversation("c4", "Reverse proxy for the wiki", 1500, 16),
];

// --- a case with its board ---------------------------------------------------------------------

const TREE = `/api/project/projects/${uuid(102)}`;
const { project: PROJECT, nodes: [TOPIC, ENTRY] } = base(TREE);
const project = (n, title, o = {}) => ({ ...PROJECT, id: uuid(n), title, parent_id: null, favorite: false, ...o });
const CASES = [
  project(101, "Home lab"),
  project(102, "Backups that restore", { parent_id: uuid(101), description: "Every machine is backed up at night, and a restore is tried once a month." }),
  project(105, "Move to the new switch", { parent_id: uuid(101) }),
  project(103, "Band"),
  project(104, "Inbox", { inbox: true }),
];
const POINTS = [
  ["todo", "Write down how a restore works", 2], ["todo", "Alert when a backup is older than two days", 3], ["todo", "Try a full restore on a spare disk", 1],
  ["in_progress", "Compare three backup tools", 2, "research"], ["in_progress", "List what each machine must keep", 2],
  ["in_review", "Check free space on every machine", 3, "admin"], ["in_review", "Script for the database dump", 2, "dev"],
  ["blocked", "Order a second disk", 1],
  ["done", "Name one place for all backups", 2], ["done", "Turn on snapshots", 3], ["done", "Collect the old scripts", 4],
];
const POINT_NODES = [
  { ...TOPIC, id: uuid(200), number: "1", ref: "Backups 1", title: "Plan" },
  ...POINTS.map(([status, title, priority, application], i) => ({
    ...ENTRY, id: uuid(201 + i), parent_id: uuid(200), number: `1.${i + 1}`, ref: `Backups 1.${i + 1}`, title, status, priority, body: "",
    due_at: i % 4 === 1 ? ago(-4000 - i * 900) : null, application: application ?? null,
  })),
];

// --- a sheet, its words written for this picture -------------------------------------------------

const line = (...parts) => ({ segments: parts.map(([chord, text]) => ({ chord, text })) });
const SONG = { title: "Lamp in the Rack", artist: "The Placeholders", instrument: "guitar", key: "G" };
const SECTIONS = [
  { index: 0, kind: "verse", label: "Verse 1", repeat_of: null, lines: [
    line(["G", "Little green lamp in the "], ["D", "corner tonight"]),
    line(["Em", "Counting the hours by "], ["C", "blinking its light"])] },
  { index: 1, kind: "chorus", label: "Chorus", repeat_of: null, lines: [
    line(["C", "Hum with me, "], ["G", "hum with me low"]),
    line(["Am", "All of the fans know the "], ["D", "way that we go"])] },
  { index: 2, kind: "verse", label: "Verse 2", repeat_of: null, lines: [
    line(["G", "Somebody tripped on the "], ["D", "cable again"]),
    line(["Em", "Back in a minute, or "], ["C", "maybe in ten"])] },
  { index: 3, kind: "chorus", label: "Chorus", repeat_of: 1, lines: [] },
];
const sheet = (n, title, artist, key, capo) => ({
  id: uuid(n), title, artist, instrument: "guitar", key, capo, capo_view: true, view_transpose: 0, version_note: "", version: 1, sources: 2,
  report_id: null, updated_at: ago(3000), created_at: ago(9000),
});
const SHEET = sheet(700, SONG.title, SONG.artist, "G", 0);

// --- the overview --------------------------------------------------------------------------------

const waiting = (n, kind, application, title, minutes, o = {}) => ({ kind, ref_id: uuid(n), title, summary: "", application, created_at: ago(minutes), expires_at: null, akte: null, open: {}, ...o });
const done = (n, application, title, minutes) => ({
  id: uuid(n), application, kind: "task_done", title, summary: "", ref: {}, urgent: false, unresolved: false, read: false, created_at: ago(minutes), read_at: null, resolved_at: null,
});
const CASE_REF = { id: uuid(102), title: "Backups that restore" };
const RESTART = {
  id: uuid(300), task_id: TASK, node: "tools-docker", kind: "docker_restart", capability: "docker.restart", input: { container: "photos" },
  reason: "The container hangs since the last import.", effect: "Restarts the container photos.", who_notices: "Everyone who looks at photos right now.",
  way_back: "None needed: the container starts with the same settings.", preview: "", evidence: [], status: "pending", expires_at: ago(-50), created_at: ago(6), decided_at: null, result: null,
};
const OVERVIEW = {
  waiting: [
    waiting(300, "proposal", "admin", "tools-docker: restart the container photos", 6, { proposal: RESTART, expires_at: ago(-50) }),
    waiting(301, "change_set", "project", "Backups that restore: 3 new entries, 1 change", 40, { akte: CASE_REF }),
    waiting(302, "fix", "dev", "Roll out the fix for 2.4 The window jumps when the archive opens", 95),
  ],
  notices: [],
  suggestions: [waiting(303, "memory_proposal", "chat", "Remember this: “Backups run at two in the morning”", 200)],
  done: [done(310, "research", "Compare three backup tools", 30), done(311, "admin", "Free space checked on every machine", 130), done(312, "dev", "Script for the database dump", 260)],
  reports: [],
};
const running = (n, kind, application, title, minutes, nodes) => ({
  kind, ref_id: uuid(n), title, application, since: ago(minutes), nodes, reason: null, akte: null, open: {}, stop: { kind: "task", id: uuid(n) },
});
const RUNNING = {
  running: [running(320, "program", "research", "Which switch fits a rack of 25 cm?", 4, ["node-nvidia"])],
  machines: [{ name: "node-amd", state: "available", models: [BIG], busy: false }, { name: "node-nvidia", state: "available", models: [SMALL], busy: true }],
};

const EMPTY_PROJECT = {
  views: [], change_sets: [], nodes: [], events: [], versions: [], labels: [], chains: [], mandates: [], fixes: [], iterations: [], projects: [], items: [],
  relations: [], templates: [], reminders: [], stale_change_sets: 0, total: 0, next_after: null,
};
const DATA = {
  "/api/me": { id: uuid(1), name: "Alex", role: "admin", language: "en" },
  "/api/nodes": NODES,
  "/api/nodes/metrics": METRICS,
  "/api/machines": MACHINES,
  "/api/activity": ACTIVITY,
  "/api/conversations": TALKS,
  "/api/conversations/photos": { ...TALKS[0], messages: TALK },
  "/api/conversations/photos/background": { state: "idle" },
  "/api/project/projects": { ...base("/api/project/projects"), projects: CASES },
  ...Object.fromEntries(CASES.map((p) => [`/api/project/projects/${p.id}`, { project: p, nodes: p.id === uuid(102) ? POINT_NODES : [] }])),
  "/api/sheets": { sheets: [SHEET, sheet(701, "Copper Lights", "The Placeholders", "E", 2), sheet(702, "Distant Tide", "Example Band", "Am", 0)] },
  "/api/sheets/setlists": { setlists: [] },
  "/api/sheets/research": { jobs: [] },
  [`/api/sheets/${SHEET.id}`]: {
    ...SHEET, source_list: [], checks: [], corrections: [], verse_choice: null,
    view: {
      ...SONG, key_estimated: false, shown_key: "G", capo: 0, capo_view: true, transpose: 0, original_key: "G", chordpro: "",
      flow: SECTIONS.map(({ lines: _lines, ...s }) => s), sections: SECTIONS,
    },
  },
  [`/api/sheets/${SHEET.id}/history`]: { versions: [] },
  "/api/overview": OVERVIEW,
  "/api/overview/running": RUNNING,
  "/api/overview/count": { waiting: OVERVIEW.waiting.length, notices: 0 },
};

/** Nothing in the lists of an answer: a chat without orders, notes, filings and second looks. */
const quiet = (answer) => {
  if (Array.isArray(answer)) return [];
  return Object.fromEntries(Object.entries(answer ?? {}).map(([k, v]) => [k, Array.isArray(v) ? [] : v && typeof v === "object" ? {} : v]));
};

/** The answer to a GET of the GUI; `desktop` is what stands on the person's desktop. */
export function readmeAnswer(path, { look, desktop }) {
  if (path === "/api/ui/bootstrap") {
    const boot = base(path);
    return { ...boot, prefs: { ...boot.prefs, look, desktop } };
  }
  if (path in DATA) return DATA[path];
  if (path.startsWith("/api/conversations/photos/")) return quiet(base(path));
  if (path.startsWith("/api/project/")) return EMPTY_PROJECT;
  return base(path);
}

/** The addresses the pictures open. */
export const CASE_ID = uuid(102);
export const SHEET_ID = SHEET.id;
