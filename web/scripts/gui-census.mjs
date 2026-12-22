// GUI census: every view of the GUI map (proto/ui/gui-map.json) and every tab in it, in the desktop
// overlay and the browser's navigation shell, at several window sizes and in both languages. For each:
// a picture, the tree of what a person can perceive and operate (lib/snapshot-page.mjs, the same tree
// browser.snapshot gives the agents) and what is wrong with it (lib/census-page.mjs: overflow, cut
// text, empty area; lib/census.mjs: untranslated text). One summary.md over all of it, so a reader (a
// person, Claude, a local model) sees where to look without opening every picture.
//
//   npm run build && npm run gui-census                        the faked hub (lib/census-data.mjs)
//   BASE=https://127.0.0.1:18443 TC_TOKEN=<dev token> npm run gui-census       a running hub
//
// scripts/dev/gui-census.sh does the second against the live hub: it forwards the hub's port over ssh
// and reads the token there, so it is never written to disk.
//
// It only looks. The clicks are navigation (a tab, a section of a view); a control whose name says
// that it acts is not pressed. The page's own writes (which windows are open) are answered here, any
// other is refused. Between the page and a running hub stands a gate that forwards nothing but GET and
// keeps the token (lib/live-hub.mjs). What the hub itself writes when it answers a GET stays the same as
// for a person who opens the page. With a running hub the output holds its real data (names, hosts):
// OUT inside a checkout of this repository is refused.
//
// OUT=gui-census, SIZES=1920x1080,1366x768, LANGS=de,en, SHELLS=overlay,nav, LOOK=terminal (faked hub),
// VIEWS=project,settings limits the views, SHOTS=0 skips the pictures, MAX_TABS=12 per row of tabs,
// OPEN="page.node=#/nodes/<id>;…" opens items of a running hub, DEEP="project=Topcoat>Board>2.66;…"
// clicks these texts one after the other, each captured. DIST=<dir> another build, PARALLEL=4 pages at a
// time, CHANNEL=msedge an installed browser, CHROMIUM=<path> a browser binary.
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { fakeAnswer, fakeRead, ITEMS } from "./lib/census-data.mjs";
import { censusInPage } from "./lib/census-page.mjs";
import { inEnglish, summaryOf, targetsOf, textsIn, translationCheck } from "./lib/census.mjs";
import { serve } from "./lib/fake-hub.mjs";
import { checkoutOf, readOnlyGate } from "./lib/live-hub.mjs";
import { snapshotInPage } from "./lib/snapshot-page.mjs";

const env = process.env;
const list = (v, sep = ",") => (v ?? "").split(sep).filter(Boolean);
const web = fileURLToPath(new URL("..", import.meta.url));
const read = (p) => JSON.parse(fs.readFileSync(path.join(web, p), "utf8"));

const live = !!env.BASE;
if (live && !env.TC_TOKEN) {
  console.error("BASE needs TC_TOKEN (scripts/dev/gui-census.sh sets both)");
  process.exit(2);
}
const out = env.OUT ?? "gui-census";
if (live && checkoutOf(out)) {
  console.error(`the census of a running hub holds its real data: set OUT to a folder outside ${checkoutOf(out)}`);
  process.exit(2);
}
const SIZES = list(env.SIZES ?? "1920x1080,1366x768").map((s) => s.split("x").map(Number));
const LANGS = list(env.LANGS ?? "de,en");
const SHELLS = list(env.SHELLS ?? "overlay,nav");
const look = env.LOOK ?? "terminal";
const maxTabs = Number(env.MAX_TABS ?? 12);
const shots = env.SHOTS !== "0";
// a tab whose name says it acts is not navigation
const ACTING = /^(l[öo]sch|delete|start\b|run|send|senden|speichern|save|apply|anwenden|einspielen|roll|\+|new|neu)/i;
const LOADING = /^((lade|loading)\b.{0,20}|.{0,40}\bgeladen ?)…$/i;
// what the desktop client puts into the page before it starts (overlay-check.mjs, overlay.rs), and its
// dark tint over a busy desktop, so the pictures look as they do for a person
const CLIENT = { version: "0.2.0", key: "ctrl+alt+Space", allKey: "AltGr+F", clipperKey: "ctrl+alt+C", effect: "blur", screens: 2 };
const DESK_CSS = `html.tc-overlay{background:linear-gradient(rgba(8,10,14,.59),rgba(8,10,14,.59)),
  repeating-linear-gradient(35deg,#3a6ea5 0 80px,#d98c3f 80px 160px,#6aa84f 160px 240px,#ece9e2 240px 320px) !important}`;

