// The program selector of the desktop client: type, arrow keys, Enter opens the program's window.
// The list is fixed for the spike; with the plugin contract it will come from /api/commands.
// The page speaks the system's language: German when it is German, English otherwise (like
// arrange.js; the tray menu follows the same rule in src-tauri/src/lang.rs).
const de = (navigator.language || "").toLowerCase().startsWith("de");
const T = de
  ? {
      search: "Programm …",
      searchLabel: "Programm suchen",
      keys: "Enter öffnet · Esc schließt",
      cfg: "Hub-Adresse",
      hub: "Adresse des Hubs",
      save: "Speichern",
      // what the client's commands report, by code (src-tauri/src/errors.rs)
      errors: {
        hub_missing: "Noch keine Hub-Adresse eingetragen.",
        hub_invalid: "Das ist keine Webadresse.",
        hub_not_https: "Die Hub-Adresse muss mit https:// beginnen.",
        not_a_program: "Dieses Programm gibt es nicht.",
        not_saved: "Die Adresse konnte nicht gespeichert werden.",
        window_failed: "Das Fenster konnte nicht geöffnet werden.",
      },
    }
  : {
      search: "Program …",
      searchLabel: "Search programs",
      keys: "Enter opens · Esc closes",
      cfg: "Hub address",
      hub: "Address of the hub",
      save: "Save",
      errors: {
        hub_missing: "No hub address is set yet.",
        hub_invalid: "That is not a web address.",
        hub_not_https: "The hub address must start with https://",
        not_a_program: "There is no such program.",
        not_saved: "The address could not be saved.",
        window_failed: "The window could not open.",
      },
    };
document.documentElement.lang = de ? "de" : "en";
document.getElementById("q").placeholder = T.search;
document.getElementById("q").setAttribute("aria-label", T.searchLabel);
document.getElementById("keys").textContent = T.keys;
document.getElementById("cfg").textContent = T.cfg;
document.getElementById("hub-label").textContent = T.hub;
document.getElementById("save").textContent = T.save;

// words: what one may type in either language
const PROGRAMS = [
  { key: "chat", name: "Start", words: "start chat übersicht overview posteingang inbox archiv archive inkognito incognito privat private stimme voice" },
  { key: "project", name: de ? "Akten" : "Cases", words: "cases akten projekte projects aufgaben tasks ergebnisse results bibliothek library recherche research" },
  { key: "sheets", name: "Sheets", words: "sheets blätter songs lieder" },
  { key: "wiki", name: de ? "Wissen" : "Knowledge", words: "knowledge wissen wiki handbuch handbook notizen notes infrastruktur infrastructure" },
  { key: "admin", name: "Homelab", words: "homelab administration verwaltung nodes maschinen machines modelle models" },
  { key: "dev", name: de ? "Entwicklung" : "Development", words: "dev development entwicklung code repo werkstatt workshop dateien files releases" },
  { key: "settings", name: de ? "Einstellungen" : "Settings", words: "settings einstellungen gedächtnis memory persona anweisungen instructions freigaben approvals system" },
];
const invoke = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);

// A command's failure in the page's language: the text for its code plus the system's own reason;
// a code this page does not know (an older page, a newer client) shows the client's English text.
function says(err) {
  const text = err && T.errors[err.code];
  if (!text) return String((err && err.message) || err);
  return err.detail ? `${text} (${err.detail})` : text;
}
const isHubError = (err) => Boolean(err && typeof err.code === "string" && err.code.startsWith("hub_"));
const q = document.getElementById("q");
const list = document.getElementById("list");
let shown = PROGRAMS;
let at = 0;

function draw() {
  const term = q.value.trim().toLowerCase();
  shown = PROGRAMS.filter((p) => !term || p.name.toLowerCase().includes(term) || p.words.includes(term));
  at = Math.min(at, Math.max(shown.length - 1, 0));
  list.replaceChildren(
    ...shown.map((p, i) => {
      const li = document.createElement("li");
      li.textContent = p.name;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(i === at));
      li.onclick = () => open(p.key);
      return li;
    }),
  );
}

async function open(key) {
  try {
    await invoke("open_program", { key });
    q.value = "";
    at = 0;
    draw();
  } catch (e) {
    if (isHubError(e)) return setup(says(e));
    alert(says(e));
  }
}

async function setup(message) {
  document.getElementById("pick").hidden = true;
  document.getElementById("setup").hidden = false;
  document.getElementById("hub").value = await invoke("get_hub");
  document.getElementById("err").textContent = message || "";
  document.getElementById("hub").focus();
}

document.getElementById("setup").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await invoke("set_hub", { hub: document.getElementById("hub").value });
    document.getElementById("setup").hidden = true;
    document.getElementById("pick").hidden = false;
    q.focus();
  } catch (err) {
    document.getElementById("err").textContent = says(err);
  }
};
document.getElementById("cfg").onclick = () => setup("");
q.oninput = () => {
  at = 0;
  draw();
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") return invoke("hide_selector");
  if (document.getElementById("pick").hidden) return;
  if (e.key === "ArrowDown") at = Math.min(at + 1, shown.length - 1);
  else if (e.key === "ArrowUp") at = Math.max(at - 1, 0);
  else if (e.key === "Enter" && shown[at]) return open(shown[at].key);
  else return;
  e.preventDefault();
  draw();
});
window.topcoatSelectorShown = () => {
  q.value = "";
  at = 0;
  draw();
  q.focus();
};
invoke("get_hub").then((hub) => (hub ? window.topcoatSelectorShown() : setup("")));
