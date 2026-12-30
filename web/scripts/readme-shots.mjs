#!/usr/bin/env node
// The pictures of README.md (docs/images/): the real GUI, built from this checkout, over an invented
// home lab (lib/readme-data.mjs). No hub is asked, so no picture can hold a real name or address.
//
//   npm run build && npm run readme-shots      (needs `playwright` or `playwright-core` and a Chromium)
//
// ONLY=chat,cases draws only these, OUT=<dir> writes elsewhere, LOOK=leitstand another theme (default: ascii).
// CHANNEL=msedge uses the installed Edge (Windows), CHROMIUM=<path> a browser binary. Not part of CI.
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { serve } from "./lib/fake-hub.mjs";
import { CASE_ID, readmeAnswer, SHEET_ID } from "./lib/readme-data.mjs";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  const paths = [process.cwd(), "/opt/node22/lib/node_modules", ...(process.env.NODE_PATH ?? "").split(process.platform === "win32" ? ";" : ":")];
  for (const name of ["playwright", "playwright-core"])
    for (const p of paths.filter(Boolean)) {
      try {
        return require(require.resolve(name, { paths: [p] }));
      } catch {
        /* try the next place */
      }
    }
  console.error("readme-shots needs `playwright` or `playwright-core` (npm i -g playwright-core) and a Chromium.");
  process.exit(2);
}
const { chromium } = loadPlaywright();

const at = (path) => fileURLToPath(new URL(path, import.meta.url));
const OUT = process.env.OUT ?? at("../../docs/images");
const LOOK = process.env.LOOK ?? "ascii";
const ONLY = (process.env.ONLY ?? "").split(",").filter(Boolean);
mkdirSync(OUT, { recursive: true });

const view = (module, props = {}) => ({ module, props });
const alone = (key, v) => ({ open: [key], minimised: [], focus: key, maximised: key, views: v ? { [key]: v } : {} });
const CHECK = "summary:has-text('Result of the check')";
const CHAT = view("page.chat", { id: "photos" });
// each picture: its size, what stands on the desktop, and how to get from there to what it shows
const SHOTS = [
  {
    name: "desktop", size: [1840, 1035], ready: ".project-tree", board: true, click: CHECK,
    desktop: { open: ["admin", "project", "chat"], minimised: [], focus: "chat", maximised: null, views: { chat: CHAT, admin: view("page.overview"), project: view("page.project", { project: CASE_ID }) } },
    boxes: { chat: { x: 0.012, y: 0.02, w: 0.4, h: 0.91 }, admin: { x: 0.424, y: 0.02, w: 0.564, h: 0.43 }, project: { x: 0.424, y: 0.47, w: 0.564, h: 0.46 } },
  },
  { name: "overview", size: [1280, 760], desktop: alone("chat", view("page.home")), ready: ".home-line", click: ".home-line" },
  { name: "chat", size: [1280, 800], desktop: alone("chat", CHAT), ready: ".talk-row", click: CHECK },
  { name: "machines", size: [1280, 760], desktop: alone("admin", view("page.overview")), ready: "text=node-nvidia" },
  { name: "cases", size: [1640, 820], desktop: alone("project"), ready: ".project-projects", row: "Backups that restore", board: true },
  { name: "sheets", size: [1280, 760], desktop: alone("sheets"), ready: "[data-testid=sheets-list]", hash: `#/sheets/${SHEET_ID}` },
].filter((s) => !ONLY.length || ONLY.includes(s.name));

const CLIENT = { version: "0.2.0", key: "ctrl+alt+Space", allKey: "AltGr+F", clipperKey: "ctrl+alt+C", effect: "blur", screens: 1 };
// the person's own screen behind the see-through overlay
const BEHIND = `html.tc-overlay{background:radial-gradient(circle at 20% 15%,#1d4a45 0,transparent 55%),
  radial-gradient(circle at 85% 80%,#3b2a55 0,transparent 55%),#0b1216 !important}`;

/** Runs in the page before it starts: the sign-in, the client, and a live stream that stays open. */
function prepare([client, boxes]) {
  localStorage.setItem("topcoat.devToken", "t");
  localStorage.setItem("topcoat.shell", "windows");
  if (boxes) localStorage.setItem("topcoat.overlay.boxes", JSON.stringify(boxes));
  window.topcoatClient = { config: client };
  const real = window.fetch.bind(window);
  window.fetch = (input, init) =>
    String(input?.url ?? input).includes("/api/stream")
      ? Promise.resolve(new Response(new ReadableStream({ start: (c) => c.enqueue(new TextEncoder().encode(": open\n\n")) }), { headers: { "content-type": "text/event-stream" } }))
      : real(input, init);
}

const problems = [];
const browser = await chromium.launch({
  args: ["--no-sandbox"],
  ...(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : process.env.CHANNEL ? { channel: process.env.CHANNEL } : {}),
});
const server = await serve(process.env.DIST ?? at("../dist"));
const base = `http://127.0.0.1:${server.address().port}/`;

async function draw(shot) {
  const [width, height] = shot.size;
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1.5, locale: "en", timezoneId: "UTC", reducedMotion: "reduce" });
  await ctx.addInitScript(prepare, [CLIENT, shot.boxes ?? null]);
  const page = await ctx.newPage();
  page.on("pageerror", (e) => problems.push(`${shot.name}: page error: ${e.message}`));
  let prefs = readmeAnswer("/api/ui/bootstrap", { look: LOOK, desktop: shot.desktop }).prefs;
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/ui/prefs" && route.request().method() !== "GET") prefs = { ...prefs, ...route.request().postDataJSON() };
    const body = path === "/api/ui/prefs" ? prefs : readmeAnswer(path, { look: LOOK, desktop: shot.desktop });
    return route.fulfill({ status: body === undefined ? 404 : 200, contentType: "application/json", body: JSON.stringify(body ?? {}) });
  });
  await page.goto(`${base}?overlay=1&screen=s1`);
  await page.addStyleTag({ content: BEHIND });
  await page.waitForSelector(shot.ready, { timeout: 10000 });
  if (shot.hash) await page.evaluate((h) => (location.hash = h), shot.hash);
  if (shot.row) await page.locator(".project-projects .project-row", { hasText: shot.row }).click();
  if (shot.board) await page.getByRole("button", { name: "Board", exact: true }).click();
  if (shot.click) await page.locator(shot.click).first().click();
  await page.waitForTimeout(700); // the late answers and the theme's arrival
  await page.screenshot({ path: join(OUT, `${shot.name}.png`) });
  await ctx.close();
}

try {
  await Promise.all(SHOTS.map((s) => draw(s).catch((e) => problems.push(`${s.name}: ${e.message.split("\n")[0]}`))));
} finally {
  await browser.close();
  server.close();
}
if (problems.length) {
  for (const p of problems) console.error(` - ${p}`);
  process.exit(1);
}
console.log(`${SHOTS.length} pictures in ${OUT}`);
