// The pictures of the handbook pages: how each one is reached, and which state of a window it shows.
import { createHash } from "node:crypto";
import { CASE_ID, ENTRY_ID, ISSUE_ID, LARGE_ID, ROUNDS_ID, WORK_CASE_ID } from "./handbook-cases.mjs";
import { CHAT_ID } from "./handbook-chat.mjs";
import { SHEET_ID } from "./handbook-data.mjs";
import { COMPUTE_ID, COPIED, MODEL, TOOLS_ID } from "./handbook-homelab.mjs";
import { REPORT_ID, WIKI_ID } from "./handbook-documents.mjs";
import { TASK_ID } from "./handbook-start.mjs";

// an empty desktop opens no document from its address, so the list opens it
const OPEN_REPORT = `.shelf-list a[href$="${REPORT_ID}"]`;

/** By view and by the name the picture has in proto/ui/handbook/<view>.json: the address, what is
 *  pressed there (role and catalogue key, or as `click` selectors where the name is no fixed text), the
 *  list whose first real entry is chosen, and what must stand there before the picture is taken. */
export const SHOTS = {
  "page.home": {
    overview: { href: "#/v/home", ready: ".home-machines" },
    action: { href: "#/v/home", click: ["[data-kind=proposal] .home-line"], ready: ".home-card" },
    memory: { href: "#/v/home", click: ["[data-kind=memory_question] .home-line"], ready: "[data-testid=question-card]" },
  },
  "page.running": { running: { href: "#/v/running", ready: ".home-list" } },
  "page.handovers": { list: { href: "#/v/handovers", ready: "[data-testid=handover]" } },
  "page.tasks": { task: { href: `#/tasks/${TASK_ID}`, ready: ".findings" } },
  "page.chat": {
    chat: { href: `#/chat/${CHAT_ID}`, ready: "[data-testid=akten-chip]" },
    options: { href: `#/chat/${CHAT_ID}`, click: ["[data-testid=talk-options] summary"], ready: ".talk-options-panel" },
  },
  "page.incognito": { tab: { href: "#/v/incognito", click: [".incognito-tabs button"], ready: ".incognito-messages .talk-assistant" } },
  "page.voice": { talk: { href: "#/v/voice", click: [".voice-list button"], ready: ".voice-line" } },
  "page.project": {
    // topics with three entries start folded
    case: { href: `#/project/${CASE_ID}`, click: Array(2).fill(".project-toggle:text('▸')"), ready: ".project-entries" },
    board: { href: `#/project/${CASE_ID}`, press: [["button", "project.viewBoard"]], ready: ".project-board" },
    entry: { href: `#/project/${CASE_ID}/${ENTRY_ID}`, ready: ".project-detail" },
    timeline: { href: `#/project/${CASE_ID}`, press: [["tab", "project.timelineTab"]], ready: ".project-event" },
    // the click also brings the part of a long entry into view
    issue: { href: `#/project/${WORK_CASE_ID}/${ISSUE_ID}`, click: [".project-fix-output summary"], ready: ".project-fix-output[open]" },
    large: { href: `#/project/${WORK_CASE_ID}/${LARGE_ID}`, click: ["[data-testid=workshop-scope]"], ready: ".subtask-stages" },
    iterations: { href: `#/project/${WORK_CASE_ID}/${ROUNDS_ID}`, click: [".project-iterations textarea"], ready: ".project-iteration-list" },
  },
  "page.overview": {
    list: { href: "#/v/overview", ready: "[data-testid=machine-table]" },
    add: { href: "#/v/overview", press: [["button", "header.addNode"]], ready: "[data-testid=pair-code]" },
    arrange: { href: "#/v/overview", press: [["button", "machines.arrange"]], ready: "[data-testid=machines-list]" },
    map: { href: "#/v/overview", press: [["button", "infra.title"]], ready: "[data-testid=infra-card-switch]" },
  },
  "page.models": {
    list: { href: "#/v/models", click: [`[data-testid="catalogue-row-${MODEL}"] button`], ready: "[data-testid=model-stored]" },
    copy: { href: "#/v/models", click: [`[data-testid="catalogue-row-${COPIED}"] button`, "[data-testid=model-stored] ~ td .actions button:nth-of-type(2)"], ready: ".transfer-targets input" },
  },
  "page.model": { model: { href: `#/admin/models/${MODEL}`, ready: ".transfers" } },
  // the last click also brings the lower part of a long tab into view
  "page.node": {
    models: { href: `#/nodes/${COMPUTE_ID}`, press: [["tab", "nodeTabs.models"]], click: ["[data-testid=node-panel-models] tbody tr:last-child td:nth-child(2)"], ready: "[data-testid=node-panel-models] table" },
    inventory: { href: `#/nodes/${TOOLS_ID}`, press: [["tab", "nodeTabs.inventory"]], click: ["[data-testid=inventory-container] tr:last-child td"], ready: "[data-testid=inventory-container]" },
    rights: { href: `#/nodes/${TOOLS_ID}`, press: [["tab", "nodeTabs.rights"]], click: [".run-capability textarea"], ready: ".run-capability" },
    settings: { href: `#/nodes/${COMPUTE_ID}`, press: [["tab", "nodeTabs.maintenance"]], click: [".fold:has(> summary h2):nth-of-type(4) summary", ".fold[open] button", ".node-config-section:nth-of-type(2) .node-config-label"], ready: ".node-config-form" },
  },
  "page.releases": { build: { href: "#/v/releases", click: [".release-builds button", ".release-sign input"], ready: ".release-sign" } },
  "page.machine-files": { file: { href: "#/v/machine-files", click: [".machine-row", "[data-testid=machine-entry]"], ready: ".machine-text" } },
  "page.repos": {
    local: { href: "#/v/repos", click: ["[data-testid=local-repo] .repo-actions button"], ready: "[data-testid=repo-branch]" },
    // a click into the last field brings the form into view
    external: { href: "#/v/repos", click: [".dev-repos > form:last-of-type input[type=password]"], ready: "[data-testid=external-repos]" },
  },
  "page.workshop": { change: { href: "#/v/workshop", click: ["[data-testid=workshop-repo]:last-of-type .dialog-actions button:nth-of-type(2)", "[data-testid=workshop-repo]:last-of-type .diff"], ready: ".diff" } },
  "page.files": { file: { href: "#/v/files", click: ["[data-testid=files-row]", "[data-testid=files-row]:nth-of-type(3)", ".files-readerhead code"], ready: "[data-testid=files-line]" } },
  // the last click brings the lower part of a long section into view
  "page.settings": {
    assistant: { href: "#/v/settings/assistant", ready: "[data-setting=assistant-name]" },
    look: { href: "#/v/settings/appearance", ready: "[data-testid=look-gallery]" },
    persona: { href: "#/v/settings/assistant", click: ["[data-setting=assistant-persona] h2", "[data-testid=persona-card] strong"], ready: ".persona-section" },
    rules: { href: "#/v/settings/assistant", click: ["[data-setting=assistant-rules] .core-add textarea"], ready: "[data-testid=core-item]" },
    memory: { href: "#/v/settings/memory", click: ["[data-testid=memory-item]:last-child .memory-text"], ready: "[data-testid=memory-item]" },
    tags: { href: "#/v/settings/memory", press: [["tab", "memory.tabs.tags"]], click: ["[data-testid=tag-node] [data-testid=tag-node] .linklike:last-child", "[data-testid=tag-edit] input"], ready: "[data-testid=tag-edit]" },
    pools: { href: "#/v/settings/distribution", click: ["[data-testid=pool-node-amd] input[type=number]"], ready: "[data-testid=pool-node-amd]" },
    table: { href: "#/v/settings/distribution", click: ["[data-testid=row-chat] select"], ready: "[data-testid=row-chat]" },
    bench: { href: "#/v/settings/measurements", ready: "[data-testid=bench-ratings]" },
    policy: { href: "#/v/settings/parameters", click: ["[data-testid=chat-policy] input"], ready: "[data-testid=chat-policy]" },
    flow: { href: "#/v/settings/flows", click: ["[data-testid=block-revise]"], ready: "[data-testid=block-editor]" },
    plugins: { href: "#/v/settings/plugins", click: ["[data-testid=plugin-row]:last-child button"], ready: "[data-testid=plugin-detail]" },
    rights: { href: "#/v/settings/rights", ready: ".ws-admin" },
    identities: { href: "#/v/settings/identities", ready: "[data-testid=identity-source]" },
    sources: { href: "#/v/settings/sources", ready: "[data-testid=knowledge-source]" },
    maintenance: { href: "#/v/settings/maintenance", click: ["[data-testid=care-run] summary"], ready: "[data-testid=care-run] details[open]" },
    themes: { href: "#/v/settings/themes", click: ["[data-testid=theme-list] button", "[data-testid=theme-editor] input"], ready: "[data-testid=theme-editor]" },
  },
  "page.theme-workshop": { workshop: { href: "#/v/theme-workshop", ready: "[data-testid=theme-workshop]" } },
  "page.sheets": {
    library: { href: "#/v/sheets", ready: "[data-testid=sheets-list]" },
    new: { href: "#/v/sheets", press: [["button", "sheets.new.open"]], ready: "[role=dialog]" },
    sheet: { href: `#/sheets/${SHEET_ID}`, ready: ".sheet-tabs" },
    history: { href: `#/sheets/${SHEET_ID}`, press: [["tab", "sheets.tab.history"]], ready: ".sheet-tabs" },
    setlists: { href: "#/v/sheets", click: [".setlist-picker li:nth-child(2) button"], ready: "[data-testid=setlist-items]" },
    print: { href: "#/v/sheets", press: [["button", "sheets.print.list"]], ready: "[role=dialog]" },
  },
  "page.wiki": { page: { href: `#/wiki/${WIKI_ID}`, ready: "[data-testid=wiki-open]" } },
  "page.library": { list: { href: "#/v/library", ready: ".shelf-list" } },
  "page.document": {
    report: { href: "#/v/library", click: [OPEN_REPORT], ready: "[data-testid=report-paper]" },
    comments: { href: "#/v/library", click: [OPEN_REPORT, "[role=tab]:nth-of-type(3)"], ready: "[data-testid=report-comments]" },
  },
  "page.research": { runs: { href: "#/v/research", ready: "[data-testid=research-run]" } },
  "page.kb": {
    page: { href: "#/v/kb", click: [".kb-list button"], ready: "[data-testid=kb-view]" },
    history: { href: "#/v/kb", press: [["button", "kb.allChanges"]], click: ["[data-testid=kb-change] summary"], ready: "[data-testid=kb-change] details[open]" },
  },
};

/** The label of a catalogue key as a pattern: a count or a name in it can be anything. */
export function labelled(catalogue, key) {
  const text = key.split(".").reduce((at, part) => at?.[part], catalogue);
  if (typeof text !== "string") throw new Error(`no text ${key} in the catalogue`);
  const plain = text.split(/\{\{\w+\}\}/).map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return new RegExp(`^${plain.join(".*")}$`);
}

/** The names of a view of the GUI map and of its controls in one language, as a hash: the hub makes
 *  the same one from its own map (handbook_pictures.fingerprint) and compares. */
export function fingerprint(view, lang) {
  const lines = [view[lang], ...(view.controls ?? []).map((c) => [c.kind, c.key, c[lang]].join("\t"))];
  return createHash("sha256").update(lines.join("\n")).digest("hex");
}
