// The pictures of the handbook pages (D107), taken inside the workshop browser. The hub opens the
// browser on "/?handbook=<view>&language=<en|de>" and gets them through the actions it has anyway:
//
//   console  says what is there: kind "handbook" with "started", one line per picture as JSON (view,
//            name, language, fingerprint, and where it lies on one large sheet: x, y, w, h) and "done";
//            "handbook-problem" says what went wrong
//   shot     a region of that sheet as a PNG of the exact pixels, or `fits: false` when that is too much
//            for one answer: the hub then asks for smaller regions (no error: each would be in its audit)
//
// The GUI is built from the checkout, with the packages of the image (the container has no network),
// and photographed by the checkout's own web/scripts/handbook-pictures.mjs, so the pictures show the
// GUI of the commit in the workshop, over its invented data.
//
// UNVERIFIED on real hardware: deploy/workshop/browser/selftest-handbook.mjs passed inside the built
// image under the limits the node sets, on a cloud machine, not on a dev node.
import { spawn } from "node:child_process";
import { cp, mkdtemp, readdir, readFile, stat, symlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, delimiter, join } from "node:path";
import { pathToFileURL } from "node:url";

// a region of browser.shot starts at 8000 at most: pictures of up to 1680 x 1050 in 4 columns, 7 rows
const COLUMNS = 4;
const CELL = { w: 1700, h: 1060 };
export const MAX_PICTURES = 28;
const VIEW = /^[a-z][a-z-]*(\.[a-z][a-z-]*)+$/;

/** What the hub wants pictures of, or null when the page is an ordinary one. */
export function wanted(path) {
  const query = new URL(path, "http://x").searchParams;
  const views = query.getAll("handbook");
  if (!views.length) return null;
  const language = query.get("language");
  if (!views.every((v) => VIEW.test(v)) || !["en", "de"].includes(language)) throw new Error("handbook needs the ids of windows and a language");
  return { views, language };
}

/** Where picture number `i` lies on the sheet. */
export const cell = (i) => ({ x: (i % COLUMNS) * CELL.w, y: Math.floor(i / COLUMNS) * CELL.h });

function run(args, { env, seconds }) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, args, { env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
    let said = "";
    const keep = (d) => (said = (said + d).slice(-4000));
    child.stdout.on("data", keep);
    child.stderr.on("data", keep);
    const late = setTimeout(() => child.kill("SIGKILL"), seconds * 1000);
    child.once("error", (e) => resolve({ code: -1, said: e.message }));
    child.once("exit", (code) => {
      clearTimeout(late);
      resolve({ code, said });
    });
  });
}
const lines = (text) => text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);

/** The GUI of the checkout, built in a copy: the checkout is mounted read-only. */
export async function build(work, modules, dir) {
  const web = join(dir, "gui", "web");
  await cp(join(work, "web"), web, { recursive: true, filter: (from) => !["node_modules", "dist"].includes(basename(from)) });
  await cp(join(work, "proto"), join(dir, "gui", "proto"), { recursive: true });
  await symlink(modules, join(web, "node_modules"), "dir");
  // the packages are read-only too: vite may not write its bundled config beside them
  const args = [join(modules, "vite", "bin", "vite.js"), "build", web, "--configLoader", "runner", "--outDir", join(dir, "dist"), "--logLevel", "error"];
  const { code, said } = await run(args, { seconds: 300 });
  if (code !== 0) throw new Error(`the GUI of the checkout was not built: ${lines(said).at(0) ?? code}`);
  await stat(join(dir, "dist", "index.html"));
}

const json = async (file) => JSON.parse(await readFile(file, "utf8"));

/** Takes the pictures in the background and answers the two operations meanwhile. */
export function handbook({ work, modules, playwright, page, note, logs, limit }, { views, language }) {
  const pictures = []; // { x, y, w, h, png }

  async function take() {
    const dir = await mkdtemp(join(tmpdir(), "topcoat-handbook-"));
    await build(work, modules, dir);
    const web = join(work, "web");
    const out = join(dir, "pictures");
    const { said } = await run([join(web, "scripts", "handbook-pictures.mjs")], {
      seconds: 900,
      // no BASE and no token: it only writes files. The browser is the image's, not the checkout's.
      env: { DIST: join(dir, "dist"), OUT: out, VIEWS: views.join(","), LANGS: language, BASE: "", TC_TOKEN: "", NODE_PATH: [playwright, process.env.NODE_PATH].filter(Boolean).join(delimiter) },
    });
    for (const line of lines(said).filter((l) => l.startsWith("- ")).slice(0, 20)) note("handbook-problem", line.slice(2));
    const { fingerprint } = await import(pathToFileURL(join(web, "scripts", "lib", "handbook-shots.mjs")).href);
    const map = new Map((await json(join(work, "proto", "ui", "gui-map.json"))).views.map((v) => [v.id, v]));
    const files = (await readdir(out).catch(() => [])).filter((f) => f.endsWith(`-${language}.png`)).sort();
    if (!files.length) throw new Error(`no picture was taken: ${lines(said).at(-1) ?? ""}`);
    for (const file of files.slice(0, MAX_PICTURES)) {
      const [view, rest] = file.split("--");
      const png = await readFile(join(out, file));
      const at = { ...cell(pictures.length), w: png.readUInt32BE(16), h: png.readUInt32BE(20) };
      if (!map.has(view) || at.w > CELL.w || at.h > CELL.h) {
        note("handbook-problem", `${file}: ${at.w} x ${at.h} does not fit`);
        continue;
      }
      pictures.push({ ...at, png });
      note("handbook", JSON.stringify({ view, name: rest.slice(0, -`-${language}.png`.length), language, fingerprint: fingerprint(map.get(view), language), ...at }));
    }
    if (files.length > MAX_PICTURES) note("handbook-problem", `${files.length - MAX_PICTURES} pictures too many for one sheet`);
  }

  note("handbook", "started");
  take()
    .catch((e) => note("handbook-problem", String(e?.message ?? e).split("\n")[0]))
    .finally(() => note("handbook", "done"));

  async function shot({ region }) {
    if (!region) throw new Error("ask for a region of the sheet");
    const inside = (p) => region.x >= p.x && region.y >= p.y && region.x + region.w <= p.x + p.w && region.y + region.h <= p.y + p.h;
    const picture = pictures.find(inside);
    if (!picture) throw new Error("no picture lies there");
    const base64 = await page.evaluate(
      async ({ png, x, y, w, h }) => {
        if (window.__png !== png) {
          window.__img = new Image();
          window.__img.src = `data:image/png;base64,${png}`;
          await window.__img.decode();
          window.__png = png;
        }
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        canvas.getContext("2d").drawImage(window.__img, x, y, w, h, 0, 0, w, h);
        return canvas.toDataURL("image/png").split(",")[1];
      },
      { png: picture.png.toString("base64"), x: region.x - picture.x, y: region.y - picture.y, w: region.w, h: region.h },
    );
    return base64.length > limit ? { fits: false } : { format: "png", base64 };
  }

  return { console: logs, shot };
}
