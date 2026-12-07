#!/usr/bin/env node
// The preview pictures of themes for the gallery (#42, D114): each theme drawn with fake data in
// a browser, as a wide screen, a narrow one and the overlay of the desktop client, and stored on the
// hub as the theme's images `preview:wide`, `preview:narrow`, `preview:overlay` (a new picture of a
// kind replaces the old one). Nothing of the hub's data is drawn: the page runs against the faked
// hub (lib/fake-hub.mjs); only the theme and its own images come from the real one.
//
//   npm run build && HUB=https://hub.example.lan TOPCOAT_TOKEN=… npm run theme-previews
//
// HUB and TOPCOAT_TOKEN (an admin's token; not an API key, which never has admin rights): the hub
// to read the themes from and to store the pictures on. THEMES=wall,dusk limits the run to these
// keys, LANGS=de draws the fake data in German. OUT=<dir> also keeps the pictures as files; DRY=1 stores nothing on the hub.
// THEME_FILE=<theme.json> draws one theme document without a hub (with OUT, for a look at a draft).
// HUB is https://, or plain http:// on 127.0.0.1/localhost; ALLOW_HTTP=1 lets the token go to
// another plain-http hub. A hub with its own certificate authority: NODE_EXTRA_CA_CERTS=<ca.pem>. CHANNEL / CHROMIUM / DIST
// as in overlay-check.mjs. Not part of CI (no browsers).
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { JSON_ROUTES, serve } from "./lib/fake-hub.mjs";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  const paths = [process.cwd(), "/opt/node22/lib/node_modules", ...(process.env.NODE_PATH ?? "").split(/[:;]/)];
  for (const name of ["playwright", "playwright-core"])
    for (const p of paths.filter(Boolean)) {
      try {
        return require(require.resolve(name, { paths: [p] }));
      } catch {
        /* try the next place */
      }
    }
  console.error("theme-previews needs `playwright` or `playwright-core` (npm i -g playwright-core) and a Chromium.");
  process.exit(2);
}

const HUB = (process.env.HUB ?? "").replace(/\/+$/, "");
// an admin's token goes only over TLS (CLAUDE.md: plain HTTP is for local development, opted into)
if (
  HUB &&
  !HUB.startsWith("https://") &&
  !/^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(HUB) &&
  process.env.ALLOW_HTTP !== "1"
) {
  console.error("HUB must be https:// (plain http only for 127.0.0.1/localhost, or with ALLOW_HTTP=1)");
  process.exit(2);
}
const TOKEN = process.env.TOPCOAT_TOKEN ?? "";
const OUT = process.env.OUT;
const DRY = process.env.DRY === "1" || !HUB;
const ONLY = (process.env.THEMES ?? "").split(",").filter(Boolean);
const LANG = process.env.LANGS ?? "en"; // the language of the fake data
const dist = process.env.DIST ?? join(fileURLToPath(new URL("..", import.meta.url)), "dist");

// the three pictures: what the gallery shows big (wide), a tablet (phones are no target for now)
// and the overlay over a busy desktop with the client's dark tint (as overlay-check.mjs draws it)
const KINDS = [
  { kind: "wide", w: 1280, h: 800, overlay: false },
  { kind: "narrow", w: 768, h: 1024, overlay: false },
  { kind: "overlay", w: 1280, h: 800, overlay: true },
];
const SCALE = 0.5; // the pictures are small in the gallery; half size keeps them light
const DESK = { open: ["chat", "memory"], minimised: [], focus: "memory", maximised: null, views: {} };
const DESK_CSS = `html.tc-overlay{background:linear-gradient(rgba(8,10,14,.59),rgba(8,10,14,.59)),
  repeating-linear-gradient(35deg,#3a6ea5 0 80px,#d98c3f 80px 160px,#6aa84f 160px 240px,#ece9e2 240px 320px) !important}`;
// the hub's address of a theme image (nothing else of the hub is fetched with the token):
// matches "/api/ui/assets/0123456789abcdef0123456789abcdef", rejects "/api/ui/assets/x/../../me"
const ASSET_PATH = /^\/api\/ui\/assets\/[0-9a-f]{32}$/;
const CLIENT = {
  version: "0.2.0",
  key: "ctrl+alt+Space",
  allKey: "AltGr+F",
  clipperKey: "ctrl+alt+C",
  effect: "blur",
  screens: 1,
};