const pairs = (text, value) =>
  Object.fromEntries(list(text, ";").map((e) => [e.slice(0, e.indexOf("=")), value(e.slice(e.indexOf("=") + 1))]));
const items = live ? pairs(env.OPEN, (href) => ({ item: href })) : ITEMS;
const DEEP = pairs(env.DEEP, (v) => v.split(">"));
const { targets, closed } = targetsOf(read("../proto/ui/gui-map.json"), items, list(env.VIEWS));
for (const t of targets) if (!t.item) t.steps = DEEP[t.view.replace(/^page\./, "")] ?? DEEP[t.view] ?? [];
const catalogues = { en: read("src/i18n/en.json"), de: read("src/i18n/de.json") };
const untranslated = translationCheck(catalogues);
const english = inEnglish(catalogues);

const require = createRequire(import.meta.url);
function loadPlaywright() {
  for (const name of ["playwright", "playwright-core"])
    try {
      return require(require.resolve(name, { paths: [web, "/opt/node22/lib/node_modules", ...list(env.NODE_PATH, path.delimiter)] }));
    } catch {
      /* try the next one */
    }
  console.error("gui-census needs `playwright` or `playwright-core` (`npm ci` installs it) and a Chromium");
  process.exit(2);
}
const launch = { args: ["--no-sandbox"] };
if (env.CHROMIUM) launch.executablePath = env.CHROMIUM;
else if (env.CHANNEL) launch.channel = env.CHANNEL;

