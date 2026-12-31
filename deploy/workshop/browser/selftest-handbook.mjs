#!/usr/bin/env node
// Self-test of the handbook pictures (handbook.mjs) against a real Chromium: it starts helper.mjs as
// the node does, on this checkout, asks for the pictures of one window and joins one from its regions.
//
//   (cd web && npm ci) && node deploy/workshop/browser/selftest-handbook.mjs [view] [language]
//
// Inside the image, with the checkout mounted read-only at /work:
//   docker run --rm --network none --read-only --tmpfs /tmp:exec,size=1g -v "$PWD":/work:ro \
//     topcoat-workshop-browser:1 node /work/deploy/workshop/browser/selftest-handbook.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { cp, mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const work = join(here, "..", "..", "..");
const [view = "page.wiki", language = "en"] = process.argv.slice(2);
const root = await mkdtemp(join(tmpdir(), "topcoat-handbook-selftest-"));
const box = join(root, "box");
await mkdir(join(box, "in"), { recursive: true });
await mkdir(join(box, "out"), { recursive: true });

// the image has the helper in /opt/helper; from a checkout it needs lib/ beside it
let helper = "/opt/helper/helper.mjs";
const own = !existsSync(helper);
if (own) {
  helper = join(root, "opt", "helper", "helper.mjs");
  await mkdir(dirname(helper), { recursive: true });
  for (const f of ["helper.mjs", "handbook.mjs", "film.mjs"]) await cp(join(here, f), join(dirname(helper), f));
  await cp(join(work, "web", "scripts", "lib"), join(dirname(helper), "lib"), { recursive: true });
  const clipper = join("hub", "src", "topcoat_hub", "plugin_data", "clipper.json");
  await mkdir(dirname(join(root, clipper)), { recursive: true });
  await cp(join(work, clipper), join(root, clipper));
}
const modules = own ? ["--modules", join(work, "web", "node_modules")] : [];
const page = `/?handbook=${view}&language=${language}`;
const child = spawn("node", [helper, "--box", box, "--work", work, "--path", page, ...modules], { stdio: ["ignore", "inherit", "inherit"] });

const answer = async (id) => {
  for (let t = 0; t < 1200; t++) {
    const file = join(box, "out", `${id}.json`);
    if (existsSync(file)) return JSON.parse(await readFile(file, "utf8"));
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error(`no answer for ${id}`);
};
let n = 0;
const call = async (op, args = {}) => {
  const id = String(++n).padStart(6, "0");
  await writeFile(join(box, "in", `${id}.tmp`), JSON.stringify({ id, op, args }));
  await rename(join(box, "in", `${id}.tmp`), join(box, "in", `${id}.json`));
  return answer(id);
};

let failed = 0;
const check = (name, ok, detail = "") => {
  if (!ok) failed++;
  console.log(`${ok ? "ok  " : "FAIL"} ${name}${ok ? "" : `  ${detail}`}`);
};
try {
  const ready = await answer("ready");
  check("is ready before the GUI is built", ready.ready === true, JSON.stringify(ready));
  const said = [];
  for (let t = 0; t < 600 && !said.some((m) => m.kind === "handbook" && m.text === "done"); t++) {
    said.push(...((await call("console", { since: said.length })).result?.messages ?? []));
    await new Promise((r) => setTimeout(r, 1000));
  }
  check("says at once that it knows the handbook", said[0]?.text === "started", JSON.stringify(said[0]));
  const problems = said.filter((m) => m.kind === "handbook-problem");
  check("has no problem", problems.length === 0, JSON.stringify(problems));
  const pictures = said.filter((m) => m.kind === "handbook" && m.text.startsWith("{")).map((m) => JSON.parse(m.text));
  console.log(`     ${pictures.map((p) => `${p.name} ${p.w}x${p.h}`).join(", ")}`);
  check("took the pictures of the window", pictures.length > 0 && pictures.every((p) => p.view === view && p.fingerprint.length === 64));
  // region by region, a region that does not fit in four parts: what the hub does
  let calls = 0;
  let area = 0;
  const fetch = async (x, y, w, h) => {
    calls++;
    const { ok, result, error } = await call("shot", { region: { x, y, w, h }, scale: 1 });
    if (!ok) throw new Error(error);
    if (result.fits !== false) {
      const png = Buffer.from(result.base64, "base64");
      if (png.readUInt32BE(16) !== w || png.readUInt32BE(20) !== h) throw new Error("a region has another size");
      area += w * h;
      return;
    }
    if (Math.min(w, h) < 40) throw new Error("a small region does not fit");
    const [a, b] = [w >> 1, h >> 1];
    for (const part of [[x, y, a, b], [x + a, y, w - a, b], [x, y + b, a, h - b], [x + a, y + b, w - a, h - b]]) await fetch(...part);
  };
  for (const p of pictures) {
    [calls, area] = [0, 0];
    await fetch(p.x, p.y, p.w, p.h);
    check(`${p.name} comes whole in ${calls} calls`, area === p.w * p.h);
  }
  const beside = await call("shot", { region: { x: 7000, y: 7000, w: 10, h: 10 }, scale: 1 });
  check("refuses a region without a picture", beside.ok === false, JSON.stringify(beside));
  const other = await call("snapshot");
  check("has no other operation then", other.ok === false, JSON.stringify(other));
} catch (e) {
  failed++;
  console.log(`FAIL ${e?.message ?? e}`);
} finally {
  child.kill();
  await rm(root, { recursive: true, force: true });
}
console.log(failed === 0 ? "all checks passed" : `${failed} check(s) failed`);
process.exit(failed === 0 ? 0 : 1);
