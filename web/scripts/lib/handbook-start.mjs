// What stands on the Overview, under "Running now", in the hand-overs and in a task in the pictures of
// the handbook pages (handbook-data.mjs), in the language of the picture. Invented, placeholder names
// only; the titles are worded as the hub words them (overview_titles.py, work_names.py).
const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();

/** The task that is open in the pictures. */
export const TASK_ID = uuid(800);

const WORDS = {
  en: {
    chats: ["Photo server restarts", "Compare backup tools", "Setlist for Saturday", "Reverse proxy for the handbook"],
    akte: "Backups that restore",
    waiting: ["tools-docker: restart the container photos", "Backups that restore: 3 new entries, 1 change", "How long should old photos be kept?"],
    restart: {
      reason: "The container has been hanging since the import last night.",
      effect: "Container photos is stopped (it gets up to 10 s to stop cleanly) and started again. Its service is unreachable meanwhile.",
      who_notices: "Everyone who uses photos: connections to it are cut for a few seconds.",
      way_back: "Nothing to undo: the container starts again by itself.",
    },
    notice: ["Reminder: Try a full restore", "The spare disk is free from today."],
    notes: ["The backup runs at 02:00", "The backup runs at 03:00"],
    question: "When does the backup run?",
    answer: "Answer in the chat “Setlist for Saturday”",
    research: "Which switch fits a rack 25 cm deep?",
    queued: "List what each machine must keep",
    digest: "Take notes from 2 chats",
    ended: "Check free space on every machine",
    done: ["Compare three backup tools", "Check free space on every machine", "Script for the database dump"],
    handovers: [
      ["Why was the photo server slow last night?", "Find out what kept the photo server busy between 02:00 and 03:00.", "A short summary with the cause."],
      ["Which backup tool restores single files fastest?", "Compare three tools for a small home lab.", "A table with a recommendation."],
      ["Is there enough space for another month of photos?", "Check the free space and how fast it shrinks.", "One number and how sure it is."],
    ],
    summary: "Yes: 1.2 TB are free, and a month of photos takes about 90 GB.",
    task: {
      title: "Why did the photo server restart last night?",
      summary: "The container photos was ended three times last night because it reached its memory limit.",
      findings: ["The system ended the process at 02:14, 02:31 and 02:52 for lack of memory.", "The limit is 1 GB; the nightly import needs about 1.6 GB."],
      next: "Raise the memory limit of photos to 2 GB.",
      excerpts: ["02:14:07 worker exited: out of memory", "Memory: 1073741824"],
    },
  },
  de: {
    chats: ["Neustarts des Fotoservers", "Backup-Werkzeuge vergleichen", "Setliste für Samstag", "Reverse Proxy für das Handbuch"],
    akte: "Backups, die sich zurückholen lassen",
    waiting: ["tools-docker: den Container photos neu starten", "Backups, die sich zurückholen lassen: 3 neue Einträge, 1 Änderung", "Wie lange sollen alte Fotos aufgehoben werden?"],
    restart: {
      reason: "Der Container hängt seit dem Import letzte Nacht.",
      effect: "Der Container photos wird angehalten (bis zu 10 s zum sauberen Beenden) und neu gestartet. Sein Dienst ist solange nicht erreichbar.",
      who_notices: "Alle, die photos nutzen: Verbindungen brechen für ein paar Sekunden ab.",
      way_back: "Es gibt nichts zurückzunehmen: der Container startet von selbst wieder.",
    },
    notice: ["Erinnerung: Eine ganze Wiederherstellung ausprobieren", "Die Reserveplatte ist ab heute frei."],
    notes: ["Das Backup läuft um 02:00", "Das Backup läuft um 03:00"],
    question: "Wann läuft das Backup?",
    answer: "Antwort im Chat „Setliste für Samstag“",
    research: "Welcher Switch passt in einen 25 cm tiefen Schrank?",
    queued: "Auflisten, was jeder Rechner aufheben muss",
    digest: "Notizen aus 2 Chats ziehen",
    ended: "Freien Speicherplatz auf allen Rechnern prüfen",
    done: ["Drei Backup-Werkzeuge vergleichen", "Freien Speicherplatz auf allen Rechnern prüfen", "Skript für den Datenbank-Dump"],
    handovers: [
      ["Warum war der Fotoserver letzte Nacht langsam?", "Finde heraus, was den Fotoserver zwischen 02:00 und 03:00 beschäftigt hat.", "Eine kurze Zusammenfassung mit der Ursache."],
      ["Welches Backup-Werkzeug holt einzelne Dateien am schnellsten zurück?", "Vergleiche drei Werkzeuge für ein kleines Heimlabor.", "Eine Tabelle mit einer Empfehlung."],
      ["Reicht der Platz für einen weiteren Monat Fotos?", "Prüfe den freien Platz und wie schnell er schrumpft.", "Eine Zahl und wie sicher sie ist."],
    ],
    summary: "Ja: 1,2 TB sind frei, und ein Monat Fotos braucht etwa 90 GB.",
    task: {
      title: "Warum ist der Fotoserver letzte Nacht neu gestartet?",
      summary: "Der Container photos wurde letzte Nacht dreimal beendet, weil er an seine Speichergrenze kam.",
      findings: ["Das System hat den Prozess um 02:14, 02:31 und 02:52 aus Speichermangel beendet.", "Die Grenze liegt bei 1 GB; der nächtliche Import braucht etwa 1,6 GB."],
      next: "Die Speichergrenze von photos auf 2 GB anheben.",
      excerpts: ["02:14:07 worker exited: out of memory", "Memory: 1073741824"],
    },
  },
};

