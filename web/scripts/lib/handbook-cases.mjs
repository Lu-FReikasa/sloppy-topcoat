// The cases in the pictures of the handbook pages (handbook-data.mjs), in the language of the picture:
// two areas, one case with its entries and its history. Invented; the shapes come from README.md's
// data, the lines of the history are worded as the hub words them (project_events.py). The case
// "Topcoat" holds what agents work on: an issue, a large task and a task in several iterations.
import { readmeAnswer } from "./readme-data.mjs";

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

/** The case that is open in the pictures, and the entry that is open beside its list. */
export const CASE_ID = uuid(102);
export const ENTRY_ID = uuid(204);
export const WORK_CASE_ID = uuid(106);
export const ISSUE_ID = uuid(251);
export const LARGE_ID = uuid(261);
export const ROUNDS_ID = uuid(262);

const WORDS = {
  en: {
    cases: ["Home lab", "Backups that restore", "Move to the new switch", "Band", "Inbox"],
    about: "Every machine is backed up at night, and a restore is tried once a month.",
    topics: ["Plan", "Restore", "Results"],
    tasks: ["Name one place for all backups", "Compare three backup tools", "List what each machine must keep", "Try a full restore on a spare disk", "Order a second disk", "Write down how a restore works"],
    reports: ["Tool B restores single files fastest", "Which disk may be wiped for the test?"],
    body: "Restore the newest backup of the photo server onto the spare disk and start it there.\n\n- [x] Clear the spare disk\n- [ ] Restore the newest backup\n- [ ] Compare ten photos with the originals\n",
    labels: ["storage", "waits for parts"],
    events: ["Case created", "Created", "Label added", "Completed", "Report added", "Status changed", "Text changed"],
    work: {
      topics: ["Issues", "Plans"],
      issue: "The setlist forgets its order after a reload",
      problem: "I moved the third song to the top. After a reload it is back in its old place.",
      plan: { summary: "The new order is only kept in the window. It has to be saved when a song is dropped.", do: "Save the order when a song is dropped, not only when the window closes", test: "Drops a song, loads the list again and expects the new order" },
      fix: "Save the order of a setlist when a song is dropped",
      large: "Print a whole setlist as one PDF",
      steps: [
        ["Collect the sheets of a setlist", "One list with every sheet in the order of the setlist.", "store"],
        ["An address that returns the PDF", "The hub answers with one file for the whole list.", "api"],
        ["The button \u201cPrint the setlist\u201d", "The button stands beside the list and says when the file is ready.", "gui"],
      ],
      rounds: "A theme for late evenings",
      feedback: "Darker, and without the moving background",
      requirement: "Text stays easy to read",
    },
  },
  de: {
    cases: ["Heimlabor", "Backups, die sich zurückholen lassen", "Umzug auf den neuen Switch", "Band", "Eingang"],
    about: "Jeder Rechner wird nachts gesichert, und einmal im Monat wird das Zurückspielen geprobt.",
    topics: ["Plan", "Zurückspielen", "Ergebnisse"],
    tasks: ["Einen Ort für alle Backups festlegen", "Drei Backup-Programme vergleichen", "Aufschreiben, was jeder Rechner behalten muss", "Ganzes Backup auf der freien Platte zurückspielen", "Zweite Platte bestellen", "Beschreiben, wie das Zurückspielen geht"],
    reports: ["Programm B holt einzelne Dateien am schnellsten zurück", "Welche Platte darf für den Test gelöscht werden?"],
    body: "Das neueste Backup des Fotoservers auf die freie Platte zurückspielen und dort starten.\n\n- [x] Freie Platte leeren\n- [ ] Neuestes Backup zurückspielen\n- [ ] Zehn Fotos mit den Originalen vergleichen\n",
    labels: ["Speicher", "wartet auf Teile"],
    events: ["Akte angelegt", "Angelegt", "Label gesetzt", "Erledigt", "Bericht abgelegt", "Status geändert", "Text geändert"],
    work: {
      topics: ["Issues", "Vorhaben"],
      issue: "Die Setlist vergisst ihre Reihenfolge nach dem Neuladen",
      problem: "Ich habe das dritte Lied nach oben gezogen. Nach dem Neuladen steht es wieder am alten Platz.",
      plan: { summary: "Die neue Reihenfolge steht nur im Fenster. Sie muss gespeichert werden, sobald ein Lied abgelegt wird.", do: "Die Reihenfolge speichern, wenn ein Lied abgelegt wird, nicht erst beim Schließen des Fensters", test: "Legt ein Lied ab, lädt die Liste neu und erwartet die neue Reihenfolge" },
      fix: "Reihenfolge der Setlist beim Ablegen eines Liedes speichern",
      large: "Eine ganze Setlist als ein PDF drucken",
      steps: [
        ["Die Sheets einer Setlist sammeln", "Eine Liste mit allen Sheets in der Reihenfolge der Setlist.", "store"],
        ["Eine Adresse, die das PDF liefert", "Der Hub antwortet mit einer Datei für die ganze Liste.", "api"],
        ["Der Knopf „Setlist drucken“", "Der Knopf steht neben der Liste und sagt, wann die Datei fertig ist.", "gui"],
      ],
      rounds: "Ein Theme für späte Abende",
      feedback: "Dunkler und ohne den bewegten Hintergrund",
      requirement: "Text bleibt gut lesbar",
    },
  },
};

