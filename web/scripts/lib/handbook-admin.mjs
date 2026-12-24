// What the pictures of the admin sections of the settings and of the theme workshop show: plug-ins, applications,
// profiles, the sign-in service, knowledge sources, a care run and a theme. The answers have
// the shape and the limits of hub/src/topcoat_hub/api/ (plugins, ui, identity, knowledge, memory, theme_workshop).
const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

const WORDS = {
  en: {
    gardener: "Gardener", role: "You know plants and answer in short, practical steps.",
    kitchen: "Kitchen", family: "Everything for the household, without the home lab.", standard: "What a person without a profile is offered.", guest: "Chat only, no look at the servers or at Topcoat itself.",
    sources: ["House and garden", "Manuals"], flagged: "contracts/heating.md",
    notes: ["The backup runs every night at 2:00.", "The backup runs every night at 3:30.", "The guest room is being painted this week.", "The old printer is in the cellar."],
    reason: "The timer of the backup says 3:30.",
    theme: "Harbour at night",
  },
  de: {
    gardener: "Gärtner", role: "Du kennst dich mit Pflanzen aus und antwortest in kurzen, praktischen Schritten.",
    kitchen: "Küche", family: "Alles für den Haushalt, ohne das Homelab.", standard: "Was jemand ohne Profil angeboten bekommt.", guest: "Nur Chat, kein Blick auf die Server oder auf Topcoat selbst.",
    sources: ["Haus und Garten", "Anleitungen"], flagged: "vertraege/heizung.md",
    notes: ["Das Backup läuft jede Nacht um 2:00 Uhr.", "Das Backup läuft jede Nacht um 3:30 Uhr.", "Das Gästezimmer wird diese Woche gestrichen.", "Der alte Drucker steht im Keller."],
    reason: "Der Timer des Backups sagt 3:30 Uhr.",
    theme: "Hafen bei Nacht",
  },
};

// --- plug-ins -----------------------------------------------------------------------------------

const PLUGIN = "gardener";
function plugins(say) {
  const row = (key, version, title_key, more) => ({ key, version, enabled: true, builtin: false, title_key, updated_at: ago(400), ...more });
  const own = row(PLUGIN, "1.2.0", null, { updated_at: ago(5) });
  const manifest = (version, humor) => ({ id: PLUGIN, version, persona: { key: PLUGIN, name: say.gardener, position: 5, components: { role: { en: say.role, de: say.role }, humor, length: "short" } } });
  const version = (v, n, humor, hours) => ({ version: v, sha256: `${n}4f7a286${n}454ea2af${n}050cd1d6d841be626a807273a66b1fd98b943a9b6133${n}5`, installed_by: "Alex", installed_at: ago(hours), manifest: manifest(v, humor) });
  const change = (action, from, to, hours) => ({ action, from_version: from, to_version: to, by: "Alex", at: ago(hours) });
  return {
    "/api/plugins": {
      plugins: [
        row("admin", "1.0.0", "workspace.homelab", { builtin: true }), row("chat", "1.0.0", "workspace.start", { builtin: true }), row("sheets", "1.0.0", "workspace.sheets", { builtin: true }),
        row("butler", "1.0.0", "plugins.butler.title"), row("clipper", "1.0.1", "plugins.clipper.title"), row("dino", "1.0.0", "plugins.dino.title", { enabled: false }), own,
      ],
    },
    [`/api/plugins/${PLUGIN}`]: {
      ...own, versions: [version("1.2.0", 3, 1, 5), version("1.1.0", 2, 0, 80), version("1.0.0", 1, 0, 300)],
      changes: [change("update", "1.1.0", "1.2.0", 5), change("update", "1.0.0", "1.1.0", 80), change("install", null, "1.0.0", 300)],
    },
  };
}

// --- applications and profiles ------------------------------------------------------------------

const agent = (groups, internet) => ({ tool_scope: { nodes: null, groups, internet, memory: null }, persona: null, model_role: null, frame: null });
function rights(say) {
  const template = (key, title_key, icon, position, modules, more) => ({ key, title: key, title_key, icon, position, modules, agent: agent(["notes", "wiki"], true), requires_role: null, builtin: true, rev: 3, ...more });
  const allow = (key) => ({ kind: "workspace", key, effect: "allow" });
  const deny = (key) => ({ kind: "tool", key, effect: "deny" });
  const profile = (name, description, grants, more) => ({ name, description, default: false, builtin: true, grants, ...more });
  return {
    "/api/ui/templates": {
      templates: [
        template("chat", "workspace.start", "tc", 10, ["page.home", "page.running", "page.chat", "page.archive", "page.incognito", "page.voice"]),
        template("project", "workspace.project", "#", 20, ["page.project", "page.library", "page.research"]),
        template("sheets", "workspace.sheets", "♪", 30, ["page.sheets"]),
        template("wiki", "workspace.knowledge", "?", 40, ["page.wiki", "page.kb"]),
        template("kitchen", null, "◍", 45, ["page.home", "page.chat", "page.tasks"], { title: say.kitchen, builtin: false, agent: agent(["notes"], false) }),
        template("admin", "workspace.homelab", "≡", 50, ["page.overview", "page.models", "page.releases"], { requires_role: "admin" }),
      ],
    },
    "/api/ui/profiles": {
      profiles: [
        profile("default", say.standard, ["chat", "project", "research", "wiki"].map(allow), { default: true }),
        profile("family", say.family, [...["chat", "kitchen", "sheets", "wiki"].map(allow), deny("shell"), deny("workshop")], { builtin: false }),
        profile("guest", say.guest, [allow("chat"), ...["github", "identity", "shell", "topcoat", "workshop"].map(deny)]),
      ],
    },
  };
}

