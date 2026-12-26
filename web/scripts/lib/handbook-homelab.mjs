// The invented home lab in the pictures of the handbook pages: a network with its switch and access
// point, builds of Topcoat, the files of a machine. The nodes and their models are those of the README
// (readme-data.mjs); the shapes are those of infra_map.build, releases.build_view, files.list/read and the
// inventory.

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();
const hash = (text) => text.repeat(64 / text.length);

/** The model whose page is open in the pictures. */
export const MODEL = "gemma-3-12b-q4_k_m";
/** The model that is copied: the other node does not have it yet, or the hub would refuse the copy. */
export const COPIED = "qwen3-30b-a3b-q4_k_m";

const WORDS = {
  en: {
    networks: ["Home", "Servers", "Smart home"], switch: "Switch in the cupboard", ap: "Access point upstairs", printer: "Printer",
    clients: ["Laptop", "Phone", "Tablet"], home: ["Heating", "Lamp in the hall", "Plug for the fan"],
  },
  de: {
    networks: ["Zuhause", "Server", "Smart Home"], switch: "Switch im Schrank", ap: "Access Point oben", printer: "Drucker",
    clients: ["Laptop", "Handy", "Tablet"], home: ["Heizung", "Lampe im Flur", "Steckdose am Lüfter"],
  },
};

// commit subjects and logs are English for everybody
const CHANGES = ["Sheets: keep the order of a setlist", "Nodes: say why a model cannot be copied", "Handbook: pages for the cases"];
const LINES = ["backup started", "documents: 1204 files checked, 18 new", "photos: 8816 files checked, 42 new", "backup finished in 9 minutes", "next run tomorrow at 02:00"];

function map(say) {
  const link = (to, port, o = {}) => ({ to, port, wireless: false, ssid: null, speed_mbit: 1000, profile: null, native_vlan: null, tagged_vlans: [], ...o });
  const entry = (id, kind, name, vlan, last, links, o = {}) => ({
    id, kind, name, online: true, host: null, inferred: false, model: null, macs: [], ips: [`10.0.0.${last}`], vlans: vlan ? [vlan] : [], links, nodes: [], machine: null, ...o,
  });
  const wifi = [link("ap", null, { wireless: true, ssid: "example", speed_mbit: null })];
  const part = (name) => ({ node: "tools-docker", part: name, capability: `omada.${name}`, state: "ok", error: null, read_at: ago(0), age_seconds: 5, truncated: false, notes: [] });
  return {
    entries: [
      // the hub knows VLANs of clients only
      entry("switch", "switch", say.switch, null, 2, []),
      entry("ap", "ap", say.ap, null, 3, [link("switch", 2, { native_vlan: 1, tagged_vlans: [30] })]),
      entry("node-amd", "host", "node-amd", 1, 11, [link("switch", 4)], { nodes: ["node-amd"] }),
      entry("node-nvidia", "host", "node-nvidia", 20, 12, [link("switch", 5)], { nodes: ["node-nvidia"] }),
      entry("docker", "vm", "docker", 20, 13, [link("switch", 5)], { host: "node-nvidia", nodes: ["tools-docker"] }),
      entry("printer", "client", say.printer, 1, 21, [link("switch", 7)]),
      ...say.clients.map((name, i) => entry(`client-${i}`, "client", name, 1, 31 + i, wifi)),
      ...say.home.map((name, i) => entry(`home-${i}`, "client", name, 30, 41 + i, wifi)),
    ],
    networks: [1, 20, 30].map((vlan, i) => ({ vlan, name: say.networks[i], subnet: null })),
    warnings: [], sources: ["topology", "devices", "clients"].map(part),
  };
}

function releases() {
  const binary = (os, arch, sum) => ({ kind: "binary", name: `topcoat-node-${os}-${arch}${os === "windows" ? ".exe" : ""}`, os, arch, size: 14_800_000, sha256: hash(sum) });
  const build = (n, kind, state, version, hours, o = {}) => ({
    id: uuid(n), kind, source: "release_repo", ref: "main", commit: hash(["3f9c2a1b", "b07d44e6", "91ce5f20"][n - 400]).slice(0, 40), version, state, node: "node-nvidia", changes: "", artifacts: [], smoke: null,
    rollout: [], log: "", error: null, channel: null, key_id: null, created_at: ago(hours), started_at: ago(hours), finished_at: ago(hours), published_at: null, ...o,
  });
  const files = [binary("linux", "amd64", "a41d"), binary("windows", "amd64", "7be2")];
  return {
    enabled: true, channel_enabled: true, key_ids: ["example"], build_nodes: [{ id: uuid(2), name: "node-nvidia", state: "available" }], rollout_node: "tools-docker",
    builds: [
      build(400, "node_release", "built", "0.3.0", 1, { changes: CHANGES.map((line) => `- ${line}`).join("\n"), artifacts: files }),
      build(401, "hub_image", "built", null, 26),
      build(402, "node_release", "published", "0.2.21", 200, { channel: "stable", key_id: "example" }),
    ],
    published: files.map(({ os, arch, size, sha256 }) => ({ channel: "stable", os, arch, version: "0.2.21", size, sha256, created: ago(200) })),
  };
}

