// Films of the scenes of the empty chat (D158), recorded inside the workshop browser. The hub opens
// the browser on "/?film=<scene>" (up to three) and gets the pictures through the actions it has
// anyway, like the pictures of the handbook (handbook.mjs):
//
//   console  kind "film": "started", one line per scene as JSON (scene, step_ms, first, frames, w, h,
//            measure) and "done"; "film-problem" says what went wrong
//   shot     picture number i lies at cell(i) of a sheet; its region gives the PNG
//
// The GUI is built from the checkout and shows one scene alone (web/src/talk/FilmStage.tsx). The
// clock of the page is ours, so every film has the same pictures however fast the machine is.
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "./handbook.mjs";

const NAME = /^[a-z][a-z0-9_-]{0,30}$/;
export const MAX_SCENES = 3;
const MAX_PICTURES = 80; // what lies on one sheet: a region starts at 8000 at most
const SECONDS = 18; // how much of a film is recorded, a little more than one slow turn
const COLUMNS = 8;
const CELL = { w: 1000, h: 800 };
export const cell = (i) => ({ x: (i % COLUMNS) * CELL.w, y: Math.floor(i / COLUMNS) * CELL.h });

/** The scenes the hub wants filmed, or null when the page is an ordinary one. */
export function wanted(path) {
  const names = new URL(path, "http://x").searchParams.getAll("film");
  if (!names.length) return null;
  if (names.length > MAX_SCENES || !names.every((n) => NAME.test(n))) throw new Error("film needs the names of up to three scenes");
  return names;
}

// the scenes that use chance draw the same film every time
const SEEDED = () => {
  let seed = 1;
  Math.random = () => {
    seed = (seed * 48271) % 2147483647;
    return seed / 2147483647;
  };
};

/** Records in the background and answers the two operations meanwhile. */
export function film({ work, modules, lib, browser, note, logs, limit }, names) {
  const pictures = []; // { x, y, w, h, base64 }

  // a scene too large for a cell or for one answer is drawn in a smaller font: fonts differ
  // between machines, and a later picture may hold a little more than the first
  async function fitted(art) {
    for (let i = 0; i < 6; i++) {
      const box = await art.boundingBox();
      const bytes = (await art.screenshot({ type: "png" })).toString("base64").length;
      if (box.width <= CELL.w && box.height <= CELL.h && bytes <= limit * 0.8) return;
      await art.evaluate((el) => el.style.setProperty("font-size", `${parseFloat(getComputedStyle(el).fontSize) * 0.85}px`, "important"));
    }
  }

  async function record(base, name, room) {
    const { measure } = await import(pathToFileURL(join(lib, "film-measure.mjs")).href);
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, colorScheme: "dark" });
    try {
      await context.route("**/*", (route) => (new URL(route.request().url()).origin === base ? route.continue() : route.abort()));
      await context.addInitScript(SEEDED);
      const page = await context.newPage();
      await page.clock.install({ time: 0 });
      await page.goto(`${base}/?film=${name}`);
      const stage = page.locator(`[data-film="${name}"]`);
      await stage.waitFor({ timeout: 30000 });
      const ms = Number(await stage.getAttribute("data-ms"));
      if (!ms) throw new Error("the checkout has no such scene");
      const art = stage.locator("pre");
      await art.waitFor({ timeout: 5000 });
      await page.clock.pauseAt(60_000);
      await fitted(art);
      // every step is measured; every `each`-th one is also photographed
      const steps = Math.max(2, Math.round((SECONDS * 1000) / ms));
      const each = Math.ceil(steps / room);
      const first = pictures.length;
      const texts = [];
      let size;
      for (let i = 0; i < steps; i++) {
        texts.push((await art.textContent()) ?? "");
        if (i % each === 0) {
          let png = await art.screenshot({ type: "png" });
          const w = png.readUInt32BE(16);
          const h = png.readUInt32BE(20);
          const base64 = png.toString("base64");
          if (w > CELL.w || h > CELL.h || base64.length > limit) throw new Error(`a picture of ${w} x ${h} is too large for one answer`);
          size = { w, h };
          pictures.push({ ...cell(pictures.length), w, h, base64 });
        }
        await page.clock.runFor(ms);
      }
      note("film", JSON.stringify({ scene: name, step_ms: ms * each, first, frames: pictures.length - first, ...size }));
      note("film-measure", JSON.stringify({ scene: name, ...measure(texts, ms) }));
    } finally {
      await context.close();
    }
  }

  async function take() {
    const dir = await mkdtemp(join(tmpdir(), "topcoat-film-"));
    await build(work, modules, dir);
    const { serve } = await import(pathToFileURL(join(lib, "fake-hub.mjs")).href);
    const server = await serve(join(dir, "dist"));
    try {
      const base = `http://127.0.0.1:${server.address().port}`;
      for (const name of names) {
        await record(base, name, Math.floor(MAX_PICTURES / names.length)).catch((e) =>
          note("film-problem", `${name}: ${String(e?.message ?? e).split("\n")[0]}`),
        );
      }
    } finally {
      server.close();
    }
  }

  note("film", "started");
  take()
    .catch((e) => note("film-problem", String(e?.message ?? e).split("\n")[0]))
    .finally(() => note("film", "done"));

  async function shot({ region }) {
    const picture = pictures.find((p) => region && p.x === region.x && p.y === region.y);
    if (!picture) throw new Error("no picture lies there");
    return { format: "png", base64: picture.base64 };
  }

  return { console: logs, shot };
}