async function hub(method, path, body) {
  const res = await fetch(`${HUB}${path}`, {
    method,
    headers: { Authorization: `Bearer ${TOKEN}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`${method} ${path}: ${res.status} ${await res.text()}`);
  return res;
}

async function themes() {
  if (process.env.THEME_FILE) return [JSON.parse(readFileSync(process.env.THEME_FILE, "utf8"))];
  if (!HUB || !TOKEN) {
    console.error("set HUB and TOPCOAT_TOKEN, or THEME_FILE");
    process.exit(2);
  }
  const all = await (await hub("GET", "/api/ui/themes")).json();
  return all.filter((t) => ONLY.length === 0 || ONLY.includes(t.key));
}

async function shoot(browser, base, theme, { kind, w, h, overlay }) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: SCALE, locale: LANG });
  await ctx.addInitScript(
    ({ client, overlay }) => {
      localStorage.setItem("topcoat.devToken", "t");
      localStorage.setItem("topcoat.shell", "windows");
      if (overlay) window.topcoatClient = Object.assign(window.topcoatClient || {}, { config: client });
    },
    { client: CLIENT, overlay },
  );
  const page = await ctx.newPage();
  const { previews: _drop, ...doc } = theme;
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/stream") return undefined; // stays open, as with a live hub
    if (ASSET_PATH.test(path) && HUB && TOKEN) {
      // the theme's own images come from the hub it lives on
      const res = await fetch(`${HUB}${path}`, { headers: { Authorization: `Bearer ${TOKEN}` } });
      return route.fulfill({
        status: res.status,
        contentType: res.headers.get("content-type") ?? "",
        body: Buffer.from(await res.arrayBuffer()),
      });
    }
    let body = JSON_ROUTES[path];
    if (path === "/api/me") body = { ...body, language: LANG };
    if (path === "/api/ui/bootstrap")
      body = { ...body, themes: [doc], prefs: { ...body.prefs, look: doc.key, desktop: DESK } };
    if (path === "/api/ui/themes") body = [doc];
    return route.fulfill({
      status: body === undefined ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? {}),
    });
  });
  await page.goto(overlay ? `${base}?overlay=1&screen=s1` : base);
  await page.waitForSelector(".dt-taskbar, .dt-stage", { timeout: 10000 }).catch(() => undefined);
  await page.waitForTimeout(600); // the theme's arrival and its opening motion
  if (overlay) await page.addStyleTag({ content: DESK_CSS });
  const png = await page.screenshot({ type: "png" });
  await ctx.close();
  return png;
}

const list = await themes();
if (list.length === 0) {
  console.error("no theme to draw");
  process.exit(1);
}
const { chromium } = loadPlaywright();
const launch = { args: ["--no-sandbox"] };
if (process.env.CHROMIUM) launch.executablePath = process.env.CHROMIUM;
else if (process.env.CHANNEL) launch.channel = process.env.CHANNEL;
const browser = await chromium.launch(launch);
const server = await serve(dist);
const base = `http://127.0.0.1:${server.address().port}/`;
if (OUT) mkdirSync(OUT, { recursive: true });
let failed = 0;
try {
  for (const theme of list)
    for (const spec of KINDS) {
      const png = await shoot(browser, base, theme, spec);
      if (OUT) writeFileSync(join(OUT, `${theme.key}-${spec.kind}.png`), png);
      if (DRY) {
        console.log(`${theme.key} ${spec.kind}: drawn (${png.length} bytes)`);
        continue;
      }
      try {
        const res = await hub("POST", "/api/ui/assets", {
          owner: { theme: theme.key },
          name: `preview:${spec.kind}`,
          data: png.toString("base64"),
        });
        console.log(`${theme.key} ${spec.kind}: stored as ${(await res.json()).ref}`);
      } catch (err) {
        failed++;
        console.error(`${theme.key} ${spec.kind}: ${err.message}`);
      }
    }
} finally {
  await browser.close();
  server.close();
}
process.exit(failed ? 1 : 0);
