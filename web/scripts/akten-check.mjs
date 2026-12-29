#!/usr/bin/env node
// Layout check of the Akten page (project/ProjectPage.tsx) in a real browser, with an Akte as large as
// a real one: a topic with 84 tasks, long titles, tasks in every column, a machine that is offline.
// It holds the faults of 2026-12-22 (it fails on the page before them):
// - an Akte opens as a list; the board is one visible click away and the next Akte is a list again;
// - in the tree the fold arrow and the number of children stand on one line;
// - in the window's opening size every title of the tree has room (0 px at 1280, 2026-12-23);
// - there an entry stands right of the one it belongs to, and the desktop itself does not get longer;
// - the "View" options cover no column of the board;
// - an opened card takes the place of the board, from its top; going back brings the board to where it
//   was, with the focus on the card, in the visible part of the page and of the board;
// - Esc in the overlay goes back too, it does not hide the overlay;
// - without "Planning" nothing of the calendar, Gantt, templates, reminders, estimates, or start date
//   shows; with it all of it is there;
// - the system's inbox project reads "Not assigned" / "Nicht zugeordnet";
// - nothing scrolls the page sideways, no page error.
// The desktop client's overlay first (`?overlay=1`, as overlay-check.mjs loads it), then the browser's
// navigation shell; English and German.
//
//   npm run build && npm run akten-layout      (needs the `playwright` package and a Chromium)
//
// SIZES=1366x768, LANGS=en, SHELLS=nav and LOOKS=terminal limit the run; DIST=<dir> checks another build;
// PARALLEL=1 runs one page at a time;
// SHOTS=<dir> keeps a screenshot of each step; CHROMIUM=<path> uses another browser binary.
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { JSON_ROUTES, serve, watchCsp } from "./lib/fake-hub.mjs";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  const paths = [process.cwd(), "/opt/node22/lib/node_modules", ...(process.env.NODE_PATH ?? "").split(/[:;]/)];
  for (const p of paths.filter(Boolean)) {
    try {
      return require(require.resolve("playwright", { paths: [p] }));
    } catch {
      /* try the next place */
    }
  }
  console.error("akten-check needs the `playwright` package (`npm ci` installs it) and a Chromium (`npx playwright install chromium`).");
  process.exit(2);
}
const { chromium } = loadPlaywright();

const dist = process.env.DIST ?? join(fileURLToPath(new URL("..", import.meta.url)), "dist");
const SIZES = (process.env.SIZES ?? "1920x1080,1366x768,1280x800").split(",").map((s) => s.split("x").map(Number));
const LANGS = (process.env.LANGS ?? "en,de").split(",");
const SHELLS = (process.env.SHELLS ?? "overlay,nav").split(",");
const LOOKS = (process.env.LOOKS ?? "terminal,schreibtisch").split(",");
const SHOTS = process.env.SHOTS;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const PARALLEL = Number(process.env.PARALLEL ?? 3);
const MIN_TITLE_PX = 60; // narrower, only the number and the kind of an entry are left
const MIN_PANEL_PX = 320; // narrower, the open entry's form is a strip
// what the desktop client puts into the page before it starts (overlay-check.mjs, overlay.rs)
const CLIENT = { version: "0.2.0", key: "ctrl+alt+Space", allKey: "AltGr+F", clipperKey: "ctrl+alt+C", effect: "blur", screens: 2 };
const TEXTS = {
  en: { board: "Board", inbox: "Not assigned", planning: ["Calendar", "Gantt", "Templates", "Save as template", "Reminders", "Estimate"] },
  de: { board: "Board", inbox: "Nicht zugeordnet", planning: ["Kalender", "Gantt", "Vorlagen", "Als Vorlage speichern", "Erinnerungen", "Schätzung"] },
};

// --- an Akte of a real size -------------------------------------------------------------------------