function overview(say) {
  const akte = { id: uuid(102), title: say.akte };
  const open = (n, kind, application, title, minutes, o = {}) => ({ kind, ref_id: uuid(n), title, summary: "", application, created_at: ago(minutes), expires_at: null, akte: null, open: {}, ...o });
  const restart = {
    id: uuid(801), task_id: TASK_ID, origin: "task", node: "tools-docker", kind: "node_capability", capability: "docker.restart", input: { container: "photos", timeout_seconds: 10 },
    ...say.restart, evidence: [], preview: "", target: null, hash: "h", status: "pending", expires_at: ago(-24), created_at: ago(6), decided_at: null, result: null,
  };
  const question = {
    id: uuid(804), topic: "", origin: "chat", status: "open", question: say.question, resolution: null, created_at: ago(300), answered_at: null,
    candidates: say.notes.map((text, i) => ({ id: uuid(810 + i), text, at: ago(9000 - i * 7000), confirmed_count: 0, last_confirmed_at: null })),
  };
  const done = (n, application, title, minutes) => ({
    id: uuid(n), application, kind: "task_done", title, summary: "", ref: {}, urgent: false, unresolved: false, read: false, created_at: ago(minutes), read_at: null, resolved_at: null,
  });
  const line = (node, params, n) => ({ node, text: "", params, times: 1, item: uuid(n), at: ago(400) });
  return {
    waiting: [
      open(801, "proposal", "admin", say.waiting[0], 6, { proposal: restart, expires_at: restart.expires_at, open: { module: "page.tasks", props: { id: TASK_ID } } }),
      open(802, "change_set", "project", say.waiting[1], 40, { akte }),
      open(803, "question", "project", say.waiting[2], 95, { akte }),
    ],
    notices: [open(805, "notice", "project", say.notice[0], 130, { summary: say.notice[1], akte })],
    suggestions: [open(804, "memory_question", "chat", say.question, 300, { question })],
    done: [done(820, "research", say.done[0], 30), done(821, "admin", say.done[1], 130), done(822, "dev", say.done[2], 260)],
    reports: [
      { topic: "disk", nodes: ["node-storage"], items: [uuid(830)], findings: [line("node-storage", { problem: "/data 91 %" }, 830)] },
      { topic: "restart", nodes: ["tools-docker"], items: [uuid(830)], findings: [line("tools-docker", { component: "photos", event: "oom_killed" }, 830)] },
    ],
  };
}

