// The faked hub of the GUI census (gui-census.mjs): an answer for every GET the GUI can send.
// Three sources, the first that knows the path wins:
// 1. the data below: an Akte as large as a real one, a machine that is offline, long names;
// 2. the answers of the layout checks (fake-hub.mjs);
// 3. a sample built from the hub's API contract (proto/api/openapi.json), so a page that is new or
//    asks for something else than yesterday gets an answer of the right shape without a change here.
// Everything is invented. Texts a person would have written are German, whatever the GUI's language.
import { readdirSync, readFileSync } from "node:fs";
import { JSON_ROUTES } from "./fake-hub.mjs";

const repo = new URL("../../../", import.meta.url);
const read = (path) => readFileSync(new URL(path, repo), "utf8");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const NOW = Date.now();
const ago = (minutes) => new Date(NOW - minutes * 60_000).toISOString();

// --- 3: samples from the contract ------------------------------------------------------------------

const SAMPLE_TITLES = [
  "Die Tarife der drei Anbieter noch einmal vergleichen und jede Abweichung mit Fundstelle notieren",
  "Speicher von node-amd prüfen",
  "Angebot für die Heizung",
];
const isUuid = (name) => name === "id" || name.endsWith("_id");

/** A text that fits the name of its field; `i` counts the rows of a list. */
function sampleText(name, schema, i) {
  if (schema.format === "uuid" || isUuid(name)) return uuid(700 + i);
  if (schema.format === "date-time" || /(_at|_seen|_until|^ts|^since|^at|^day)$/.test(name)) return ago(45 + i * 700);
  if (/node/.test(name)) return ["node-amd", "node-nvidia"][i % 2];
  if (/model/.test(name)) return "qwen3.6-35b-a3b-mit-einem-langen-namen-q4_k_m";
  if (/(url|link)$/.test(name)) return "https://hub.example.lan/seite";
  if (/(path|file|folder)$/.test(name)) return `/srv/daten/unterlagen/heizung-${i + 1}.md`;
  if (/(version|sha|digest|hash|commit)$/.test(name)) return `0.31.${i}`;
  if (/^(status|state)$/.test(name)) return "done";
  if (/^(key|kind|role|application|app|lang|language|code)$/.test(name)) return ["chat", "admin", "dev"][i % 3];
  if (/^(title|text|question|summary|claim|subject|query|goal|reason|description)$/.test(name))
    return SAMPLE_TITLES[i % SAMPLE_TITLES.length];
  return `Beispiel ${i + 1}`;
}

/** A value for a JSON schema: what the contract requires, optional fields left out, three rows per
 *  list. A field the contract leaves open is empty. Pure. */
export function sample(schema, schemas, name = "", i = 0, seen = []) {
  if (schema.$ref) {
    const ref = schema.$ref.split("/").pop();
    if (seen.includes(ref)) return null;
    return sample(schemas[ref], schemas, name, i, [...seen, ref]);
  }
  if ("const" in schema) return schema.const;
  if (schema.enum) return schema.enum[i % schema.enum.length];
  if (schema.anyOf) {
    const known = schema.anyOf.find((s) => s.type !== "null" && (s.$ref || s.type));
    // an error is the exception, not the rule
    return known && !/error|cancel|trashed|problem/.test(name) ? sample(known, schemas, name, i, seen) : null;
  }
  switch (schema.type) {
    case "object": {
      const need = new Set(schema.required ?? []);
      return Object.fromEntries(
        Object.entries(schema.properties ?? {})
          .filter(([k]) => need.has(k))
          .map(([k, v]) => [k, sample(v, schemas, k, i, seen)]),
      );
    }
    case "array": {
      const row = schema.items ?? {};
      // rows of a shape nobody described cannot be made up
      if (!row.$ref && (!row.type || (row.type === "object" && !row.properties))) return [];
      const rows = [0, 1, 2].map((n) => sample(row, schemas, name, n, seen)).filter((r) => r !== null);
      return row.type === "string" ? [...new Set(rows)] : rows;
    }
    case "string":
      return sampleText(name, schema, i);
    case "integer":
      return Math.max(schema.minimum ?? 0, 3 + i);
    case "number":
      return Math.max(schema.minimum ?? 0, 0.5);
    case "boolean":
      return false;
    default:
      return null;
  }
}

