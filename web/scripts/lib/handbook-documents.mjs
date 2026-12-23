// The invented results, handbook pages, infrastructure pages and researches in the pictures of the
// handbook pages (handbook-data.mjs), in the language of the picture. Placeholder names only.
const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();
const day = (hours) => ago(hours).slice(0, 10);

/** The research report that is open in the pictures. */
export const REPORT_ID = uuid(720);
/** The handbook page that is open in the pictures. */
export const WIKI_ID = uuid(740);

const WORDS = {
  en: {
    documents: ["Backup tools for a small home lab", "Quiet fans for a server cupboard", "Free disk space on every machine", "Which switch fits ten machines?"],
    report: "## Foreword\n\nThree tools were compared: how they store data, how a restore works and how much care they need.\n\n## What a restore takes\n\nTwo of the tools restore a single file in under a minute. The third one has to read the whole archive first [1].\n\n## Recommendation\n\nTake the tool with the simplest restore, and try a restore once a month.\n\n## Sources\n\n[1] Example handbook, chapter 4\n",
    comments: [["what-a-restore-takes", "How long does a restore of a whole machine take?"], ["", "Please add what each tool costs."]],
    research: ["Which quiet fans fit a 19-inch cupboard?", "Which backup tools suit a small home lab?"],
    progress: "Research running: 1 of 4 blocks done. Now: check (node-amd)",
    wiki: [["Home lab", "How we back up", ["backup"]], ["Home lab", "Order of switching on", []], ["Home lab/Network", "Names and addresses", ["network"]], ["Research", "Quiet fans for a server cupboard", ["hardware"]]],
    page: "# How we back up\n\nEvery machine is backed up at night to `node-storage`.\n\n## What is kept\n\nSeven days, four weeks and six months.\n\n## Trying a restore\n\nOnce a month one folder is restored to a spare disk and compared.\n",
    kb: [["node-storage", "profile", "Storage and backups", ["nas"], []], ["node-amd", "profile", "Desktop with the large model", [], []], ["photos", "profile", "Photo server", [], ["node-storage"]], ["restart-order", "rule", "What starts first", [], ["node-storage"]], ["restore-a-backup", "procedure", "Restore a backup", [], ["node-storage"]]],
    text: ["# Storage and backups", "All shared folders and the nightly backups are here.", "The backup runs at 02:00 and takes about 40 minutes."],
    changes: [["The backup runs an hour earlier", "The backup runs at 03:00.", "The backup runs at 02:00 and takes about 40 minutes."], ["First version after the move", "", "All shared folders and the nightly backups are here."]],
  },
  de: {
    documents: ["Backup-Werkzeuge für ein kleines Heimlabor", "Leise Lüfter für den Serverschrank", "Freier Speicherplatz auf allen Rechnern", "Welcher Switch passt zu zehn Rechnern?"],
    report: "## Vorwort\n\nDrei Werkzeuge im Vergleich: wie sie Daten ablegen, wie eine Wiederherstellung geht und wie viel Pflege sie brauchen.\n\n## Was eine Wiederherstellung braucht\n\nZwei der Werkzeuge holen eine einzelne Datei in unter einer Minute zurück. Das dritte muss erst das ganze Archiv lesen [1].\n\n## Empfehlung\n\nNimm das Werkzeug mit der einfachsten Wiederherstellung und probiere sie einmal im Monat aus.\n\n## Quellen\n\n[1] Beispielhandbuch, Kapitel 4\n",
    comments: [["was-eine-wiederherstellung-braucht", "Wie lange dauert es, einen ganzen Rechner wiederherzustellen?"], ["", "Bitte ergänzen, was jedes Werkzeug kostet."]],
    research: ["Welche leisen Lüfter passen in einen 19-Zoll-Schrank?", "Welche Backup-Werkzeuge passen zu einem kleinen Heimlabor?"],
    progress: "Recherche läuft: 1 von 4 Blöcken fertig. Jetzt: Prüfung (node-amd)",
    wiki: [["Heimlabor", "So sichern wir", ["Backup"]], ["Heimlabor", "Reihenfolge beim Einschalten", []], ["Heimlabor/Netzwerk", "Namen und Adressen", ["Netzwerk"]], ["Recherche", "Leise Lüfter für den Serverschrank", ["Hardware"]]],
    page: "# So sichern wir\n\nJeder Rechner wird nachts auf `node-storage` gesichert.\n\n## Was aufgehoben wird\n\nSieben Tage, vier Wochen und sechs Monate.\n\n## Die Wiederherstellung ausprobieren\n\nEinmal im Monat wird ein Ordner auf eine freie Platte zurückgeholt und verglichen.\n",
    kb: [["node-storage", "profile", "Speicher und Backups", ["nas"], []], ["node-amd", "profile", "Arbeitsrechner mit dem großen Modell", [], []], ["photos", "profile", "Fotoserver", [], ["node-storage"]], ["restart-order", "rule", "Was zuerst startet", [], ["node-storage"]], ["restore-a-backup", "procedure", "Ein Backup zurückholen", [], ["node-storage"]]],
    text: ["# Speicher und Backups", "Hier liegen alle gemeinsamen Ordner und die nächtlichen Backups.", "Das Backup läuft um 02:00 und dauert etwa 40 Minuten."],
    changes: [["Das Backup läuft eine Stunde früher", "Das Backup läuft um 03:00.", "Das Backup läuft um 02:00 und dauert etwa 40 Minuten."], ["Erste Fassung nach dem Umzug", "", "Hier liegen alle gemeinsamen Ordner und die nächtlichen Backups."]],
  },
};