const LONG = "Die Übersetzungen der Einstellungsseite gegenlesen und jede Abweichung vom Glossar mit Fundstelle in die Liste eintragen";
const STATUSES = ["todo", "in_progress", "in_review", "blocked", "done"];
const node = (o) => ({
  project_id: "p2", ref: `Topcoat ${o.number}`, parent_id: null, kind: "task", report_kind: null, body: "", status: "todo",
  depends_on: [], answer: null, answered_at: null, revision: 1, updated_at: null, labels: [], ...o,
});
const NODES = [
  node({ id: "n1", number: "1", title: "Issues", kind: "topic", status: null }),
  ...Array.from({ length: 84 }, (_, i) => node({
    id: `t${i + 1}`, number: `1.${i + 1}`, parent_id: "n1",
    title: i % 3 === 0 ? `${LONG} (${i + 1})` : `Punkt ${i + 1}: Texte prüfen`,
    status: STATUSES[i % STATUSES.length], priority: i % 6,
    start_at: "2026-12-01T08:00:00Z", due_at: i % 4 === 0 ? "2026-12-30T16:00:00Z" : null, estimate_minutes: 30,
    ...(i % 5 === 3 ? { application: "admin", body: "node-nvidia ist offline." } : {}),
  })),
  node({ id: "n2", number: "2", title: "Dokumentation", kind: "topic", status: null }),
  node({ id: "r1", number: "2.1", parent_id: "n2", title: "Notiz zum Build", kind: "report", report_kind: "note", status: null }),
];
const project = (o) => ({
  description: "", status: "active", scope: {}, parent_id: null, favorite: false, report_orders: true, confidential: false,
  color: null, identifier: null, trashed_at: null, revision: 1, created_at: null, updated_at: null, too_deep: false, inbox: false, ...o,
});
const PROJECTS = [
  project({ id: "p1", title: "Entwicklung" }),
  project({ id: "p2", title: "Topcoat", parent_id: "p1" }),
  project({ id: "p3", title: "Haushalt" }),
  project({ id: "p4", title: "Eingang", inbox: true }),
];
const EMPTY = {
  views: [], change_sets: [], nodes: [], events: [], versions: [], labels: [], chains: [], mandates: [], fixes: [], iterations: [],
  projects: [], items: [], relations: [], templates: [], reminders: [], stale_change_sets: 0, total: 0, next_after: null,
};
const MACHINES = [
  { name: "node-amd", online: true, status: "online" },
  { name: "node-nvidia", online: false, status: "offline" },
];

const problems = [];
let runs = 0;
const fail = (where, what) => problems.push(`${where}: ${what}`);

/** Runs in the page: what the tree and its rows look like. */
function measureTree() {
  const lines = (el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    return new Set([...r.getClientRects()].filter((q) => q.width > 0).map((q) => Math.round(q.top))).size;
  };
  const tree = document.querySelector(".project-tree");
  const root = document.querySelector(".project");
  return {
    list: !!tree?.querySelector(".project-list"),
    board: !!tree?.querySelector(".project-board"),
    toggles: [...(tree?.querySelectorAll("button.project-toggle") ?? [])].map((b) => ({
      text: b.textContent.trim(), lines: lines(b), cut: b.scrollWidth > b.clientWidth + 1,
    })),
    sideways: document.documentElement.scrollWidth - innerWidth,
    rootSideways: root.scrollWidth - root.clientWidth,
    side: document.querySelector(".project-projects")?.textContent ?? "",
  };
}

/** Runs in the page: the columns the open "View" options cover. */
function measureViewMenu() {
  const body = document.querySelector(".project-viewmenu-body");
  if (!body || body.getClientRects().length === 0) return null;
  const m = body.getBoundingClientRect();
  return {
    right: Math.round(m.right - innerWidth),
    covered: [...document.querySelectorAll(".project-column")]
      .filter((c) => {
        const r = c.getBoundingClientRect();
        return m.left < r.right - 1 && r.left < m.right - 1 && m.top < r.bottom - 1 && r.top < m.bottom - 1;
      })
      .map((c) => c.getAttribute("aria-label")),
  };
}

/** Runs in the page: the entry that is open in place of the board. */
function measureEntry() {
  const side = document.querySelector(".project-side");
  if (!side) return null;
  let port = document.querySelector(".project").parentElement;
  while (port && !/(auto|scroll)/.test(getComputedStyle(port).overflowY)) port = port.parentElement;
  const view = (port ?? document.documentElement).getBoundingClientRect();
  const shown = (q) => (document.querySelector(q)?.getClientRects().length ?? 0) > 0;
  return {
    // CSS size: the Schreibtisch look draws its windows scaled
    width: side.offsetWidth,
    top: Math.round(side.getBoundingClientRect().top - view.top),
    height: Math.round(view.height),
    besides: [".project-tree", ".project-projects"].filter(shown),
    // the entry's own lines that run out of it
    out: side.scrollWidth - side.clientWidth,
  };
}

/** Runs in the page: how far the card with the focus is out of the page or of the board. */
function measureCard() {
  const card = document.activeElement?.closest(".project-card");
  if (!card) return null;
  let port = document.querySelector(".project").parentElement;
  while (port && !/(auto|scroll)/.test(getComputedStyle(port).overflowY)) port = port.parentElement;
  const view = (port ?? document.documentElement).getBoundingClientRect();
  const board = document.querySelector(".project-board").getBoundingClientRect();
  const c = card.getBoundingClientRect();
  return {
    out: Math.round(Math.max(view.top - c.top, c.top + 20 - view.bottom, board.left - c.left, c.right - board.right)),
  };
}

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM ?? undefined, args: ["--no-sandbox"] });
const server = await serve(dist);
const base = `http://127.0.0.1:${server.address().port}/`;