const contract = JSON.parse(read("proto/api/openapi.json"));
const OPERATIONS = Object.entries(contract.paths)
  .filter(([, o]) => o.get)
  .map(([path, o]) => ({
    // a fixed path before one with a parameter (`/sheets/research` is no sheet)
    params: (path.match(/\{/g) ?? []).length,
    re: new RegExp(`^${path.replace(/[.]/g, "\\.").replace(/\{[^}]+\}/g, "[^/]+")}$`),
    schema: o.get.responses?.["200"]?.content?.["application/json"]?.schema,
  }))
  .sort((a, b) => a.params - b.params);

function fromContract(path) {
  const op = OPERATIONS.find((o) => o.re.test(path));
  if (!op?.schema) return undefined;
  return sample(op.schema, contract.components.schemas);
}

// --- 1: data as in daily use -----------------------------------------------------------------------

/** The programs the hub ships (hub/src/topcoat_hub/ui/seeds.py), so the census has the navigation of
 *  today, not a copy of it. */
export function readPrograms(source) {
  const list = source.slice(source.indexOf("BUILTIN_TEMPLATES")).replace(/^\s*#.*$|\s{2}#\s.*$/gm, "");
  const re = /_program\(\s*"([\w-]+)",\s*(\d+),\s*"([^"]*)",\s*"([^"]*)",\s*(\d+),\s*\[([^\]]*)\]([\s\S]*?)(?=_program\(|\n\]|$)/g;
  return [...list.matchAll(re)].map(([, key, rev, title, icon, position, modules, rest]) => ({
    key,
    title,
    title_key: /title_key="([^"]+)"/.exec(rest)?.[1] ?? `workspace.${key}`,
    icon,
    position: Number(position),
    modules: [...modules.matchAll(/"([^"]+)"/g)].map((m) => m[1]),
    open: null,
    agent: { tool_scope: { nodes: null, groups: null, internet: null }, flow: null, persona: null, model_role: null },
    requires_role: null,
    builtin: true,
    rev: Number(rev),
  }));
}

const PROGRAMS = readPrograms(read("hub/src/topcoat_hub/ui/seeds.py"));
if (!PROGRAMS.length) throw new Error("census-data: no programs found in hub/src/topcoat_hub/ui/seeds.py");
const MODULES = JSON.parse(read("proto/ui/modules.json")).modules.map((m) => ({ needs: null, ...m, allowed: true }));

const MODEL = "qwen3.6-35b-a3b-mit-einem-langen-namen-q4_k_m";
const machine = (n, name, o = {}) => ({
  ...fromContract("/api/nodes")[0],
  id: uuid(n),
  name,
  state: "available",
  connected: true,
  agent_version: "0.2.29",
  os: "linux",
  arch: "amd64",
  roles: ["gpu", "dev"],
  addresses: ["10.0.0.11"],
  capabilities: ["docker.ps", "docker.logs", "host.read", "logs.search", "node.update"],
  allowed_actions: ["docker.restart"],
  cpu: { model: "Beispiel-CPU 16-Core Processor", cores: 16, threads: 32 },
  cpu_util: 12,
  ram_total_mb: 65536,
  ram_used_mb: 41000,
  disk_total_mb: 1900000,
  disk_free_mb: 133000,
  gpus: [{ index: 0, name: "Beispiel-GPU XTX 24 GB", vendor: "amd", vram_total_mb: 24576, vram_used_mb: 21900, gpu_util: 64 }],
  gpu_problem: null,
  models: [MODEL, "bge-m3", "gemma-4-26b-a4b-it-q4_k_m"].map((m, i) => ({ name: m, size_bytes: 21e9 / (i + 1), format: "gguf", loaded: i === 0, vram_used_mb: i ? null : 21000, own: true })),
  loaded: [{ name: MODEL, vram_used_mb: 21000, context_length: 32768, n_parallel: 2, port: 8601, backend: "vulkan" }],
  loading: [],
  runner: { type: "llamaserver", available: true, backend: "vulkan", llamacpp_release: "b7000" },
  network: [],
  parts: [],
  voice: null,
  last_seen: ago(0),
  ...o,
});
const MACHINES = [
  machine(1, "node-amd"),
  machine(2, "node-nvidia", { state: "offline", connected: false, loaded: [], last_seen: ago(4000), addresses: ["10.0.0.12"] }),
  machine(3, "vm-docker-mit-einem-langen-namen", { roles: ["tools"], gpus: [], models: [], loaded: [], runner: null, addresses: ["10.0.0.13"] }),
];