/** What agents work on: the entries of the case "Topcoat" and what their panels ask the hub for.
 *  The shapes are those of issue_fixes.fix_view, vorhaben.view and project_iterations.iteration_view. */
function workIn(say, project, topic, task) {
  const ref = (number) => `${project.title} ${number}`;
  const heading = (n, number, title) => ({ ...topic, id: uuid(n), project_id: project.id, number, ref: ref(number), title, priority: 0 });
  const entry = (n, number, title, parent, o) => ({ ...task, id: uuid(n), project_id: project.id, number, ref: ref(number), title, parent_id: uuid(parent), application: null, due_at: null, labels: [], priority: 0, body: "", ...o });
  const layers = say.steps.map(([title, goal, layer], i) => ({
    id: `s${i + 1}`, node_id: uuid(270 + i), number: `2.1.${i + 1}`, title, goal, layer, files: [], new_files: [], accept: [],
    depends_on: i ? [`s${i}`] : [], state: ["done", "running", "waiting"][i], status: ["done", "in_progress", "todo"][i], result: null,
    next: ["fertig", "läuft", "startet, wenn die Abhängigkeiten fertig sind"][i],
  }));
  const nodes = [
    heading(250, "1", say.topics[0]),
    entry(251, "1.1", say.issue, 250, { status: "in_review", application: "dev", body: `Art: issue\n\n${say.problem}` }),
    heading(260, "2", say.topics[1]),
    entry(261, "2.1", say.large, 260, { status: "todo" }),
    ...layers.map((sub, i) => entry(270 + i, sub.number, sub.title, 261, { status: sub.status, body: "```teilaufgabe\n{}\n```" })),
    entry(262, "2.2", say.rounds, 260, { status: "in_review", application: "dev" }),
  ];
  const path = "web/src/sheets/Setlists.tsx";
  const branch = "topcoat/issue-1-1";
  return {
    [`/api/project/projects/${project.id}`]: { project, nodes },
    [`/api/project/nodes/${ISSUE_ID}/fixes`]: {
      plan: { summary: say.plan.summary, steps: [{ path, symbol: "Setlists.drop", where: "in", do: say.plan.do }], test: { path: "web/src/sheets/Setlists.order.test.tsx", do: say.plan.test } },
      fixes: [{
        id: uuid(280), issue_id: ISSUE_ID, summary: say.fix, state: "passed", edits: [{ path, old: "", new: "" }], files: [], branch, base_commit: null, commit: null,
        diff: `--- a/${path}\n+++ b/${path}\n@@ -42,3 +42,4 @@\n   setOrder(next);\n+  void api.saveSetlist(id, next);\n }`, diff_sha256: "0", core_paths: [],
        tests: { state: "passed", output: "" }, rollout: null, error: null, failure_print: null, created_at: ago(3), updated_at: ago(2),
      }],
      probe_mandate: null, probe_scope: "", selftest: null,
    },
    [`/api/project/nodes/${LARGE_ID}/large-task`]: {
      large_task: { id: LARGE_ID, project_id: project.id, project: project.title, number: "2.1", title: say.large, branch: "topcoat/v-2-1", state: "running", scope: { id: uuid(281), state: "active", expires_at: ago(-300) } },
      subtasks: layers, rollout: { ready: false },
    },
    [`/api/project/nodes/${ROUNDS_ID}/iterations`]: {
      task: ROUNDS_ID, iterating: false, requirements: [{ id: "r1", text: say.requirement }, { id: "r2", text: say.feedback, from: 2 }],
      iterations: [0, 1].map((i) => ({ id: uuid(290 + i), number: `2.2.${i + 1}`, iteration: i + 1, based_on: i ? "2.2.1" : null, feedback: i ? say.feedback : null, theme: true, created_at: ago(30 - i * 20) })),
    },
  };
}

