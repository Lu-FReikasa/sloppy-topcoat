#!/usr/bin/env node
// Layout check of the navigation shell (webshell/WebShell.tsx) in a real browser, issue #74:
// - the shell fills the window: `.ws-body` ends at the bottom of the viewport, and a chat's view
//   fills the space below the crumb without overflowing it (the message box stays in the window);
// - nothing in the header scrolls sideways or is cut, at 320 and 360 px too, English and German;
// - the phone drawer opens below the header, closes on Escape and on a tap outside, and gives the
//   focus back to the menu button;
// - the user menu wraps its items on its own surface, stays inside the window, closes on Escape and
//   on a click outside, and gives the focus back to its button.
// - in the narrow layout every control of the memory page, the instructions page with its persona
//   questionnaire and the Machines table is a touch target of at least 40 px (touch.css, #601; the
//   old `npm run layout` measured these until #208).
// - the first-run dialog of a new person lies above the page, in the navigation shell, the
//   desktop and the overlay (#1002).
//
//   npm run build && npm run shell-layout      (needs the `playwright` package and a Chromium)
//
// The hub is faked (./lib/fake-hub.mjs). CI runs it in the web job (Chromium installed by the job).
// SIZES=320x640,1280x800, LANGS=en and LOOKS=terminal limit the run; DIST=<dir> checks another build; SHOTS=<dir> keeps a screenshot of each step.
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { JSON_ROUTES, serve, watchCsp } from "./lib/fake-hub.mjs";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  const paths = [process.cwd(), "/opt/node22/lib/node_modules", ...(process.env.NODE_PATH ?? "").split(":")];
  for (const p of paths.filter(Boolean)) {
    try {
      return require(require.resolve("playwright", { paths: [p] }));
    } catch {
      /* try the next place */
    }
  }
  console.error("shell-check needs the `playwright` package (`npm ci` installs it) and a Chromium (`npx playwright install chromium`).");
  process.exit(2);
}
const { chromium } = loadPlaywright();

const dist = process.env.DIST ?? join(fileURLToPath(new URL("..", import.meta.url)), "dist");
// 400 px is the first width where the search shows its text: the tightest header
const SIZES = (process.env.SIZES ?? "320x640,360x740,390x844,400x800,768x1024,1280x800,1366x768")
  .split(",")
  .map((s) => s.split("x").map(Number));
const LANGS = (process.env.LANGS ?? "en,de").split(",");
const LOOKS = (process.env.LOOKS ?? "terminal,leitstand,schreibtisch").split(",");
const SHOTS = process.env.SHOTS;
// a long name, as a person may have one: it must shorten, not push the header wider
const NAME = "Maximiliane Ostermann-Brüggemeier";
const NARROW_PX = 760; // layout/useNarrow.ts

const problems = [];
let runs = 0;
const fail = (where, what) => problems.push(`${where}: ${what}`);

/** Runs in the page: the shell's boxes and what scrolls or is cut. */
function measure() {
  const box = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height };
  };
  const q = (s) => document.querySelector(s);
  const cut = [];
  // inside a box that shortens its text with an ellipsis, the rest is hidden on purpose
  const shortened = (el) => {
    for (let p = el.parentElement; p && !p.matches(".ws-top"); p = p.parentElement)
      if (getComputedStyle(p).textOverflow === "ellipsis" && getComputedStyle(p).overflowX !== "visible") return true;
    return false;
  };
  // text kept for screen readers only (clipped to a 1 px box, e.g. the status words on a phone) is
  // hidden on purpose too
  const screenReaderOnly = (el) => {
    const s = getComputedStyle(el);
    return s.clipPath === "inset(50%)" || (s.position === "absolute" && el.clientWidth <= 1 && s.overflow === "hidden");
  };
  for (const el of document.querySelectorAll(".ws-top, .ws-top *")) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || getComputedStyle(el).visibility === "hidden" || shortened(el) || screenReaderOnly(el)) continue;
    if (r.right > window.innerWidth + 0.5 || r.left < -0.5) cut.push(`${el.className || el.tagName} leaves the window`);
    // text that shortens with an ellipsis is meant to; anything else wider than its box is cut
    if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).textOverflow !== "ellipsis" && el.clientWidth > 0)
      cut.push(`${el.className || el.tagName} is cut (${el.scrollWidth} > ${el.clientWidth})`);
  }
  return {
    vw: window.innerWidth,
    vh: window.innerHeight,
    pageScrollX: document.documentElement.scrollWidth - window.innerWidth,
    pageScrollY: document.documentElement.scrollHeight - window.innerHeight,
    top: box(q(".ws-top")),
    body: box(q(".ws-body")),
    main: q(".ws-main") && { overflow: q(".ws-main").scrollHeight - q(".ws-main").clientHeight },
    composer: box(q(".talk-composer")),
    side: box(q(".ws-side")),
    sideShown: !!q(".ws-side") && getComputedStyle(q(".ws-side")).display !== "none",
    burger: box(q(".ws-burger")),
    backdrop: box(q(".ws-backdrop")),
    cut,
  };
}

