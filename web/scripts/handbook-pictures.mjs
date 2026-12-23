#!/usr/bin/env node
// The pictures on the handbook pages of the GUI (D107): the windows that proto/ui/handbook names, in
// both languages, built from this checkout over an invented person's data (lib/handbook-data.mjs).
//
//   npm run build && npm run handbook-pictures                  writes them to OUT (handbook-pictures/)
//   BASE=https://hub.example.lan TC_TOKEN=<token> npm run handbook-pictures      and sends them to a hub
//
// scripts/dev/gui-census.sh pictures does the second over ssh with the token read there. No hub is
// ever asked for data, so no picture can hold a real name. The clock stands still, so a picture only
// changes when the window does. VIEWS=page.sheets, LANGS=de,en and LOOK=terminal limit or change them;
// CHANNEL=msedge uses an installed browser, CHROMIUM=<path> a browser binary. Not part of CI.
import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const env = process.env;
const list = (v) => (v ?? "").split(",").filter(Boolean);
const web = fileURLToPath(new URL("..", import.meta.url));
const read = (p) => JSON.parse(fs.readFileSync(path.join(web, p), "utf8"));

// the data says "three hours ago" when it is loaded
const NOW = Date.parse("2026-03-14T18:30:00Z");
const realNow = Date.now;
Date.now = () => NOW;
const { handbookAnswer } = await import("./lib/handbook-data.mjs");
Date.now = realNow;
const { serve } = await import("./lib/fake-hub.mjs");
const { fingerprint, labelled, SHOTS } = await import("./lib/handbook-shots.mjs");

const hub = env.BASE ? new URL(env.BASE) : null;
const loopback = hub && ["127.0.0.1", "localhost", "[::1]"].includes(hub.hostname);
if (hub && !env.TC_TOKEN) {
  console.error("BASE needs TC_TOKEN, the token of an admin");
  process.exit(2);
}
if (hub && hub.protocol !== "https:" && !loopback) {
  console.error("the token goes only over https, or to this machine");
  process.exit(2);
}
const out = env.OUT ?? path.join(web, "handbook-pictures");
const look = env.LOOK ?? "terminal";
const LANGS = list(env.LANGS ?? "en,de");
const views = new Map(read("../proto/ui/gui-map.json").views.map((v) => [v.id, v]));
const catalogues = Object.fromEntries(LANGS.map((l) => [l, read(`src/i18n/${l}.json`)]));

const jobs = [];
for (const [view, shots] of Object.entries(SHOTS))
  if (!env.VIEWS || list(env.VIEWS).includes(view))
    for (const [name, shot] of Object.entries(shots)) for (const lang of LANGS) jobs.push({ view, name, lang, ...shot });

const require = createRequire(import.meta.url);
function loadPlaywright() {
  for (const name of ["playwright", "playwright-core"])
    try {
      return require(require.resolve(name, { paths: [web, "/opt/node22/lib/node_modules", ...(env.NODE_PATH ?? "").split(path.delimiter).filter(Boolean)] }));
    } catch {
      /* try the next one */
    }
  console.error("handbook-pictures needs `playwright` or `playwright-core` (`npm ci` installs it) and a Chromium");
  process.exit(2);
}

/** Runs in the page before it starts: the sign-in, the desktop client, a live stream that stays open. */
function prepare([lang]) {
  localStorage.setItem("topcoat.devToken", "t");
  localStorage.setItem("topcoat.language", lang);
  localStorage.setItem("topcoat.shell", "windows");
  window.topcoatClient = { config: { version: "0.2.0", key: "ctrl+alt+Space", allKey: "AltGr+F", clipperKey: "ctrl+alt+C", effect: "blur", screens: 1 } };
  const real = window.fetch.bind(window);
  window.fetch = (input, init) =>
    String(input?.url ?? input).includes("/api/stream")
      ? Promise.resolve(new Response(new ReadableStream({}), { headers: { "content-type": "text/event-stream" } }))
      : real(input, init);
}

