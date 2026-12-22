// What `GET /api/overview` answers in the layout checks: every kind of thing that waits, results and
// machine reports, with titles as the hub writes them in the person's language (#946).
const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();
const AKTE = { id: "00000000-0000-4000-8000-0000000000b1", title: "Wärmepumpe und Heizkreise im Altbau" };

const TITLES = {
  de: [
    "Hold the Line: 3 Zeilen entfernen, Kapo 2",
    "vm-docker: den Container web neu starten",
    "Den Auftrag „Eine Liste mit Blättern bauen“ für app freigeben",
    "Neue Aufgabe von Recherche: „Die Tarife der drei Anbieter noch einmal vergleichen“",
    `${AKTE.title}: 4 neue Einträge, 1 Änderung`,
    "Den Fix für 2.65 Das Fenster springt beim Öffnen des Archivs ausrollen",
    "Welche zwei Werkzeuge meinst du?",
    "Stimmt das noch: „Das Auto ist rot“",
    "Das merken: „Antworte in kurzen Sätzen“",
    "Fehlgeschlagen: Zwei Wärmepumpen vergleichen",
  ],
  en: [
    "Hold the Line: remove 3 lines, capo 2",
    "vm-docker: restart the container web",
    "Release the order “Build a paged list” for app",
    "New task from Research: “Compare the tariffs of the three suppliers once more”",
    `${AKTE.title}: 4 new entries, 1 change`,
    "Roll out the fix for 2.65 The window jumps when the archive opens",
    "Which two tools do you mean?",
    "Is this still true: “The car is red”",
    "Remember this: “Answer in short sentences”",
    "Failed: Compare two heat pumps",
  ],
};
const KINDS = [
  ["proposal", "sheets"], ["proposal", "admin"], ["release", "project"], ["release", "research"], ["change_set", "project"],
  ["fix", "dev"], ["question", "project"], ["memory_question", "chat"], ["memory_proposal", "chat"], ["notice", "research"],
];

const proposal = {
  id: "w0", task_id: null, node: "sheets", kind: "sheet_edit", capability: "sheets.edit", input: {},
  reason: "Die drei Zeilen stehen doppelt im Sheet.", effect: "Speichert das Sheet mit den Änderungen.",
  who_notices: "Nur du.", way_back: "Die vorige Fassung bleibt im Verlauf.",
  preview: "--- Hold the Line (now)\n+++ Hold the Line\n@@\n [Am]It's not in the way that you hold me\n-Hold the line\n-Hold the line\n-Hold the line\n",
  evidence: [], status: "pending", expires_at: null, created_at: ago(4), decided_at: null, result: null,
};

const finding = (node, params, times = 1) => ({ node, text: "", params, times, item: "l1", at: ago(300) });

export const overviewData = (lang) => ({
  waiting: TITLES[lang].map((title, i) => ({
    kind: KINDS[i][0],
    ref_id: `w${i}`,
    title,
    summary: "",
    application: KINDS[i][1],
    created_at: ago([4, 22, 47, 130, 300, 900, 1500, 3000, 9000, 20000][i]),
    expires_at: null,
    akte: [2, 4, 5, 6].includes(i) ? AKTE : null,
    open: {},
    ...(i === 0 ? { proposal } : {}),
  })),
  done: Array.from({ length: 11 }, (_, i) => ({
    id: `d${i}`, application: ["research", "dev", "admin", "project"][i % 4], kind: "task_done",
    title: ["Tarife der drei Anbieter", "Release notes 0.31", "Speicher von vm-docker geprüft", "Angebot für die Heizung abgelegt"][i % 4],
    summary: "", ref: i % 4 === 3 ? { akte: AKTE } : {}, urgent: false, unresolved: false, read: false,
    created_at: ago(30 + i * 95), read_at: null, resolved_at: null,
  })),
  reports: [
    { topic: "disk", nodes: ["node-amd", "node-nvidia"], items: ["l1"],
      findings: [finding("node-amd", { problem: "/srv/models 93 %" }, 3), finding("node-nvidia", { problem: "/ 91 %" })] },
    { topic: "restart", nodes: ["node-amd"], items: ["l1"], findings: [finding("node-amd", { component: "web", event: "oom_killed" })] },
  ],
});