/** Runs in the page: the controls in the main area (and an open dialog) smaller than the touch floor
 *  of touch.css (40 px high; buttons, tabs, role=button and its stand-alone links 40 px wide too). */
function smallTargets(floor) {
  const roots = [...document.querySelectorAll(".ws-main, [role='dialog']")];
  const sel0 =
    "button, select, summary, [role='tab'], [role='button'], " +
    "input:not([type='checkbox']):not([type='radio']):not([type='color']):not([type='hidden']):not([type='file'])";
  // the links touch.css lifts to 40 px because they stand on their own
  const links = ".archive-list li > a, td.model-name > a, .mt-title > a, .mt-chips li > a, .link-row > a";
  const sel = sel0 + ", " + links;
  const wide = "button, [role='tab'], [role='button'], " + links;
  const out = [];
  const seen = new Set();
  const name = (el) =>
    `${el.tagName.toLowerCase()}${el.className && typeof el.className === "string" ? "." + el.className.split(" ")[0] : ""}` +
    ` "${(el.getAttribute("aria-label") || el.textContent || el.getAttribute("placeholder") || "").trim().slice(0, 30)}"`;
  for (const root of roots)
    for (const el of root.querySelectorAll(sel)) {
      if (seen.has(el)) continue;
      seen.add(el);
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      if (r.width === 0 || r.height === 0 || s.visibility === "hidden" || s.display === "none") continue;
      if (el.closest("[aria-hidden='true'], .sr-only")) continue;
      if (r.height < floor - 0.5) out.push(`${name(el)} is ${r.height.toFixed(0)} px high`);
      else if (el.matches(wide) && r.width < floor - 0.5) out.push(`${name(el)} is ${r.width.toFixed(0)} px wide`);
    }
  // a checkbox or a radio is hit through its label
  for (const root of roots)
    for (const box of root.querySelectorAll("input[type='checkbox'], input[type='radio']")) {
      const label = box.closest("label");
      const r = (label ?? box).getBoundingClientRect();
      if (r.width === 0 || getComputedStyle(box).display === "none") continue;
      if (r.height < floor - 0.5) out.push(`${label ? "the label of" : "a label-less"} ${box.type} "${(label?.textContent ?? "").trim().slice(0, 30)}" is ${r.height.toFixed(0)} px high`);
    }
  return out;
}

/** Runs in the page: the user menu's surface against its items. */
function measureMenu() {
  const menu = document.querySelector(".ws-me-menu");
  if (!menu) return null;
  const r = menu.getBoundingClientRect();
  const items = [...menu.children].map((c) => c.getBoundingClientRect());
  return {
    vw: window.innerWidth,
    vh: window.innerHeight,
    menu: { top: r.top, bottom: r.bottom, left: r.left, right: r.right },
    outside: items.filter((i) => i.top < r.top - 0.5 || i.bottom > r.bottom + 0.5 || i.left < r.left - 0.5 || i.right > r.right + 0.5).length,
    // what a person sees in the middle of the menu is the menu, not the page under it
    hitsMenu: menu.contains(document.elementFromPoint((r.left + r.right) / 2, r.bottom - 3)),
  };
}

/** Runs in the page: what lies over the open dialog, looked at in a grid of points. The backdrop is
 *  part of it and fills the window, so what covers it beside the dialog's own box (the taskbar) counts. */
function overDialog() {
  const dialog = document.querySelector("[role='dialog']");
  if (!dialog) return ["there is no dialog"];
  const layer = dialog.closest(".dialog-backdrop") ?? dialog;
  const r = layer.getBoundingClientRect();
  const over = new Set();
  for (let y = Math.max(r.top, 0) + 4; y < Math.min(r.bottom, window.innerHeight); y += 12)
    for (let x = Math.max(r.left, 0) + 4; x < Math.min(r.right, window.innerWidth); x += 12) {
      const hit = document.elementFromPoint(x, y);
      if (hit && !layer.contains(hit)) over.add(`${hit.tagName.toLowerCase()}.${String(hit.className).split(" ")[0]}`);
    }
  return [...over];
}