function results(say, lang) {
  const report = (n, title, o) => ({
    id: uuid(720 + n), application: "research", auto: false, title, question: title, language: lang, depth: "thorough", status: "draft",
    current_version: 1, released_version: null, released_at: null, task_id: uuid(730 + n), conversation_id: null, unread: false, created_at: ago(400), updated_at: ago(30), ...o,
  });
  const reports = [
    report(0, say.documents[0], { status: "reviewed", current_version: 2, updated_at: ago(2) }),
    report(1, say.documents[1], { unread: true, updated_at: ago(1) }),
    report(3, say.documents[3], { status: "released", released_version: 1, released_at: ago(300), updated_at: ago(300) }),
  ];
  const artifact = {
    id: uuid(722), kind: "report", title: say.documents[2], application: "admin", auto: false, task_id: uuid(732), conversation_id: "photos", unread: false, created_at: ago(27), updated_at: ago(27),
  };
  const version = (number, kind, hours) => ({ version: number, parent_version: number > 1 ? number - 1 : null, kind, note: "", content_hash: `h${number}`, meta: { complete: true }, created_at: ago(hours) });
  const versions = [version(1, "agent", 50), version(2, "revision", 2)];
  const comments = say.comments.map(([anchor, text], i) => ({ id: uuid(750 + i), version: 2, anchor, text, author: "person", resolved: false, created_at: ago(1) }));
  return {
    "/api/reports": { reports },
    "/api/artifacts": { artifacts: [artifact], unread: 0 },
    [`/api/reports/${REPORT_ID}`]: { ...reports[0], shown: { ...versions[1], body: say.report }, comments },
    [`/api/reports/${REPORT_ID}/versions`]: { versions },
  };
}

function handbook(say) {
  const pages = say.wiki.map(([folder, title, categories], i) => ({
    id: uuid(740 + i), section: folder, folder, categories, title, path: `${folder}/${title}`, current_version: i ? 1 : 2, source_node_id: null, created_at: ago(300), updated_at: ago(20 + i * 30),
  }));
  const version = (number, hours) => ({ version: number, parent_version: null, kind: "agent", note: "", content_hash: `w${number}`, meta: {}, created_at: ago(hours) });
  return {
    "/api/wiki/pages": {
      sections: [...new Set(pages.map((p) => p.folder))].map((name) => ({ name, pages: pages.filter((p) => p.folder === name) })),
      categories: pages.flatMap((p) => p.categories),
    },
    [`/api/wiki/pages/${WIKI_ID}`]: { ...pages[0], shown: { ...version(2, 20), body: say.page }, versions: [version(1, 300), version(2, 20)] },
  };
}

function infrastructure(say) {
  const pages = say.kb.map(([name, kind, title, aliases, depends_on], i) => ({
    name, kind, title, aliases, depends_on, verified_on: day(48 + i * 24), verified_how: "live", scope: "open", version: i ? 1 : 2, stale: false, updated_at: ago(48 + i * 24),
  }));
  const [first] = pages;
  const [title, ...lines] = say.text;
  const header = `name: ${first.name} · kind: profile · aliases: nas · depends on: · verified: ${first.verified_on} live · scope: open`;
  const change = (id, [reason, before, after], created) => ({
    id, at: ago(48 + (2 - id) * 200), author: "Ada", kind: "edit", reason,
    pages: [{ name: first.name, version: id, deleted: false, created, diff: [...(before ? [`-${before}`] : []), `+${after}`] }],
  });
  return {
    "/api/kb/pages": { pages },
    [`/api/kb/pages/${first.name}`]: { ...first, text: [title, header, "", ...lines].join("\n"), dependents: pages.filter((p) => p.depends_on.includes(first.name)).map((p) => p.name) },
    "/api/kb/history": { changes: [change(2, say.changes[0], false), change(1, say.changes[1], true)] },
  };
}

function researches(say) {
  const run = (n, question, o) => ({ id: uuid(760 + n), question, status: "running", progress: null, error: null, error_code: null, error_args: null, report_id: null, ...o });
  return { "/api/research/runs": { runs: [run(0, say.research[0], { progress: say.progress }), run(1, say.research[1], { status: "ok", report_id: REPORT_ID })] } };
}

/** The answers by address, in one language. */
export function documentsIn(lang) {
  const say = WORDS[lang];
  return { ...results(say, lang), ...handbook(say), ...infrastructure(say), ...researches(say) };
}