async function open(shell, look, lang, [w, h], planning, where, maximised = "project") {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, locale: lang, reducedMotion: "reduce" });
  await ctx.addInitScript(([s, client]) => {
    localStorage.setItem("topcoat.devToken", "t");
    localStorage.setItem("topcoat.shell", s === "overlay" ? "windows" : s);
    if (s === "overlay") window.topcoatClient = Object.assign(window.topcoatClient || {}, { config: client });
  }, [shell, CLIENT]);
  const page = await ctx.newPage();
  watchCsp(page, (m) => problems.push(`content security policy: ${m}`));
  page.on("pageerror", (e) => fail(where, `page error: ${e.message}`));
  const boot = JSON_ROUTES["/api/ui/bootstrap"];
  let prefs = { ...boot.prefs, look, planning, desktop: { ...boot.prefs.desktop, open: ["project"], focus: "project", maximised } };
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const answer = (body) => route.fulfill({ status: body === undefined ? 404 : 200, contentType: "application/json", body: JSON.stringify(body ?? {}) });
    if (path === "/api/stream") return undefined; // stays open, as with a live hub
    if (path === "/api/ui/prefs") {
      if (route.request().method() === "PUT") prefs = { ...prefs, ...route.request().postDataJSON() };
      return answer(prefs);
    }
    if (path === "/api/me") return answer({ ...JSON_ROUTES[path], language: lang });
    if (path === "/api/nodes") return answer(MACHINES);
    if (path === "/api/project/projects") return answer({ projects: PROJECTS });
    const one = PROJECTS.find((p) => path === `/api/project/projects/${p.id}`);
    if (one) return answer({ project: one, nodes: one.id === "p2" ? NODES : [] });
    if (path.startsWith("/api/project/")) return answer(EMPTY);
    if (path === "/api/ui/bootstrap")
      return answer({
        ...boot, prefs,
        modules: [...boot.modules, { id: "page.project", kind: "page", admin: false, needs: null, allowed: true }],
        workspaces: [...boot.workspaces, { ...boot.workspaces[0], key: "project", title: "Akten", modules: ["page.project"], position: 40 }],
      });
    return answer(JSON_ROUTES[path]);
  });
  await page.goto(shell === "overlay" ? `${base}?overlay=1&screen=s1` : base);
  await page.waitForTimeout(500);
  if (shell === "nav") {
    await page.keyboard.press("Escape");
    await page.evaluate(() => (location.hash = "#/project"));
  }
  await page.waitForSelector(".project-projects", { timeout: 10000 }).catch(() => fail(where, "the page did not open"));
  return { ctx, page };
}

const pick = (page, title) =>
  page.locator(".project-projects .project-row", { hasText: title }).click({ timeout: 4000 }).then(() => page.waitForTimeout(250));