const LONG = "Die Übersetzungen der Einstellungsseite gegenlesen und jede Abweichung vom Glossar mit Fundstelle in die Liste eintragen";
const STATUSES = ["todo", "in_progress", "in_review", "blocked", "done"];
const [TREE_PROJECT, TREE_NODE] = (({ project, nodes }) => [project, nodes[0]])(fromContract(`/api/project/projects/${uuid(0)}`));
const akte = (n, title, o = {}) => ({
  ...TREE_PROJECT, id: uuid(n), title, description: "", status: "active", scope: {}, parent_id: null, color: null, identifier: null, ...o,
});
const AKTEN = [
  akte(101, "Entwicklung"),
  akte(102, "Topcoat", { parent_id: uuid(101), favorite: true }),
  akte(103, "Wärmepumpe und Heizkreise im Altbau: Angebote, Tarife und Förderung"),
  akte(104, "Eingang", { inbox: true }),
];
const entry = (n, number, title, o = {}) => ({
  ...TREE_NODE, id: uuid(n), project_id: uuid(102), number, ref: `Topcoat ${number}`, title, parent_id: null, kind: "task",
  report_kind: null, body: "", status: "todo", depends_on: [], answer: null, answered_at: null, color: null, current: true, done_at: null,
  start_at: null, due_at: null, end_at: null, estimate_minutes: null, percent_done: 0, progress: 0, repeat_rule: null,
  supersedes_id: null, as_of: null, origin_app: null, trashed_at: null, ...o,
});
const OPEN_CARD = uuid(204);
const ENTRIES = [
  entry(200, "1", "Übersetzungen", { kind: "topic", status: null }),
  ...Array.from({ length: 84 }, (_, i) =>
    entry(201 + i, `1.${i + 1}`, i % 3 === 0 ? `${LONG} (${i + 1})` : `Punkt ${i + 1}: Texte prüfen`, {
      parent_id: uuid(200),
      status: STATUSES[i % STATUSES.length],
      priority: i % 6,
      due_at: i % 4 === 0 ? ago(-9000) : null,
      ...(i % 5 === 3 ? { application: "admin", body: "node-nvidia ist offline, der Auftrag wartet." } : {}),
    }),
  ),
  entry(300, "2", "Dokumentation", { kind: "topic", status: null }),
  entry(301, "2.1", "Notiz zum Build", { parent_id: uuid(300), kind: "report", report_kind: "note", status: null }),
];

const SONG = {
  title: "Ein ziemlich langer Liedtitel, der in schmalen Spalten umbricht", artist: "Beispielband mit langem Namen", instrument: "guitar", key: "D",
};
const songLine = (a, b) => ({ segments: [{ chord: a, text: "Walking down the " }, { chord: b, text: "road tonight" }] });
const verse = (index, kind, label, lines) => ({ index, kind, label, repeat_of: null, lines });
const BODY = `# Angebote für die Wärmepumpe\n\n${"Drei Anbieter haben geantwortet, zwei nennen einen festen Termin. ".repeat(4)}\n\n| Anbieter | Preis | Termin |\n|---|---:|---|\n| Beispiel Nord | 21.400 € | März |\n| Beispiel Süd | 19.900 € | offen |\n\n## Offen\n\n- Förderung klären\n- Heizkreise messen\n`;

/** What the contract leaves open (an object without fields, a status that is only "a string"), by
 *  path: the page behind it needs more than the shape. */
