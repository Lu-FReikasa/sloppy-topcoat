// The cases in the pictures of the handbook pages (handbook-data.mjs), in the language of the picture:
// two areas, one case with its entries and its history. Invented; the shapes come from README.md's
// data, the lines of the history are worded as the hub words them (project_events.py).
import { readmeAnswer } from "./readme-data.mjs";

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

/** The case that is open in the pictures, and the entry that is open beside its list. */
export const CASE_ID = uuid(102);
export const ENTRY_ID = uuid(204);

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
  },
};

/** The answers the page of the cases asks for in one language. */
export function casesIn(lang) {
  const say = WORDS[lang];
  const list = readmeAnswer("/api/project/projects", {});
  const projects = list.projects.map((project, i) => ({ ...project, title: say.cases[i], description: project.id === CASE_ID ? say.about : "" }));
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
    entry(206, "2.3", say.tasks[5], { parent_id: uuid(210), status: "todo", priority: 1, due_at: ago(-200) }),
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
    [`/api/project/projects/${CASE_ID}/timeline`]: { events, next_after: null },
  };
}