try {
  const jobs = LOOKS.flatMap((look) => SHELLS.flatMap((shell) => LANGS.flatMap((lang) => SIZES.map((size) => ({ look, shell, lang, size })))));
  if (SHELLS.includes("overlay"))
    jobs.push(...LOOKS.flatMap((look) => LANGS.flatMap((lang) => SIZES.map((size) => ({ look, lang, size, opening: true })))));
  const check = async ({ look, shell, lang, size }) => {
    const where = `${size.join("x")} ${lang} ${shell} ${look}`;
    const words = TEXTS[lang];
    const { ctx, page } = await open(shell, look, lang, size, false, where);
    const shot = async (name) => SHOTS && page.screenshot({ path: join(SHOTS, `${size.join("x")}-${lang}-${shell}-${look}-${name}.png`) });
    await pick(page, "Topcoat");

    // the list, folded: "▸ 84" on one line
    const tree = await page.evaluate(measureTree);
    runs++;
    await shot("list");
    if (!tree.list || tree.board) fail(`${where} list`, "an Akte does not open as a list");
    if (!tree.toggles.length) fail(`${where} list`, "no fold arrow");
    for (const g of tree.toggles) {
      if (g.lines > 1) fail(`${where} list`, `the fold arrow "${g.text}" stands on ${g.lines} lines`);
      if (g.cut) fail(`${where} list`, `the fold arrow "${g.text}" is cut`);
    }
    if (tree.sideways > 0 || tree.rootSideways > 1) fail(`${where} list`, "the page scrolls sideways");
    if (!tree.side.includes(words.inbox)) fail(`${where} list`, `the inbox project does not read "${words.inbox}"`);

    // the board: one visible click
    await page.locator(".project-tree").getByRole("button", { name: words.board, exact: true })
      .click({ timeout: 1500 }).catch(async () => {
        fail(`${where} board`, "the board is no visible switch");
        await page.locator(".project-viewmenu > summary").click({ timeout: 1500 }).catch(() => undefined);
        await page.getByRole("button", { name: words.board, exact: true }).click({ timeout: 1500 }).catch(() => undefined);
        await page.locator(".project-viewmenu > summary").click({ timeout: 1500 }).catch(() => undefined);
      });
    await page.waitForTimeout(200);
    await shot("board");
    // the "View" options, by keyboard focus of the button or the old summary
    const viewButton = page.locator(".project-viewmenu > summary, .project-viewmenu-button").first();
    await viewButton.click({ timeout: 1500 }).catch(() => fail(`${where} view`, "no View button"));
    await page.waitForTimeout(150);
    await shot("view");
    const menu = await page.evaluate(measureViewMenu);
    runs++;
    if (!menu) fail(`${where} view`, "the options do not open");
    else {
      if (menu.covered.length) fail(`${where} view`, `the options cover ${menu.covered.length} column(s): ${menu.covered.join(", ")}`);
      if (menu.right > 0) fail(`${where} view`, "the options leave the window");
    }
    const shown = await page.evaluate(() => document.querySelector(".project").innerText);
    for (const word of words.planning)
      if (shown.toLowerCase().includes(word.toLowerCase())) fail(`${where} view`, `"${word}" shows without Planning`);
    await viewButton.click({ timeout: 1500 }).catch(() => undefined);

    // a card far down in the person's column: it opens from its top, in place of the board
    const card = page.locator(".project-column.is-you .project-card .project-open").nth(9);
    const opens = async () => {
      await card.click({ timeout: 3000 }).catch(() => fail(`${where} card`, "the card cannot be opened"));
      await page.waitForTimeout(350);
    };
    await opens();
    await shot("card");
    const c = await page.evaluate(measureEntry);
    runs++;
    if (!c) fail(`${where} card`, "no entry");
    else {
      if (c.width < MIN_PANEL_PX) fail(`${where} card`, `the entry is ${c.width} px wide`);
      if (c.top < -1 || c.top > c.height / 2) fail(`${where} card`, `the entry starts at ${c.top} px of ${c.height}`);
      if (c.out > 1) fail(`${where} card`, `the entry's content runs ${c.out} px out of it`);
      if (c.besides.length) fail(`${where} card`, `${c.besides.join(" and ")} still show(s) beside the entry`);
      // of the dates only "due" is no planning function
      const dates = await page.locator(".project-side .project-extra input[type=datetime-local]").count();
      if (dates !== 1) fail(`${where} card`, `${dates} date fields without Planning`);
      const text = await page.evaluate(() => {
        for (const d of document.querySelectorAll(".project-side details.project-fold")) d.open = true;
        return document.querySelector(".project-side").innerText;
      });
      for (const word of words.planning)
        if (text.toLowerCase().includes(word.toLowerCase())) fail(`${where} card`, `"${word}" shows without Planning`);
    }

    // back by the button and by Esc: on the card, in sight
    const backs = [
      ["the button", () => page.locator(".project-side-bar button").first().click({ timeout: 1500 })],
      ["Esc", () => page.evaluate((o) => (o ? window.topcoatClient.escape() : undefined), shell === "overlay")
        .then(() => (shell === "overlay" ? undefined : page.keyboard.press("Escape")))],
    ];
    for (const [i, [by, back]] of backs.entries()) {
      if (i > 0) await opens();
      const wanted = await page.locator(".project-side").count();
      await back().catch(() => undefined);
      await page.waitForTimeout(250);
      runs++;
      if (!wanted || (await page.locator(".project-side").count())) {
        fail(`${where} card`, `the entry does not close by ${by}`);
        continue;
      }
      const seen = await page.evaluate(measureCard);
      if (!seen) fail(`${where} card`, `back by ${by}: the focus is on no card`);
      else if (seen.out > 0) fail(`${where} card`, `back by ${by}: the card is ${seen.out} px out of sight`);
    }

    // the next Akte is a list again
    await pick(page, "Haushalt").catch(() => undefined);
    await pick(page, "Topcoat").catch(() => undefined);
    const again = await page.evaluate(measureTree);
    runs++;
    if (again.board) fail(`${where} list`, "the next Akte opens as a board");
    await ctx.close();
  };
  // the window as it opens: the narrowest the tree gets on a screen of this size
  const checkOpening = async ({ look, lang, size }) => {
    const where = `${size.join("x")} ${lang} overlay ${look} opening size`;
    const { ctx, page } = await open("overlay", look, lang, size, false, where, null);
    await pick(page, "Topcoat");
    await page.locator(".project-tree button.project-toggle").first().click({ timeout: 1500 }).catch(() => fail(where, "no fold arrow"));
    await page.waitForTimeout(200);
    if (SHOTS) await page.screenshot({ path: join(SHOTS, `${size.join("x")}-${lang}-overlay-${look}-opening.png`) });
    const got = await page.evaluate(() => {
      const root = document.querySelector(".project");
      return {
        titles: [...document.querySelectorAll(".project-tree .project-list .project-name")].map((e) => ({ text: e.textContent, width: e.clientWidth })),
        sideways: root.scrollWidth - root.clientWidth,
        // text hidden for the eye must not lengthen what holds the windows: a scroll by script moves it
        stage: (() => {
          const stage = document.querySelector(".dt-stage");
          return stage.scrollHeight - stage.clientHeight;
        })(),
        rows: [...document.querySelectorAll(".project-tree .project-entries > li")].map((li) => ({
          number: li.querySelector(".project-number").textContent,
          left: li.querySelector(".project-number").getBoundingClientRect().left,
        })),
      };
    });
    runs++;
    if (got.titles.length < 10) fail(where, `only ${got.titles.length} titles in the tree`);
    const thin = got.titles.filter((x) => x.width < MIN_TITLE_PX);
    if (thin.length) fail(where, `${thin.length} title(s) under ${MIN_TITLE_PX} px, "${thin[0].text}" has ${thin[0].width} px`);
    if (got.sideways > 1) fail(where, `the page scrolls ${got.sideways} px sideways`);
    if (got.stage > 1) fail(where, `the desktop behind the window is ${got.stage} px too long`);
    const at = new Map(got.rows.map((x) => [x.number, x.left]));
    const out = got.rows.find((x) => x.left <= (at.get(x.number.replace(/\.[^.]*$/, "")) ?? -1) && x.number.includes("."));
    if (out) fail(where, `entry ${out.number} stands left of the one it belongs to`);
    await ctx.close();
  };
  // each run has a browser context of its own: a few at a time
  const worker = async () => {
    for (let job = jobs.shift(); job; job = jobs.shift()) await (job.opening ? checkOpening(job) : check(job));
  };
  await Promise.all(Array.from({ length: PARALLEL }, worker));

  // with "Planning" everything is back (one size: what shows does not depend on it)
  for (const lang of LANGS) {
    const where = `planning ${lang}`;
    const { ctx, page } = await open("nav", "terminal", lang, [1920, 1080], true, where);
    await pick(page, "Topcoat");
    await page.getByRole("button", { name: TEXTS[lang].board, exact: true }).click({ timeout: 1500 }).catch(() => fail(where, "no board"));
    await page.locator(".project-viewmenu > summary, .project-viewmenu-button").first().click({ timeout: 1500 }).catch(() => undefined);
    await page.locator(".project-head .project-menu-button").click({ timeout: 1500 }).catch(() => undefined);
    const text = [await page.evaluate(() => document.querySelector(".project").innerText)];
    await page.keyboard.press("Escape");
    await page.locator(".project-card .project-open").first().click({ timeout: 1500 }).catch(() => undefined);
    await page.waitForTimeout(250);
    text.push(await page.evaluate(() => {
      for (const d of document.querySelectorAll(".project-side details.project-fold")) d.open = true;
      return document.querySelector(".project").innerText;
    }));
    const dates = await page.locator(".project-side fieldset", { hasText: /Priorit/ }).locator("input[type=datetime-local]").count();
    if (dates !== 3) fail(where, `${dates} date fields, 3 expected`);
    runs++;
    if (SHOTS) await page.screenshot({ path: join(SHOTS, `planning-${lang}.png`) });
    for (const word of TEXTS[lang].planning)
      if (!text.join("\n").toLowerCase().includes(word.toLowerCase())) fail(where, `"${word}" is missing`);
    await ctx.close();
  }
} finally {
  await browser.close();
  server.close();
}

if (problems.length) {
  console.error(`akten-check: ${problems.length} problem(s) in ${runs} measurements`);
  for (const p of problems) console.error(`  ${p}`);
  process.exit(1);
}
console.log(`akten-check: ${runs} measurements, no problems`);
