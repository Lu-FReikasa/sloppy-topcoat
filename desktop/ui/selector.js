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
    }
  : {
      search: "Program …",
      searchLabel: "Search programs",
      keys: "Enter opens · Esc closes",
      cfg: "Hub address",
      hub: "Address of the hub",
      save: "Save",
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
  { key: "chat", name: "Chat", words: "chat posteingang inbox" },
  { key: "research", name: de ? "Recherche" : "Research", words: "research recherche web wissen" },
  { key: "dev", name: de ? "Entwicklung" : "Development", words: "dev development entwicklung code repo werkstatt" },
  { key: "project", name: de ? "Projekte" : "Projects", words: "project projects projekte aufgaben tasks" },
  { key: "admin", name: de ? "Verwaltung" : "Administration", words: "admin administration verwaltung maschinen machines modelle models" },
  { key: "files", name: de ? "Dateien" : "Files", words: "files dateien ablage" },
  { key: "incognito", name: de ? "Inkognito" : "Incognito", words: "incognito inkognito privat private" },
  { key: "settings", name: de ? "Einstellungen" : "Settings", words: "settings einstellungen persona anweisungen instructions" },
];
const invoke = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);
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
    if (String(e).includes("hub")) return setup(String(e));
    alert(String(e));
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
    document.getElementById("err").textContent = String(err);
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