const slug = (s) =>
  String(s).toLowerCase().replace(/[^a-z0-9äöüß]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "x";

const rows = [];
const missed = new Set(closed.map((v) => `${v}: opens only at an item, and none is given (${live ? "OPEN" : "ITEMS in lib/census-data.mjs"})`));

/** One view in one variant, on a page of its own: opened by its address, then tab by tab. */
async function visit(ctx, base, target, { shell, w, h, lang }) {
  const page = await ctx.newPage();
  const variant = `${shell}-${w}x${h}-${lang}`;
  const key = [target.view.replace(/^page\./, ""), target.item].filter(Boolean).join(" @");
  const errors = [];
  const data = [];
  let prefs = null;
  let pending = 0;
  let loads = 0;
  let last = Date.now();
  page.on("pageerror", (e) => errors.push({ kind: "error", at: "page", what: e.message.split("\n")[0].slice(0, 200) }));
  page.on("console", (m) => {
    if (/Content Security Policy/i.test(m.text())) errors.push({ kind: "error", at: "page", what: m.text().split("\n")[0].slice(0, 200) });
  });
  // code and answers alike: a page loads its chunk first and asks the hub after that
  const stream = (r) => r.url().includes("/api/stream");
  const over = (r) => {
    if (stream(r)) return;
    pending--;
    last = Date.now();
  };
  page.on("request", (r) => (stream(r) ? undefined : pending++));
  page.on("requestfinished", over);
  page.on("requestfailed", over);
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const at = new URL(request.url()).pathname;
    if (at === "/api/stream" && request.method() === "GET") return route.continue();
    const answer = (body, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    try {
      if (request.method() !== "GET") {
        if (at !== "/api/ui/prefs") {
          const read = live ? undefined : fakeRead(at);
          return await (read ? answer(read) : answer({ detail: "the census only reads" }, 403));
        }
        prefs = { ...prefs, ...request.postDataJSON() };
        return await answer(prefs);
      }
      if (at === "/api/ui/prefs" && prefs) return await answer(prefs);
      let body;
      if (live) {
        const res = await route.fetch();
        if (!res.ok() || !/json/.test(res.headers()["content-type"] ?? "")) return await route.fulfill({ response: res });
        body = await res.json();
        // the census opens each view alone, whatever is open on the person's own desktop
        if (at === "/api/ui/bootstrap") body.prefs = { ...body.prefs, desktop: { open: [], minimised: [], focus: null, maximised: null, views: {} } };
        if (at === "/api/me") body.language = lang;
      } else body = fakeAnswer(at, { lang, look });
      if (body === undefined) return await answer({ detail: "not found" }, 404);
      if (at === "/api/ui/bootstrap") prefs = body.prefs;
      data.push(...textsIn(body));
      return await answer(body);
    } catch {
      return undefined; // the page was closed meanwhile
    }
  });
  const settle = async () => {
    last = Date.now();
    for (const end = Date.now() + 10_000; Date.now() < end; await page.waitForTimeout(50))
      if (!pending && Date.now() - last > 300 && (Date.now() > end - 8000 || !(await page.getByText(LOADING).filter({ visible: true }).count()))) return;
  };
  const scope = target.view.startsWith("shell.") ? "body" : shell === "overlay" ? ".dt-focused .ws-page, .dt-focused .ws-failed" : ".ws-page, .ws-failed";

  const capture = async (labels) => {
    const tab = labels.map(english);
    const m = await page.evaluate(censusInPage, { scope, perKind: 8 });
    if (!m) return missed.add(`${key}: nothing is drawn (${variant})`);
    const snap = await page.evaluate(
      ([fn, sel]) => {
        const el = [...document.querySelectorAll(sel)].filter((e) => e.getClientRects().length).pop();
        window.__tcRefs = new Map([["view", el]]);
        return new Function(`return (${fn})`)()({ scope: "view", layout: true, maxNodes: 1500 });
      },
      [snapshotInPage.toString(), scope],
    );
    const findings = [...errors.splice(0), ...m.findings.filter((f) => f.kind !== "empty" || scope !== "body"), ...untranslated(lang, m.texts, data.join("\n"))];
    const count = (re) => snap.nodes.filter((n) => re.test(n.role)).length;
    const name = [slug(target.view.replace(/^page\./, "")), target.item, ...tab.map(slug), variant].filter(Boolean).join("--");
    rows.push({
      name, variant, key: [key, ...tab].join(" / "), app: target.view, view: target.item, tab: tab.join(" / "),
      buttons: count(/^(button|menuitem)$/),
      fields: count(/^(textbox|searchbox|spinbutton|checkbox|radio|slider|switch)$/),
      selects: count(/^(combobox|listbox)$/),
      links: count(/^link$/),
      disabled: m.disabled, empty: m.empty, findings, more: m.more,
      controls: snap.nodes
        .filter((n) => /^(button|menuitem|tab|link|textbox|searchbox|spinbutton|checkbox|radio|slider|switch|combobox|listbox)$/.test(n.role))
        .map(({ role, name: label, state, box }) => ({ role, name: label, state, box })),
    });
    const tree = snap.nodes.map((n) => `${"  ".repeat(Math.min(n.d, 12))}${n.role} "${n.name}"${n.state ? ` ${JSON.stringify(n.state)}` : ""}`);
    if (snap.omitted) tree.push(`… ${snap.omitted} more`);
    const wrong = findings.map((f) => `- ${f.kind} ${f.at}: ${f.what}`);
    fs.writeFileSync(path.join(out, `${name}.txt`), [`# ${[key, ...tab].join(" / ")} (${variant})`, "", "# findings", ...wrong, "", "# tree", ...tree, ""].join("\n"));
    if (shots) await page.screenshot({ path: path.join(out, `${name}.png`) });
  };

  // the rows of tabs in the view, and the list of sections some views have on their left
  const tabRows = () =>
    page.evaluate((sel) => {
      const view = [...document.querySelectorAll(sel)].filter((e) => e.getClientRects().length).pop();
      // a tree of pages is a <nav> too: only a flat list counts
      return [...(view?.querySelectorAll('[role="tablist"], nav') ?? [])].map((row) =>
        [...row.querySelectorAll(row.tagName === "NAV" ? ":scope > button" : '[role="tab"]')]
          .filter((b) => b.checkVisibility() && !b.disabled)
          .map((b) => ({ name: b.textContent.replace(/\s+/g, " ").trim(), on: b.getAttribute("aria-selected") === "true" || !!b.getAttribute("aria-current") })),
      );
    }, scope);
  const press = async (name) => {
    const tab = page.locator('.ws-page [role="tab"], .ws-page nav > button').filter({ visible: true }).and(page.getByText(name, { exact: true })).first();
    await tab.click({ timeout: 5000 });
    await settle();
  };
  const open = async () => {
    // the number makes it another page: a change behind the "#" alone would not load it again
    await page.goto(`${base}/?${shell === "overlay" ? "overlay=1&screen=s1&" : ""}census=${++loads}${target.href}`);
    await page.waitForSelector(scope, { timeout: 10_000 }).catch(() => undefined);
    await settle();
    if (shell === "overlay") await page.addStyleTag({ content: DESK_CSS }).catch(() => undefined);
  };
  const tabs = async (above, seen) => {
    const found = (await tabRows()).map((row) => row.filter((t) => t.name && !seen.has(t.name) && !ACTING.test(t.name) && !data.includes(t.name)).slice(0, maxTabs));
    for (const t of found.flat()) seen.add(t.name);
    // the inner rows first: a click on an outer tab takes them away
    for (const row of found.reverse())
      for (const { name } of row.filter((t) => !t.on)) {
        const clicked = await (async () => {
          // a tab that failed took the row of tabs with it
          if (await page.locator(".ws-failed").count()) {
            await open();
            for (const outer of above) await press(outer);
          }
          await press(name);
        })().then(() => true, () => false);
        if (!clicked) {
          missed.add(`${key} / ${[...above, name].join(" / ")}: the tab cannot be clicked (${variant})`);
          continue;
        }
        await capture([...above, name]);
        if (above.length < 1) await tabs([...above, name], seen);
      }
  };

  // which page is drawn; undefined on a hub whose GUI does not say it yet
  const moduleShown = () =>
    page.evaluate((sel) => [...document.querySelectorAll(sel)].filter((e) => e.getClientRects().length).pop()?.dataset.module, scope);

  try {
    await open();
    const shown = await moduleShown();
    // a page may be a section of another view (the memory in Settings); Start is where an address leads
    // that has no place in any program
    if (shown === "page.home" && target.view !== "page.home") {
      missed.add(`${key}: ${target.href} leads to Start (${variant})`);
      return;
    }
    // an item that is opened by clicks counts from the last of them
    if (!target.item || !target.steps.length) await capture([]);
    for (const [i, step] of target.steps.entries()) {
      const view = page.locator(scope).last();
      const named = (exact) => view.getByRole("button", { name: step, exact, includeHidden: true }).first();
      const tries = [named(true), view.getByText(step, { exact: true }).first(), named(false)];
      let clicked = false;
      for (const at of tries) {
        if (clicked || !(await at.count())) continue;
        // a control in a closed menu: open the menu, and close it again
        const menu = await at.evaluateHandle((el) => el.closest("details:not([open])"));
        const flip = (el) => el && (el.open = !el.open);
        await menu.evaluate(flip);
        clicked = await at.click({ timeout: 2000 }).then(() => true, () => false);
        await menu.evaluate(flip).catch(() => undefined);
      }
      if (!clicked) {
        missed.add(`${key}: "${step}" not found, the steps end there (${variant})`);
        break;
      }
      await settle();
      if (!target.item) await capture(target.steps.slice(0, i + 1));
    }
    const at = target.steps.length && target.item ? await moduleShown() : target.view;
    if (at === undefined || at === target.view) {
      if (target.item && target.steps.length) await capture([]);
    } else missed.add(`${key}: ${target.steps.join(" > ")} leads to ${at} (${variant})`);
    if (!target.item && !target.steps.length && scope !== "body") await tabs([], new Set());
  } finally {
    await page.close();
  }
}