// --- identities ---------------------------------------------------------------------------------

function identity() {
  const via = (group, member_of = group, kind = "role") => ({ group, member_of, kind });
  const topcoat = (role, group) => ({ app: "topcoat", name: "Topcoat", known_app: true, roles: [role], via: [via(group)] });
  const photos = { app: "photos", name: "Photos", known_app: false, roles: [], via: [via("/family", "/family", "configured")] };
  const person = (n, username, name, groups, apps, more) => ({ id: uuid(n), username, name, enabled: true, source: "local", groups, apps, ...more });
  const group = (n, name, members, opens) => ({ id: uuid(n), path: `/${name}`, name, members, members_ok: true, realm_roles: [], opens });
  const app = (client_id, name, people, roles, groups, more) => ({ client_id, name, enabled: true, builtin: false, url: `https://${client_id}.example.lan`, roles, known_app: false, people, people_enabled: people, groups, configured_groups: [], ...more });
  return {
    "/api/identity": {
      app_groups: { photos: ["/family"] },
      sources: [{
        node: { id: uuid(3), name: "tools-docker" }, realm: "home", node_taken_at: ago(0.1), read_at: Date.now() / 1000 - 240, age_seconds: 240, cached: true, notes: [],
        people: [
          person(961, "alex", "Alex", ["/admins", "/family"], [topcoat("admin", "/admins"), photos]),
          person(962, "robin", "Robin", ["/family"], [topcoat("user", "/family"), photos]),
          person(963, "sascha", "Sascha", [], [], { enabled: false }),
        ],
        groups: [
          group(966, "admins", 1, [{ app: "topcoat", roles: ["admin"], via_group: "/admins", kind: "role" }]),
          group(967, "family", 2, [{ app: "topcoat", roles: ["user"], via_group: "/family", kind: "role" }, { app: "photos", roles: [], via_group: "/family", kind: "configured" }]),
        ],
        apps: [app("topcoat", "Topcoat", 2, ["admin", "user"], ["/admins", "/family"], { known_app: true, url: "https://hub.example.lan" }), app("photos", "Photos", 2, [], ["/family"], { configured_groups: ["/family"] })],
      }],
    },
  };
}

// --- knowledge sources --------------------------------------------------------------------------

function sources(say) {
  const source = (n, name, more) => ({
    id: uuid(n), name, visibility: "shared", kind: "node", own: true, node: "tools-docker", root: "/srv/notes", status: "ready", error: null, files: 48, chunks: 310, embedded: 310,
    excluded: 1, blocked: 2, indexed_at: ago(0.5), created_at: ago(900), blocked_files: [{ path: say.flagged, rules: ["password"] }], ...more,
  });
  return {
    "/api/knowledge/sources": [
      source(971, say.sources[0]),
      source(972, say.sources[1], { kind: "upload", visibility: "private", node: "", root: null, files: 6, chunks: 74, embedded: 74, excluded: 0, blocked: 0, indexed_at: ago(60), blocked_files: [] }),
    ],
    "/api/knowledge/status": { embedder: "bge-m3", transitional: false, exclude: ["*.key", "*.pem", "*.env", ".env*", "*password*", "*passwort*", "*secret*", "*credential*", "*.kdbx", "id_rsa*", ".git"], hit_chars: 1200, blocked: { chunks: 2, files: [] } },
  };
}

// --- the care of the memory ---------------------------------------------------------------------

function care(say) {
  const change = (action, n, text, reason, undo, more) => ({ action, item_id: uuid(n), text, kind: "operational", version: 2, reason, undo, ...more });
  // the hub writes the reasons for what it does without a model in English (memory_care_service.py)
  const changes = [
    change("changed", 981, say.notes[0], say.reason, "revert", { new_text: say.notes[1], from_version: 1 }),
    change("expired", 982, say.notes[2], "care: expired on 2026-03-14 09:00 UTC (a volatile state is kept for a day at most)", "restore"),
    change("archived", 983, say.notes[3], "care: archived — rarely useful (0.12), not reliable any more (0.18) and not used for 120 days", "restore"),
  ];
  return {
    running: false,
    runs: [{ id: uuid(985), kind: "care", trigger: "manual", status: "ok", stats: { checked: 4, unchanged: 3, changed: 1, asked: 0, expired: 1, archived: 1, unverifiable: 0, changes }, started_at: ago(1.1), finished_at: ago(1) }],
    settings: {
      hour: 3, interval_seconds: 900, halflife_days: { person: 365, preference: 180, operational: 14, volatile: 1 }, volatile_ttl_hours: 24, check_threshold: 0.5,
      archive: { usefulness: 0.3, reliability: 0.25, idle_days: 90 }, max_notes: 10,
    },
  };
}

// --- the theme workshop -------------------------------------------------------------------------

const theme = (say) => ({
  key: "harbour", name: say.theme, base: "terminal", layout: { kind: "tile" }, bar: { position: "bottom", items: ["start", "programs", "clock", "status", "me"] },
  chrome: { buttons: ["minimise", "maximise", "close"], titlebar: "top" }, motion: { style: "fade", ms: 180, close: "fade" },
  css: "--bg: #0b1a24;\n--surface: #12303f;\n--text: #e8f1f2;\n--muted: #9fb8c0;\n--border: #2c5364;\n--accent: #ffb454;\n--accent-text: #1a1206;",
});

/** The answers of the hub in one language; `memory`: the answer the care run is laid over. */
export function adminIn(lang, { memory }) {
  const say = WORDS[lang];
  return {
    ...plugins(say), ...rights(say), ...identity(), ...sources(say),
    "/api/memory": { ...memory, care: care(say) },
    "/api/ui/workshop/start": { theme: theme(say), lint: [], from: null },
  };
}