/** Clicks like a person; false when something else covers it (that is the finding). */
const tap = (page, sel) => page.click(sel, { timeout: 2000 }).then(() => true, () => false);
const focusOn = (page, sel) => page.evaluate((s) => !!document.activeElement?.matches(s), sel);

// the pages whose touch targets are measured (#601): the fake hub's memory program, and the
// instructions page and the Machines table as programs of their own. `ready` is what shows once the
// page has its data (a page that never gets there fails, so an error panel or an empty state is not
// measured instead); `open` is clicked before measuring.
const TARGET_PAGES = [
  { key: "memory", module: "page.memory", ready: "[role='tab']" },
  {
    key: "instructions",
    module: "page.instructions",
    open: { en: "Start the questionnaire", de: "Fragebogen starten" },
    ready: "[role='dialog'] input[type='radio']",
  },
  { key: "machines", module: "page.overview", ready: ".mt-row .mt-title > a" },
];

// The Machines table needs nodes; the shared fake hub has none, so this check serves its own: a
// machine with two nodes (one row, a chip per node) and a tools node (the second table).
const fakeNode = (id, name, roles) => ({
  id, name, os: "linux", arch: "amd64", state: "available", connected: true, last_seen: "2026-10-01T10:00:00Z",
  agent_version: "0.2.0", cpu: { model: "Fake CPU", cores: 8 }, ram_total_mb: 32768, ram_used_mb: 8192, roles,
  gpus: roles.includes("gpu") ? [{ index: 0, name: "Fake GPU", vendor: "amd", vram_total_mb: 24576, vram_used_mb: 8192 }] : [],
  runner: roles.includes("gpu") ? { type: "fake", available: true } : null, models: [], loaded: [],
});
const NODE_ROUTES = {
  "/api/nodes": [fakeNode("n1", "node-amd", ["gpu"]), fakeNode("n2", "node-amd-voice", ["gpu"]), fakeNode("n3", "tools-a", ["tools"])],
  "/api/machines": {
    machines: [{ key: "tower", name: "tower", kind: "physical", host: null, configured: true, nodes: ["node-amd", "node-amd-voice"] }],
    node_machine: { "node-amd": "tower", "node-amd-voice": "tower", "tools-a": "tools-a" },
  },
};
function withTargetPages(boot) {
  const have = new Set(boot.modules.map((m) => m.id));
  const modules = [...boot.modules];
  for (const p of TARGET_PAGES)
    if (!have.has(p.module)) modules.push({ id: p.module, kind: "page", admin: false, needs: null, allowed: true });
  const keys = new Set(boot.workspaces.map((w) => w.key));
  const workspaces = [...boot.workspaces];
  TARGET_PAGES.forEach((p, i) => {
    if (!keys.has(p.key))
      workspaces.push({ ...boot.workspaces[2], key: p.key, title: p.key[0].toUpperCase() + p.key.slice(1), modules: [p.module], position: 60 + i * 10 });
  });
  return { ...boot, modules, workspaces };
}