const gate = live ? await readOnlyGate(env.BASE, env.TC_TOKEN) : null;
if (gate) {
  // a wrong token would give hundreds of pictures of the sign-in page
  const me = await fetch(`${gate.base}/api/me`, { headers: { authorization: `Bearer ${gate.token}` } });
  if (!me.ok) {
    console.error(`the hub answered ${me.status}: ${(await me.text()).slice(0, 200)}`);
    process.exit(1);
  }
}
fs.mkdirSync(out, { recursive: true });
const browser = await loadPlaywright().chromium.launch(launch);
const server = live ? null : await serve(env.DIST ?? path.join(web, "dist"));
const base = gate?.base ?? `http://127.0.0.1:${server.address().port}`;
const started = Date.now();
try {
  for (const shell of SHELLS)
    for (const [w, h] of SIZES)
      for (const lang of LANGS) {
        const ctx = await browser.newContext({
          viewport: { width: w, height: h },
          locale: lang,
          reducedMotion: "reduce",
        });
        await ctx.addInitScript(
          ([tok, l, s, client, faked]) => {
            localStorage.setItem("topcoat.devToken", tok);
            localStorage.setItem("topcoat.language", l);
            localStorage.setItem("topcoat.shell", s === "overlay" ? "windows" : s);
            if (s === "overlay") window.topcoatClient = Object.assign(window.topcoatClient || {}, { config: client });
            // the faked hub's live stream: open and silent, so the page is "connected"
            const real = window.fetch;
            if (faked)
              window.fetch = (at, init) =>
                String(at?.url ?? at).includes("/api/stream") ? Promise.resolve(new Response(new ReadableStream({}), { headers: { "content-type": "text/event-stream" } })) : real(at, init);
          },
          [gate?.token ?? "t", lang, shell, CLIENT, !live],
        );
        // the frame around the views is one of its own
        const jobs = [...targets];
        if (!list(env.VIEWS).length) jobs.unshift({ view: shell === "overlay" ? "shell.windows" : "shell.nav", item: "", href: "#/v/home", steps: [] });
        const worker = async () => {
          for (let t = jobs.shift(); t; t = jobs.shift())
            await visit(ctx, base, t, { shell, w, h, lang }).catch((e) => missed.add(`${t.view}: ${String(e.message).split("\n")[0]}`));
        };
        await Promise.all(Array.from({ length: Number(env.PARALLEL ?? 4) }, worker));
        await ctx.close();
        console.log(`${shell} ${w}x${h} ${lang}: ${rows.length} captures, ${Math.round((Date.now() - started) / 1000)} s`);
      }
} finally {
  await browser.close();
  server?.close();
  gate?.close();
}
if (gate?.refused.length) console.log(`refused at the gate: ${[...new Set(gate.refused)].join(", ")}`);

const order = new Map(["shell.nav", "shell.windows", ...targets.map((t) => t.view)].map((v, i) => [v, i]));
rows.sort((a, b) => order.get(a.app) - order.get(b.app));
fs.writeFileSync(path.join(out, "views.json"), JSON.stringify(rows, null, 1));
fs.writeFileSync(
  path.join(out, "summary.md"),
  summaryOf(rows, { title: `GUI census ${new Date().toISOString().slice(0, 16)} (${live ? "running hub" : "faked hub"})`, missed: [...missed] }),
);
console.log(`${rows.length} captures -> ${path.join(out, "summary.md")}`);
