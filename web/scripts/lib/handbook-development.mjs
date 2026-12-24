// The invented repositories in the pictures of the handbook pages: an external one, its local clone in the
// workshop of the development node, a change there and its files. The shapes are those of devrepos.view and
// of the workshop's repo.* answers (node/internal/workshop).

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

const EXTERNAL_ID = uuid(600);
const LOCAL_ID = uuid(601);
const FULL_NAME = "example/plant-notes";
const NAME = "plant-notes-local";
const BRANCH = "topcoat/remind-by-weekday";

const WORDS = {
  en: { subject: "Store the weekday of each plant", start: "Show when a plant was watered last" },
  de: { subject: "Den Wochentag jeder Pflanze speichern", start: "Zeigen, wann eine Pflanze zuletzt Wasser bekam" },
};

const FILES = ["README.md", "pyproject.toml", "plants/__init__.py", "plants/reminders.py", "plants/store.py", "tests/test_reminders.py", "tests/test_store.py"];

const REMINDERS = [
  '"""When to water which plant."""',
  "",
  "from datetime import date, timedelta",
  "",
  "",
  "def next_watering(plant, today: date) -> date:",
  '    """Every plant has its own day."""',
  '    wait = (plant["weekday"] - today.weekday()) % 7',
  "    return today + timedelta(days=wait)",
  "",
  "",
  "def due(plants, today: date):",
  "    return [p for p in plants if next_watering(p, today) == today]",
];

const CHANGE = [
  "diff --git a/plants/reminders.py b/plants/reminders.py",
  "--- a/plants/reminders.py",
  "+++ b/plants/reminders.py",
  "@@ -4,8 +4,9 @@ from datetime import date, timedelta",
  " ",
  " ",
  " def next_watering(plant, today: date) -> date:",
  '-    """Every plant gets water once a week."""',
  '-    return plant["last"] + timedelta(days=7)',
  '+    """Every plant has its own day."""',
  '+    wait = (plant["weekday"] - today.weekday()) % 7',
  "+    return today + timedelta(days=wait)",
  " ",
  " ",
  " def due(plants, today: date):",
].join("\n");

function repo(o) {
  return { default_branch: "main", test_template: "pytest", state: null, checked_at: ago(3), created_at: ago(400), clones: [], upstream_id: null, node_id: null, node: null, ...o };
}

/** The answers of the repository pages, for one language; `nodes`: the machines of the README pictures. */
export function developmentIn(lang, nodes) {
  const say = WORDS[lang];
  const dev = nodes.find((node) => node.roles.includes("dev"));
  const run = (capability) => `/api/nodes/${dev.id}/capabilities/${capability}`;
  const branch = (name, subject, o) => ({ name, commit: "3f9c1d7a20b4", date: ago(2), subject, ahead: 0, behind: 0, work: false, default: false, ...o });
  return {
    "/api/dev/repos": {
      repos: [
        repo({ id: EXTERNAL_ID, kind: "external", name: "plant-notes", full_name: FULL_NAME, mode: "read", token_set: true, clones: [LOCAL_ID], state: { default_branch: "main", private: true, open_prs: 1, branches: 3, test_branches: [], can_push: true } }),
        repo({ id: LOCAL_ID, kind: "local", name: NAME, full_name: "", mode: "test-branch", token_set: false, upstream_id: EXTERNAL_ID, node_id: dev.id, node: dev.name }),
      ],
      modes: ["read", "test-branch"],
      templates: ["none", "make-check", "npm-test", "go-test", "pytest"],
      nodes: [{ id: dev.id, name: dev.name, online: true }],
    },
    [`/api/dev/repos/${LOCAL_ID}/branches`]: {
      repo: NAME, default_branch: "main",
      branches: [branch(BRANCH, say.subject, { ahead: 1, work: true }), branch("main", say.start, { default: true })],
    },
    [run("repo.status")]: { ok: true, output: { repo: NAME, branch: BRANCH, head: "3f9c1d7a20b4", last_commit: say.subject, changed: ["M plants/reminders.py"], clean: false } },
    [run("repo.diff")]: { ok: true, output: { repo: NAME, branch: BRANCH, files: ["plants/reminders.py"], diff: CHANGE, empty: false, truncated: false, masked: 0 } },
    [run("repo.list")]: { ok: true, output: { repo: NAME, files: FILES, total_after: FILES.length } },
    [run("repo.read")]: { ok: true, output: { repo: NAME, path: "plants/reminders.py", total_lines: REMINDERS.length, start_line: 1, end_line: REMINDERS.length, text: REMINDERS.join("\n"), truncated: false, more_after: false, masked: 0 } },
  };
}