// the desktop of the first-run check: the memory page is the open program
const MEMORY_DESK = { open: ["memory"], minimised: [], focus: "memory", maximised: null, views: {} };

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM ?? undefined, args: ["--no-sandbox"] });
const server = await serve(dist);
const base = `http://127.0.0.1:${server.address().port}/`;
try {
  for (const look of LOOKS) for (const lang of LANGS) {
    for (const [w, h] of SIZES) {
      const where = `${w}x${h} ${lang} ${look}`;
      const narrow = w < NARROW_PX;
      const ctx = await browser.newContext({ viewport: { width: w, height: h }, locale: lang });
      await ctx.addInitScript(() => {
        localStorage.setItem("topcoat.devToken", "t");
        localStorage.setItem("topcoat.shell", "nav");
      });
      let firstRun = false; // a person who has not seen the questionnaire yet
      const page = await ctx.newPage();
      watchCsp(page, (m) => problems.push(`content security policy: ${m}`));
      await page.route("**/api/**", (route) => {
        const path = new URL(route.request().url()).pathname;
        if (path === "/api/stream") return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
        let body = NODE_ROUTES[path] ?? JSON_ROUTES[path];
        if (path === "/api/me") body = { ...body, name: NAME, language: lang };
        if (path === "/api/ui/bootstrap") body = withTargetPages({ ...body, prefs: { ...body.prefs, look, ...(firstRun && { desktop: MEMORY_DESK }) } });
        if (path === "/api/personas" && firstRun) body = { ...body, wizard: { state: null, show: true, banner: false } };
        return route.fulfill({ status: body === undefined ? 404 : 200, contentType: "application/json", body: JSON.stringify(body ?? {}) });
      });
      await page.goto(`${base}#/w/dev`);
      await page.waitForSelector(".ws-body", { timeout: 10000 }).catch(() => undefined);
      await page.waitForTimeout(250);
      const shot = async (name) => SHOTS && page.screenshot({ path: join(SHOTS, `${w}x${h}-${lang}-${look}-${name}.png`) });
      await shot("shell");

      // the frame: full height, no sideways scroll, nothing cut in the header
      const m = await page.evaluate(measure);
      runs++;
      if (!m.body) {
        fail(where, "no navigation shell drawn");
        await ctx.close();
        continue;
      }
      if (Math.abs(m.body.bottom - m.vh) > 1) fail(where, `.ws-body ends at ${m.body.bottom.toFixed(0)}, the window at ${m.vh}`);
      if (m.pageScrollX > 0) fail(where, `the page scrolls ${m.pageScrollX} px sideways`);
      if (m.pageScrollY > 0) fail(where, `the page scrolls ${m.pageScrollY} px down (the shell scrolls inside)`);
      for (const c of m.cut) fail(where, c);

      // a chat: the view fills the space below the crumb, the message box stays in the window
      await page.goto(`${base}#/w/chat`);
      await page.waitForSelector(".talk-composer", { timeout: 10000 }).catch(() => undefined);
      await page.waitForTimeout(250);
      const c = await page.evaluate(measure);
      await shot("chat");
      runs++;
      if (!c.composer) fail(`${where} chat`, "no message box");
      else if (c.composer.bottom > c.vh + 0.5) fail(`${where} chat`, `the message box ends at ${c.composer.bottom.toFixed(0)}, below the window (${c.vh})`);
      if (c.main && c.main.overflow > 0) fail(`${where} chat`, `the view overflows the shell's main area by ${c.main.overflow} px`);
      await page.goto(`${base}#/w/dev`);
      await page.waitForSelector(".ws-body", { timeout: 10000 }).catch(() => undefined);
      await page.waitForTimeout(150);

      if (narrow) {
        // the drawer: below the header, closes on Escape and on a tap outside, focus back on ☰
        await tap(page, ".ws-burger");
        await page.waitForTimeout(50);
        const open = await page.evaluate(measure);
        await shot("drawer");
        runs++;
        if (!open.sideShown) fail(`${where} drawer`, "does not open");
        else if (open.side.top < open.top.bottom - 0.5) fail(`${where} drawer`, "covers the header (and the menu button)");
        if (!open.backdrop) fail(`${where} drawer`, "has no backdrop to tap");
        await page.keyboard.press("Escape");
        await page.waitForTimeout(50);
        if ((await page.evaluate(measure)).sideShown) fail(`${where} drawer`, "stays open on Escape");
        if (!(await focusOn(page, ".ws-burger"))) fail(`${where} drawer`, "Escape does not return the focus to ☰");
        if (!(await tap(page, ".ws-burger"))) fail(`${where} drawer`, "☰ cannot be tapped");
        await page.waitForTimeout(50);
        await page.mouse.click(w - 10, h - 10); // on the backdrop, beside the drawer
        await page.waitForTimeout(50);
        if ((await page.evaluate(measure)).sideShown) fail(`${where} drawer`, "stays open on a tap outside");
        if (!(await focusOn(page, ".ws-burger"))) fail(`${where} drawer`, "a tap outside does not return the focus to ☰");
        runs++;
      }

      // the user menu: its own surface around its items, inside the window, Escape and outside click
      if (!(await tap(page, ".ws-me > button"))) fail(`${where} menu`, "its button cannot be clicked");
      await page.waitForTimeout(50);
      const mm = await page.evaluate(measureMenu);
      await shot("menu");
      runs++;
      if (!mm) fail(`${where} menu`, "does not open");
      else {
        if (mm.outside) fail(`${where} menu`, `${mm.outside} item(s) hang outside its surface`);
        if (!mm.hitsMenu) fail(`${where} menu`, "the page shows through the menu");
        if (mm.menu.left < -0.5 || mm.menu.right > mm.vw + 0.5 || mm.menu.bottom > mm.vh + 0.5)
          fail(`${where} menu`, "leaves the window");
      }
      await page.keyboard.press("Escape");
      await page.waitForTimeout(50);
      if (await page.evaluate(measureMenu)) fail(`${where} menu`, "stays open on Escape");
      if (!(await focusOn(page, ".ws-me > button"))) fail(`${where} menu`, "Escape does not return the focus to its button");
      await tap(page, ".ws-me > button");
      await page.waitForTimeout(50);
      await page.mouse.click(Math.round(w / 2), h - 10); // the page below
      await page.waitForTimeout(50);
      if (await page.evaluate(measureMenu)) fail(`${where} menu`, "stays open on a click outside");
      runs++;

      // touch targets of the pages that had their own check before (#601), in the narrow layout
      if (narrow)
        for (const p of TARGET_PAGES) {
          await page.goto(`${base}#/w/${p.key}`);
          if (p.open) {
            const label = p.open[lang] ?? p.open.en;
            const button = page.locator(".ws-main button", { hasText: label }).first();
            const opened = await button.waitFor({ timeout: 10000 }).then(() => button.click({ timeout: 2000 })).then(() => true, () => false);
            if (!opened) fail(`${where} ${p.key}`, `"${label}" cannot be clicked`);
          }
          const ready = await page.waitForSelector(`.ws-main ${p.ready}, [role='dialog'] ${p.ready}`, { timeout: 10000 }).then(() => true, () => false);
          // let the page's late requests (metrics, activity) settle before measuring
          await page.waitForTimeout(200);
          await shot(`targets-${p.key}`);
          runs++;
          if (!ready) {
            fail(`${where} ${p.key}`, `the page never shows ${p.ready}, so its controls cannot be measured`);
            continue;
          }
          for (const t of await page.evaluate(smallTargets, 40)) fail(`${where} ${p.key}`, t);
        }

      // a new person's first page: the questionnaire opens by itself. It stands before the page (nav
      // shell), the programs (desktop) and the taskbar (overlay) in the document, so its z-index alone
      // keeps it on top. The desktop is looked at from 760 px up, with the memory page as its saved
      // open program.
      firstRun = true;
      const FIRST_RUN = [
        { shell: "nav", query: "", hash: "#/w/chat", ready: ".talk-composer" },
        { shell: "nav", query: "", hash: "#/w/memory", ready: ".memory-item" },
        ...(narrow
          ? []
          : [
              { shell: "windows", query: "", hash: "", ready: ".dt-program .memory-item" },
              { shell: "windows", query: "?overlay=1&screen=s1", hash: "", ready: ".dt-program .memory-item" },
            ]),
      ];
      for (const f of FIRST_RUN) {
        const name = f.shell === "nav" ? `nav ${f.hash}` : f.query ? "overlay" : "desktop";
        // init scripts run in the order they were added: this one wins over the shell set above
        await ctx.addInitScript((shell) => localStorage.setItem("topcoat.shell", shell), f.shell);
        await page.goto("about:blank"); // a changed hash alone does not start the app again
        await page.goto(`${base}${f.query}${f.hash}`);
        const shown = (sel) => page.waitForSelector(sel, { timeout: 10000 }).then(() => true, () => false);
        const opened = await shown("[role='dialog'] input[type='radio']");
        // the page's own chunk and data: what it positions must be there before looking
        const ready = await shown(f.ready);
        await page.waitForTimeout(100);
        await shot(`first-run-${name.replace(/\W+/g, "-")}`);
        runs++;
        if (!opened) fail(`${where} first run ${name}`, "the questionnaire does not open");
        else if (!ready) fail(`${where} first run ${name}`, `the page behind it never shows ${f.ready}`);
        else for (const el of await page.evaluate(overDialog)) fail(`${where} first run ${name}`, `${el} lies over the dialog`);
      }
      await ctx.close();
    }
  }
} finally {
  await browser.close();
  server.close();
}

if (problems.length) {
  console.error(`${problems.length} problem(s) in ${runs} checks:`);
  for (const p of problems) console.error(" - " + p);
  process.exit(1);
}
console.log(`shell layout ok: ${runs} checks, ${SIZES.map((s) => s.join("x")).join(" ")}, ${LANGS.join("/")}, ${LOOKS.join("/")}`);