const LOG = "/srv/logs/backup";

/** The nodes whose pages are open in the pictures: one with models, one that looks things up. */
export const COMPUTE_ID = uuid(1);
export const TOOLS_ID = uuid(3);

const CAPABILITIES = ["docker.ps", "docker.logs", "compose.logs", "disk.usage", "files.list", "files.read"];

function nodeDetail(node, config) {
  return {
    ...node, events: [], benchmarks: [], config_hash: hash("c0"),
    update: { channel: "stable", available: node.agent_version, newer: false, capable: true, updater: "ok", action_allowed: true, updater_version: node.agent_version },
    config: { roles: node.roles, allowed_actions: node.allowed_actions, capabilities: [], residents: [], ...config },
  };
}

/** What runs on the machine of the tools node. */
function inventory(node) {
  const container = (name, project) => ({ kind: "container", name, state: "running", detail: { image: `example/${name}:1`, compose_project: project } });
  const containers = [container("photos", "photos"), container("photos-db", "photos"), container("reverse-proxy", "proxy")];
  return {
    node: { id: node.id, name: node.name }, online: true, status: "ok", error: null, attempted_at: ago(0), collected_at: ago(0), age_seconds: 40, stale: false, current: true,
    sections: { containers: { state: "ok", error: null }, services: { state: "ok", error: null } }, host: { os: "Linux" }, containers,
    compose: [["photos", 2], ["proxy", 1]].map(([name, count]) => ({ kind: "compose", name, state: "running", services: count, running: count })),
    services: ["backup.timer", "docker.service"].map((name) => ({ kind: "service", name, state: "active", detail: {} })),
    can: { read: ["compose.logs", "docker.logs"], change: ["compose.restart", "docker.restart"] },
  };
}

/** The answers the pages of the home lab ask for in one language; `nodes`: the README's. */
export function homelabIn(lang, nodes) {
  const say = WORDS[lang];
  const lab = nodes.map((node) => ({
    ...node,
    ...(node.roles.includes("tools")
      ? { allowed_actions: [], capabilities: ["docker.ps", "files.list", "files.read", "files.search"] }
      : { allowed_actions: ["models.load", "models.unload", "models.delete", "models.send", "models.receive"] }),
  }));
  const files = `/api/nodes/${TOOLS_ID}/capabilities`;
  const at = (i) => `2026-03-14 02:${String(i * 3).padStart(2, "0")}:07`;
  const [compute, , tools] = lab;
  return {
    "/api/nodes": lab,
    [`/api/nodes/${COMPUTE_ID}`]: nodeDetail(compute, { residents: [{ model: compute.loaded[0].name, priority: 80, auto_reload: true }], runner: { type: "llamaserver", backend: "auto" } }),
    [`/api/nodes/${TOOLS_ID}`]: nodeDetail(tools, { capabilities: CAPABILITIES, tools: { read_roots: [LOG], docker_host: "unix:///run/topcoat-readproxy/docker.sock" } }),
    [`/api/nodes/${TOOLS_ID}/capabilities`]: {
      node: { id: TOOLS_ID, name: tools.name, roles: tools.roles }, enabled: CAPABILITIES, usable: CAPABILITIES, grants: [],
      named_only: CAPABILITIES.filter((name) => name.startsWith("files.")),
      offered: CAPABILITIES.map((name) => ({ name, description: name, read_only: true, input_schema: { type: "object", properties: {} } })),
    },
    [`/api/nodes/${TOOLS_ID}/grants`]: [],
    "/api/tool-calls": [],
    "/api/inventory": { nodes: [inventory(tools)], stale_after_seconds: 900 },
    "/api/infra-map": map(say),
    "/api/infra-map/refresh": map(say),
    "/api/pairing-codes": { code: "EXAMPLE-CODE", expires_at: ago(-0.25), hub_url: "https://hub.example.lan", ca_fingerprint: hash("5c") },
    "/api/model-transfers": {
      transfers: [{ id: uuid(410), user_id: uuid(1), source_node_id: uuid(1), target_node_id: uuid(2), model: MODEL, target_name: MODEL, size: 7e9, sha256: null, move: false, status: "done", error_code: null, error: null, created_at: ago(5), updated_at: ago(5) }],
    },
    "/api/releases": releases(),
    // one answer for both questions: the released folders, and what the open one holds
    [`${files}/files.list`]: {
      ok: true,
      output: { roots: [{ path: LOG, available: true }], entries: ["backup.log", "backup.log.1", "backup.log.2", "restore-test.log"].map((name) => ({ name, kind: "file", size: 4096 })), next_after: null },
    },
    [`${files}/files.read`]: { ok: true, output: { content: LINES.map((line, i) => `${at(i)} INFO ${line}`).join("\n"), next_offset: null } },
  };
}