const DETAILS = [
  [/^\/api\/inbox$/, (d) => ({
    counts: { unread: 3, urgent: 1, applications: { research: 2, admin: 1 } },
    items: d.items.map((x, i) => ({
      ...x, application: ["admin", "research", "project"][i], kind: ["proposal", "task_done", "task_failed"][i],
      group: ["decide", "results", "errors"][i], urgent: i === 0, unresolved: i === 0, read_at: null, resolved_at: null,
    })),
  })],
  [/^\/api\/conversations\/[^/]+\/checks$/, (d) =>
    d.slice(0, 1).map((c) => ({
      ...c, message_id: 40, verdict_state: "done",
      parts: c.parts.map((p, i) => ({ ...p, kind: ["second_look", "research", "admin"][i], state: ["done", "running", "failed"][i], review: null, withheld: [] })),
    }))],
  [/^\/api\/handovers(\/[^/]+)?$/, (d) => {
    const one = (h, i = 0) => ({
      ...h, status: ["proposed", "sent", "done"][i], class: ["public", "sensitive", "critical"][i], from_application: "chat", to_application: "research",
      dossier: { question: LONG, context: [{ role: "user", text: "Was kostet die Wärmepumpe?" }], asked: LONG, expected: "Eine Tabelle", withheld: [] },
    });
    return d.handovers ? { handovers: d.handovers.map(one) } : one(d);
  }],
  [/^\/api\/agent\/tasks\/[^/]+$/, (d) => ({
    ...d, kind: "single", status: "done", stop_reason: null, children: [], proposals: [],
    diagnosis: {
      summary: "Der Container web wurde wegen Speicher beendet.", notes: [], assumptions: [], proposal: null,
      findings: [{ claim: "Der Kernel hat den Prozess beendet, weil das Speicherlimit erreicht war.", tag: "live", evidence: ["E1"] }],
    },
    evidence: [{ ref: "E1", tag: "live", source: { node: "node-amd", capability: "docker.logs", input: { container: "web" }, at: ago(50) }, excerpt: "worker 1: out of memory\n".repeat(20), bytes: 480, created_at: ago(50) }],
    steps: d.steps.map((x, i) => ({
      ...x, seq: i + 1, kind: ["assistant", "observation", "note"][i],
      data: { content: "Ich sehe zuerst in die Logs.", text: "docker.logs web", tool: i === 1 ? { node: "node-amd", capability: "docker.logs", input: { container: "web" }, ok: true } : null },
    })),
  })],
  [/^\/api\/reports(\/[^/]+)?$/, (d) => {
    const one = (r, i = 0) => ({ ...r, application: "research", status: ["draft", "reviewed", "released"][i], depth: "normal", language: "de", ...(r.shown && { shown: { ...r.shown, body: BODY, meta: {} }, comments: [] }) });
    return d.reports ? { ...d, reports: d.reports.map(one) } : one(d);
  }],
  [/^\/api\/wiki\/pages\/[^/]+$/, (d) => ({ ...d, shown: { ...d.shown, body: BODY, meta: {} } })],
  [/^\/api\/sheets\/0[^/]+$/, (d) => ({
    ...d, ...SONG, capo: 2, view_transpose: 0, source_list: [], checks: [], corrections: [], verse_choice: null,
    view: {
      ...SONG, key_estimated: false, shown_key: "D", capo: 2, capo_view: true, transpose: 0, original_key: "D", chordpro: "{title: x}\n",
      flow: [{ index: 0, kind: "verse", label: "Verse 1", repeat_of: null }, { index: 1, kind: "chorus", label: "Chorus", repeat_of: null }],
      sections: [verse(0, "verse", "Verse 1", [songLine("C", "G"), songLine("D", "C")]), verse(1, "chorus", "Chorus", [songLine("F", "C"), songLine("Am", "G")])],
    },
  })],
  [/^\/api\/knowledge\/sources$/, (d) => d.map((x, i) => ({ ...x, status: ["ready", "indexing", "error"][i], visibility: ["shared", "private", "shared"][i] }))],
  [/^\/api\/ui\/workspaces\/[^/]+\/agent$/, (d) => ({ ...d, contract: null, frame: null, denied: [], planned: [], tool_scope: { nodes: null, groups: null, internet: null } })],
  [/^\/api\/ui\/workshop\/start$/, () => ({
    from: null, lint: [],
    theme: {
      key: "abend", name: "Abend", base: "terminal", layout: { kind: "columns" }, bar: { position: "bottom", items: ["programs"] },
      chrome: { buttons: ["close"], titlebar: "top" }, motion: { style: "fade", ms: 120 }, css: "--bg: #101418;\n--accent: #7fb0d8;",
    },
  })],
  [/^\/api\/dev\/repos$/, (d) => ({
    ...d, nodes: [{ id: uuid(1), name: "node-amd", online: true }, { id: uuid(2), name: "node-nvidia", online: false }],
    repos: d.repos.map((r, i) => ({ ...r, name: ["topcoat", "haushalt", "notizen"][i], full_name: ["beispiel/topcoat", "haushalt", "notizen"][i], kind: i ? "local" : "external", default_branch: "main", node: MACHINES[i % 2].name, node_id: MACHINES[i % 2].id })),
  })],
  // the themes a person made: none
  [/^\/api\/ui\/themes$/, () => []],
];

const DATA = {
  "/api/nodes": MACHINES,
  "/api/project/projects": { ...fromContract("/api/project/projects"), projects: AKTEN },
  ...Object.fromEntries(AKTEN.map((p) => [`/api/project/projects/${p.id}`, { project: p, nodes: p.id === uuid(102) ? ENTRIES : [] }])),
  ...Object.fromEntries(MACHINES.map((m) => [`/api/nodes/${m.id}`, { ...fromContract(`/api/nodes/${m.id}`), ...m, config: {}, benchmarks: [], events: [] }])),
};