/** The answers the page of the cases asks for in one language. */
export function casesIn(lang) {
  const say = WORDS[lang];
  const list = readmeAnswer("/api/project/projects", {});
  const projects = list.projects.map((project, i) => ({ ...project, title: say.cases[i], description: project.id === CASE_ID ? say.about : "" }));
  const work = { ...projects.find((project) => project.id === uuid(105)), id: WORK_CASE_ID, title: "Topcoat" };
  projects.splice(3, 0, work); // the list has the cases of an area together
  const [topic, task] = readmeAnswer(`/api/project/projects/${CASE_ID}`, {}).nodes;
  const label = (n) => ({ ...(task.labels?.[0] ?? {}), id: uuid(230 + n), title: say.labels[n], color: null });
  const entry = (n, number, title, o) => ({ ...task, id: uuid(n), number, ref: `${say.cases[1]} ${number}`, title, application: null, due_at: null, labels: [], ...o });
  const heading = (n, number, title) => ({ ...topic, id: uuid(n), number, ref: `${say.cases[1]} ${number}`, title, priority: 0 });
  const report = (n, number, title, kind) => entry(n, number, title, { parent_id: uuid(220), kind: "report", report_kind: kind, status: null, priority: 0, body: title });
  const nodes = [
    heading(200, "1", say.topics[0]),
    entry(201, "1.1", say.tasks[0], { parent_id: uuid(200), status: "done", priority: 0, progress: 100 }),
    entry(202, "1.2", say.tasks[1], { parent_id: uuid(200), status: "in_review", priority: 2, application: "research" }),
    entry(203, "1.3", say.tasks[2], { parent_id: uuid(200), status: "in_progress", priority: 2, labels: [label(0)] }),
    heading(210, "2", say.topics[1]),
    entry(204, "2.1", say.tasks[3], { parent_id: uuid(210), status: "in_progress", priority: 3, progress: 33, body: say.body, due_at: ago(-50), labels: [label(0)] }),
    entry(205, "2.2", say.tasks[4], { parent_id: uuid(210), status: "blocked", priority: 1, labels: [label(1)] }),
    entry(206, "2.3", say.tasks[5], { parent_id: uuid(210), status: "todo", priority: 1, due_at: ago(-190) }),
    heading(220, "3", say.topics[2]),
    report(221, "3.1", say.reports[0], "decision"),
    report(222, "3.2", say.reports[1], "question"),
  ];
  const line = (n, text, kind, hours, actor, id, payload) => {
    const node = nodes.find((one) => one.id === (id && uuid(id)));
    return {
      id: uuid(900 + n), seq: n, at: ago(hours), kind, label: { [lang]: say.events[text] }, project_id: CASE_ID, project_title: say.cases[1],
      node_id: node?.id ?? null, node_ref: node?.ref ?? null, node_title: node?.title ?? null, group_id: null, payload, reason: null,
      actor: { kind: actor, app: null, agent_task_id: null, chain_id: null, change_set_id: null },
    };
  };
  const events = [
    line(1, 0, "project.created", 300, "person", null, { title: say.cases[1] }),
    line(2, 1, "node.created", 299, "person", 201, { kind: "task", parent: "1" }),
    line(3, 1, "node.created", 298, "agent", 202, { kind: "task", parent: "1" }),
    line(4, 1, "node.created", 298, "agent", 203, { kind: "task", parent: "1" }),
    line(5, 2, "label.added", 290, "person", 203, { label: say.labels[0] }),
    line(6, 3, "node.completed", 170, "person", 201, null),
    line(7, 4, "report.added", 96, "agent", 221, { kind: "report", report_kind: "decision", parent: "3" }),
    line(8, 1, "node.created", 95, "person", 204, { kind: "task", parent: "2" }),
    line(9, 5, "node.status_changed", 26, "person", 204, null),
    line(10, 6, "body.changed", 25, "person", 204, null),
  ];
  return {
    "/api/project/projects": { ...list, projects },
    ...Object.fromEntries(projects.map((project) => [`/api/project/projects/${project.id}`, { project, nodes: project.id === CASE_ID ? nodes : [] }])),
    ...workIn(say.work, work, topic, task),
    [`/api/project/projects/${CASE_ID}/timeline`]: { events, next_after: null },
  };
}