async function take(browser, base, { lang, href, press = [], click = [], choose, ready }) {
  const ctx = await browser.newContext({
    viewport: { width: 1120, height: 700 }, deviceScaleFactor: 1.5, locale: lang, timezoneId: "Europe/Berlin", reducedMotion: "reduce",
  });
  try {
    await ctx.addInitScript(prepare, [lang]);
    const page = await ctx.newPage();
    await page.clock.setFixedTime(NOW);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const desktop = { open: [], minimised: [], focus: null, maximised: null, views: {} };
    let prefs = handbookAnswer("/api/ui/bootstrap", { lang, look, desktop }).prefs;
    await page.route("**/api/**", (route) => {
      const { pathname: at, search } = new URL(route.request().url());
      if (at === "/api/ui/prefs" && route.request().method() !== "GET") prefs = { ...prefs, ...route.request().postDataJSON() };
      const body = at === "/api/ui/prefs" ? prefs : handbookAnswer(at, { lang, look, desktop, search });
      return route.fulfill({ status: body === undefined ? 404 : 200, contentType: "application/json", body: JSON.stringify(body ?? {}) });
    });
    await page.goto(`${base}/${href}`);
    const shown = page.locator(".dt-focused");
    await shown.waitFor();
    for (const [role, key] of press) await page.getByRole(role, { name: labelled(catalogues[lang], key) }).first().click();
    for (const selector of click) await shown.locator(selector).first().click();
    await page.locator(ready).first().waitFor();
    if (choose) await page.getByRole("combobox", { name: labelled(catalogues[lang], choose) }).selectOption({ index: 1 });
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(500); // the theme's arrival and the late answers
    if (errors.length) throw new Error(`page error: ${errors[0]}`);
    return await shown.screenshot({ animations: "disabled", caret: "hide" });
  } finally {
    await ctx.close();
  }
}

/** One picture to the hub. A hub on this machine is a forwarded port with the hub's own certificate. */
function send({ view, name, lang }, png) {
  const body = JSON.stringify({ fingerprint: fingerprint(views.get(view), lang), data: png.toString("base64") });
  const url = new URL(`/api/handbook/${view}/pictures/${name}?language=${lang}`, hub);
  const lib = url.protocol === "https:" ? https : http;
  return new Promise((resolve, reject) => {
    const req = lib.request(
      url,
      {
        method: "PUT",
        headers: { authorization: `Bearer ${env.TC_TOKEN}`, "content-type": "application/json", "content-length": Buffer.byteLength(body) },
        ...(lib === https && loopback ? { rejectUnauthorized: false } : {}),
      },
      (res) => {
        let text = "";
        res.on("data", (d) => (text += d));
        res.on("end", () => (res.statusCode === 204 ? resolve() : reject(new Error(`the hub answered ${res.statusCode}: ${text.slice(0, 200)}`))));
      },
    );
    req.on("error", reject);
    req.end(body);
  });
}

fs.mkdirSync(out, { recursive: true });
const problems = [];
let done = 0;
const browser = await loadPlaywright().chromium.launch({
  args: ["--no-sandbox"],
  ...(env.CHROMIUM ? { executablePath: env.CHROMIUM } : env.CHANNEL ? { channel: env.CHANNEL } : {}),
});
const server = await serve(env.DIST ?? path.join(web, "dist"));
try {
  const worker = async () => {
    for (let job = jobs.shift(); job; job = jobs.shift())
      try {
        const png = await take(browser, `http://127.0.0.1:${server.address().port}`, job);
        fs.writeFileSync(path.join(out, `${job.view}--${job.name}-${job.lang}.png`), png);
        if (hub) await send(job, png);
        done++;
      } catch (e) {
        problems.push(`${job.view} ${job.name} ${job.lang}: ${e.message.split("\n")[0]}`);
      }
  };
  await Promise.all([1, 2, 3, 4].map(worker));
} finally {
  await browser.close();
  server.close();
}
console.log(`${done} pictures in ${out}${hub ? ` and on ${hub.host}` : ""}`);
for (const p of problems) console.error(` - ${p}`);
process.exitCode = problems.length ? 1 : 0;