// the handbook of the GUI: the real pages (proto/ui/handbook), put together like the hub does it
const HANDBOOK = Object.fromEntries(
  readdirSync(new URL("proto/ui/handbook/", repo)).map((f) => {
    const page = JSON.parse(read(`proto/ui/handbook/${f}`));
    return [page.view, page];
  }),
);
const GUI_MAP = JSON.parse(read("proto/ui/gui-map.json"));
const APP_VIEWS = new Map(GUI_MAP.views.map((v) => [v.id, v]));
/** The area a window stands in: that of its program, or of the window it opens from. */
function areaOf(view, lang) {
  const program = PROGRAMS.find((p) => p.modules.includes(view));
  if (program) return GUI_MAP.areas[program.title_key][lang];
  const { from } = APP_VIEWS.get(view);
  return from ? areaOf(from, lang) : APP_VIEWS.get(view)[lang];
}
const appWindow = (view, lang) => ({ view, title: APP_VIEWS.get(view)[lang], area: areaOf(view, lang) });

function handbookAnswer(path, lang) {
  if (path === "/api/handbook") return { pages: Object.keys(HANDBOOK).map((v) => ({ ...appWindow(v, lang), open: 0 })) };
  const page = HANDBOOK[path.slice("/api/handbook/".length)];
  if (!page) return undefined;
  const said = (text) => text.replaceAll("{{assistantName}}", lang === "de" ? "Assistent" : "Assistant").replace(/\{\{\w+\}\}/g, "…");
  return {
    ...appWindow(page.view, lang), link: APP_VIEWS.get(page.view).link, admin: APP_VIEWS.get(page.view).admin, about: said(page.about[lang]), picture: null, undescribed: [], can_describe: false, issue: null,
    groups: page.groups.map((g) => ({
      title: said(g.title[lang]),
      picture: null,
      controls: g.controls.map((c) => ({ key: c.key, name: said(c.label[lang]), text: said(c[lang]) })),
    })),
  };
}

/** Addresses of views that only open at one item, by the id of the view in the GUI map: where the
 *  invented data has such an item. A view without an address and without an entry here is named in
 *  the summary as not opened. */
export const ITEMS = {
  "page.node": { online: `#/nodes/${uuid(1)}`, offline: `#/nodes/${uuid(2)}` },
  "page.model": { item: `#/models/${MODEL}` },
  "page.tasks": { item: `#/tasks/${uuid(700)}` },
  "page.document": { item: { href: "#/v/library", steps: [SAMPLE_TITLES[0]] } },
  "page.project": { akte: `#/project/${uuid(102)}`, board: { href: `#/project/${uuid(102)}`, steps: ["Board", ENTRIES[4].title] }, card: `#/project/${uuid(102)}/${OPEN_CARD}` },
  "page.chat": { long: "#/chat/long" },
  "page.sheets": { item: `#/sheets/${uuid(700)}` },
  "page.wiki": { item: `#/wiki/${uuid(700)}`, app: "#/wiki/app%3Apage.sheets" },
};

/** The answer to a POST that only reads (a node's file list), or undefined. */
export function fakeRead(path) {
  if (!/^\/api\/nodes\/[^/]+\/capabilities\/(repo\.list|files\.list)$/.test(path)) return undefined;
  return { ok: true, output: { files: Array.from({ length: 60 }, (_, i) => `web/src/project/ein-ordner/mit-einem-langen-namen-${i + 1}.tsx`) } };
}

/** The answer to a GET of the GUI, or undefined for a path the contract does not have. */
export function fakeAnswer(path, { lang, look }) {
  if (path === "/api/me") return { ...JSON_ROUTES[path], language: lang };
  if (path === "/api/ui/bootstrap") {
    const boot = JSON_ROUTES[path];
    const desktop = { ...boot.prefs.desktop, open: [], focus: null };
    return { ...boot, themes: [], modules: MODULES, workspaces: PROGRAMS, prefs: { ...boot.prefs, look, desktop } };
  }
  if (path.startsWith("/api/handbook")) return handbookAnswer(path, lang);
  const known = DATA[path] ?? JSON_ROUTES[path];
  if (known) return known;
  const shape = fromContract(path);
  const detail = DETAILS.find(([re]) => re.test(path));
  return shape !== undefined && detail ? detail[1](shape) : shape;
}