function running(say) {
  const work = (n, kind, application, title, minutes, o = {}) => ({
    kind, ref_id: uuid(n), title, application, since: ago(minutes), nodes: [], reason: null, akte: null, open: { module: "page.tasks", props: { id: uuid(n) } },
    stop: { kind: "task", id: uuid(n) }, step: { code: "working", node: null }, origin: "person", ended: null, percent: null, detail: null, ...o,
  });
  const machine = (name, models, busy) => ({ name, state: "available", models, busy });
  return {
    running: [
      work(840, "answer", "chat", say.answer, 0.2, { nodes: ["node-amd"], origin: "chat" }),
      work(841, "program", "research", say.research, 4, { nodes: ["node-nvidia"] }),
      work(842, "task", "admin", say.queued, 2, { reason: { code: "node", node: "node-nvidia", nodes: null, ahead: 0, before: say.research }, step: { code: "queued", node: null }, akte: { id: uuid(102), title: say.akte } }),
      work(843, "digest", "chat", say.digest, 1, { nodes: ["node-nvidia"], open: {}, stop: null, origin: "hub" }),
      work(844, "task", "admin", say.ended, 0.3, { step: null, stop: null, ended: "done" }),
    ],
    machines: [machine("node-amd", ["example-large"], true), machine("node-nvidia", ["example-small"], true)],
  };
}

function handovers(say) {
  const row = (n, [question, asked, expected], from, to, status, o = {}) => ({
    id: uuid(850 + n), from_application: from, to_application: to, conversation_id: null, target_conversation_id: null, task_id: null,
    dossier: { question, asked, expected, context: [], withheld: [] }, hash: "0".repeat(64), class: "public", status, result_summary: null, error: null, has_file: true, knowledge_path: null,
    created_at: ago(20 + n * 90), sent_at: null, finished_at: null, ...o,
  });
  const [first, second, third] = say.handovers;
  return {
    handovers: [
      row(0, first, "chat", "admin", "proposed"),
      row(1, second, "chat", "research", "sent", { sent_at: ago(100) }),
      row(2, third, "chat", "admin", "done", { sent_at: ago(190), finished_at: ago(180), result_summary: say.summary }),
    ],
  };
}

function task(say) {
  const { title, summary, findings, next, excerpts } = say.task;
  const tools = [["docker.logs", { container: "photos" }], ["docker.inspect", { container: "photos" }]];
  const steps = tools.flatMap(([capability, input], i) => [
    { seq: i * 2 + 1, kind: "assistant", data: { content: JSON.stringify({ action: "tool", node: "tools-docker", capability, input, reason: "" }) }, created_at: ago(40 - i) },
    { seq: i * 2 + 2, kind: "observation", data: { kind: "tool", text: excerpts[i], evidence: `E${i + 1}`, tool: { node: "tools-docker", capability, input, ok: true } }, created_at: ago(40 - i) },
  ]);
  return {
    id: TASK_ID, title, prompt: title, model: "example-large", via: "chat", kind: "single", conversation_id: null, deadline_at: null, status: "done", stop_reason: null, error: null, summary,
    diagnosis: { summary, findings: findings.map((claim, i) => ({ claim, tag: "live", evidence: [`E${i + 1}`], confirm_with: "" })), next, notes: [] },
    step_count: steps.length, tool_calls: tools.length, runs: 1, created_at: ago(41), started_at: ago(41), finished_at: ago(38), updated_at: ago(38),
    steps, proposals: [], children: [],
    evidence: tools.map(([capability, input], i) => ({ ref: `E${i + 1}`, tag: "live", source: { node: "tools-docker", capability, input, at: ago(40 - i) }, excerpt: excerpts[i], bytes: excerpts[i].length, created_at: ago(40 - i) })),
  };
}

/** The answers by address, in one language. `talks`: the open conversations, which get its titles. */
export function startIn(lang, talks) {
  const say = WORDS[lang];
  const seen = overview(say);
  return {
    "/api/conversations": talks.map((talk, i) => ({ ...talk, title: say.chats[i] })),
    "/api/overview": seen,
    "/api/overview/count": { waiting: seen.waiting.length, notices: seen.notices.length },
    "/api/overview/running": running(say),
    "/api/handovers": handovers(say),
    [`/api/agent/tasks/${TASK_ID}`]: task(say),
  };
}
