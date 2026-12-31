#!/usr/bin/env node
// Layout check of Sheets (sheets/SheetsPage.tsx) in a real browser, issue #168:
// - the library table: no column title breaks inside a word, the key ("B · Capo 2") stays on one
//   line, a song with two versions is one row without version links (#159), and the table fits its
//   column (no sideways scroll);
// - the Sources tab: the full text of a source and the lyrics it was checked against stay inside;
// - the stage: every tool, "Leave" last, ends inside the window (German "Verlassen" ended at
//   453 px on a 320-430 px phone) and is not covered (the windows shell's taskbar lay over it),
//   and on a touch screen the tools are not dimmed;
// - the stage's transposition (− / + / "Original key"): no tool overlaps another, and − and + are
//   44 px high and wide (a finger between two songs). The song opens moved by +2 (its remembered key).
// Both shells and the desktop client's overlay (SHELLS=overlay: `?overlay=1`, as overlay-check.mjs
// loads it; desktop widths only), English and German, phone widths up to 430 and desktop widths.
//
//   npm run build && npm run sheets-layout      (needs the `playwright` package and a Chromium)
//
// The hub is faked (./lib/fake-hub.mjs). CI runs it in the web job (Chromium installed by the job).
// SIZES=320x640,1280x800, LANGS=en, SHELLS=nav and LOOKS=terminal limit the run; DIST=<dir> checks another
// build; SHOTS=<dir> keeps a screenshot of each step.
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
  console.error("sheets-check needs the `playwright` package (`npm ci` installs it) and a Chromium (`npx playwright install chromium`).");
  process.exit(2);
}
const { chromium } = loadPlaywright();

const dist = process.env.DIST ?? join(fileURLToPath(new URL("..", import.meta.url)), "dist");
const SIZES = (process.env.SIZES ?? "320x640,360x740,390x844,430x932,768x1024,1280x800")
  .split(",")
  .map((s) => s.split("x").map(Number));
const LANGS = (process.env.LANGS ?? "en,de").split(",");
const SHELLS = (process.env.SHELLS ?? "nav,windows").split(",");
const LOOKS = (process.env.LOOKS ?? "terminal").split(",");
const SHOTS = process.env.SHOTS;
const NARROW_PX = 760; // touch.css, layout/useNarrow.ts
// what the desktop client puts into the page before it starts (overlay-check.mjs, overlay.rs)
const CLIENT = { version: "0.2.0", key: "ctrl+alt+Space", allKey: "AltGr+F", clipperKey: "ctrl+alt+C", effect: "blur", screens: 2 };

// synthetic songs: a long title, a long artist, a capo key and a song with two versions
const summary = (id, title, artist, key, capo, created) => ({
  id, title, artist, instrument: "guitar", key, capo, capo_view: true, view_transpose: 0, version_note: "", version: 1, sources: 1,
  report_id: null, updated_at: null, created_at: created,
});
const SHEETS = [
  summary("s1", "A Rather Long Song Title For Measuring Narrow Columns", "Example Band H", "C", 0, "2026-11-20T10:00:00Z"),
  summary("s2", "Copper Lights", "Example Band B", "B", 2, "2026-11-20T10:00:00Z"),
  summary("s3", "Copper Lights", "Example Band B", "E", 0, "2026-11-21T10:00:00Z"),
  summary("s4", "Distant Tide", "Examplebandwithaverylongname", "F#m", 7, "2026-11-20T10:00:00Z"),
  summary("s5", "Grüße über die Brücke", "Example Band C", "Bb", 0, "2026-11-20T10:00:00Z"),
];
const line = (a, b) => ({ segments: [{ chord: a, text: "Walking down the " }, { chord: b, text: "road tonight" }] });
const DETAIL = {
  ...SHEETS[0],
  view_transpose: 2,
  view: {
    title: SHEETS[0].title, artist: SHEETS[0].artist, instrument: "guitar", key: "D", key_estimated: false, shown_key: "D",
    capo: 0, capo_view: true, transpose: 2, original_key: "C",
    flow: [
      { index: 0, kind: "verse", label: "Verse 1", repeat_of: null },
      { index: 1, kind: "chorus", label: "Chorus", repeat_of: null },
      { index: 2, kind: "chorus", label: "Chorus", repeat_of: 1 },
    ],
    sections: [
      { index: 0, kind: "verse", label: "Verse 1", repeat_of: null, lines: [line("C", "G"), line("D", "C")] },
      { index: 1, kind: "chorus", label: "Chorus", repeat_of: null, lines: [line("F", "C"), line("Am", "G")] },
      { index: 2, kind: "chorus", label: "Chorus", repeat_of: 1, lines: [] },
    ],
    chordpro: "{title: x}\n",
  },
  checks: [
    { code: "lyrics_differ", detail: ["tonight → today"] },
    { code: "many_verses", detail: ["6"] },
  ],
  corrections: [
    { kind: "word", old: "him", new: "me", sources: [
      { title: "An Artist With A Long Name - Example Song (lrclib.net)", url: "https://example.org/1" },
      { title: "Another Example Band - Example Song (lrclib.net)", url: "https://example.org/2" },
    ] },
    { kind: "artist", old: "Misc Christmas", new: "Ada Example / Bert Sample", sources: [] },
  ],
  verse_choice: {
    recordings: 2,
    verses: [1, 2, 3, 4, 5, 6].map((n) => ({ index: n - 1, label: `Verse ${n}`, line: "Walking down the road tonight and every night again", sung: n < 4 ? 2 : 0, keep: n < 4 })),
  },
  // the text of a page as it came: a chord line, and a line without a break
  source_list: [
    {
      url: "https://chords.example.org/a-rather-long-address-of-a-page-with-chords-for-one-song", title: "A Rather Long Song Title chords (ver 2)", version: "studio", note: null,
      text: `C                G\nWalking down the road tonight\n${"=".repeat(120)}\nhttps://example.org/${"x".repeat(150)}`, complete: true,
      reference: { title: SHEETS[0].title, artist: "Example Band H", lyrics: "Walking down the road tonight\nCounting all the lamps until the morning comes" },
    },
    { url: "https://tabs.example.org/2", title: "Second page", version: "", note: null, text: "[C]Walking down the [G]road", complete: false, reference: null },
  ],
};
const entry = (number, author, reason, more = {}) => ({
  number, title: SHEETS[0].title, artist: SHEETS[0].artist, key: "C", capo: 0, version_note: "", author, reason, restored_from: null,
  conversation_id: null, message_id: null, proposal_id: null, at: `2026-12-2${number}T19:30:00Z`, ...more,
});
const HISTORY = [
  entry(4, "restore", "", { restored_from: 2 }),
  entry(3, "agent", "The second line of the verse is sung over F, not over D, as the person wrote in the chat", { conversation_id: "c1" }),
  entry(2, "person", "", { capo: 2 }),
  entry(1, "hub", ""),
];
const DIFF = ["@@ -4,5 +4,5 @@", " [C]Walking down the [G]road tonight", "-[D]Walking down the [C]road tonight and on and on until the morning comes", "+[F]Walking down the [C]road tonight and on and on until the morning comes", " {end_of_verse}"];
// a proposed change as the hub words it (sheets/changes.py): one line changed, one part gone, one new
const CHANGE = {"before": {"title": "A Long Song About The Road And The River At Night", "artist": "Example Band A", "key": "C", "capo": 0, "sections": [{"index": 0, "kind": "verse", "label": "Verse 1", "repeat_of": null, "lines": [{"segments": [{"chord": "C", "text": "Walking down the "}, {"chord": "G", "text": "road tonight"}]}, {"segments": [{"chord": "D", "text": "Counting all the "}, {"chord": "C", "text": "lamps until the morning comes"}]}]}, {"index": 1, "kind": "chorus", "label": "Chorus", "repeat_of": null, "lines": [{"segments": [{"chord": "F", "text": "Over the "}, {"chord": "C", "text": "river and home"}]}, {"segments": [{"chord": "Am", "text": "Nobody "}, {"chord": "G", "text": "waits there"}]}]}, {"index": 2, "kind": "other", "label": "Other", "repeat_of": null, "lines": [{"comment": "quiet"}]}]}, "after": {"title": "A Long Song About The Road And The River At Night", "artist": "Example Band A", "key": "C", "capo": 0, "sections": [{"index": 0, "kind": "verse", "label": "Verse 1", "repeat_of": null, "lines": [{"segments": [{"chord": "C", "text": "Walking down the "}, {"chord": "G", "text": "road tonight"}]}, {"segments": [{"chord": "F", "text": "Counting all the "}, {"chord": "C", "text": "lights until the morning comes"}]}]}, {"index": 1, "kind": "chorus", "label": "Chorus", "repeat_of": null, "lines": [{"segments": [{"chord": "F", "text": "Over the "}, {"chord": "C", "text": "river and home"}]}, {"segments": [{"chord": "Am", "text": "Nobody "}, {"chord": "G", "text": "waits there"}]}]}, {"index": 2, "kind": "bridge", "label": "Bridge", "repeat_of": null, "lines": [{"segments": [{"chord": "Am", "text": "Hold the "}, {"chord": "F", "text": "line "}, {"chord": "G", "text": "here"}]}]}]}, "sounding": false, "shift": 0, "parts": [{"state": "changed", "old": 0, "new": 0, "lines": [{"state": "same", "old": 0, "new": 0}, {"state": "changed", "old": 1, "new": 1}]}, {"state": "same", "old": 1, "new": 1, "lines": []}, {"state": "removed", "old": 2, "new": null, "lines": [{"state": "removed", "old": 0, "new": null}]}, {"state": "added", "old": null, "new": 2, "lines": [{"state": "added", "old": null, "new": 0}]}], "notes": [{"op": "changed", "what": "both", "old": "Counting all the lamps until the morning comes", "new": "Counting all the lights until the morning comes", "old_chords": "D C", "new_chords": "F C", "part": "Verse 1", "kind": "verse", "line": 2}, {"op": "removed", "what": "part", "part": "Other", "kind": "other", "side": "after", "near": "Chorus", "near_kind": "chorus", "count": 1, "chords": false}, {"op": "added", "what": "part", "part": "Bridge", "kind": "bridge", "side": "after", "near": "Chorus", "near_kind": "chorus", "count": 1, "chords": true}], "same_fields": ["title", "artist", "key", "capo"], "same_parts": 1, "complete": true};
// the content of the new and the deleted part, folded on the card: a long line, one without a break, a note
CHANGE.notes[1].lines = CHANGE.before.sections[2].lines;
CHANGE.notes[2].lines = [
  ...CHANGE.after.sections[2].lines,
  { segments: [{ chord: "Am", text: "Hold the line until the very last lamp goes out " }, { chord: "F", text: "and the road is dark again" }] },
  { segments: [{ chord: "C#m7b5/G#", text: "o".repeat(90) }] },
];
CHANGE.notes[2].count = CHANGE.notes[2].lines.length;
const PROPOSAL = "22222222-2222-4222-8222-222222222222"; // the address takes a real id only
const PROPOSED = {
  sheet_id: "s1", title: SHEETS[0].title, state: "open", version: null, change: CHANGE,
  proposal: {
    id: PROPOSAL, task_id: "t1", node_id: null, node: "sheets", capability: "sheets.edit", kind: "sheet_edit", origin: "agent",
    input: { id: "s1", edits: [{ kind: "replace", old: "[D]Counting", new: "[F]Counting" }] },
    reason: "The second line of the verse is sung over F, not over D, as the person wrote in the chat",
    effect: "", who_notices: "", way_back: "", evidence: [], diff: DIFF.join("\n"),
    status: "pending", created_at: "2026-12-22T10:00:00Z", expires_at: null, result: null,
  },
};
const SHEET_ROUTES = {
  [`/api/sheets/proposed/${PROPOSAL}`]: PROPOSED,
  "/api/sheets/trash": { sheets: [{ ...SHEETS[3], id: "t1", title: "A Deleted Song With A Rather Long Title", deleted_at: "2026-12-21T19:30:00Z" }] },
  "/api/sheets/s1/history": { versions: HISTORY },
  "/api/sheets/s1/history/3": { ...HISTORY[1], chordpro: "x", against: 2, diff: DIFF, change: CHANGE },
  "/api/sheets": { sheets: SHEETS },
  "/api/sheets/research": { jobs: [] },
  "/api/sheets/setlists": {
    setlists: [{ id: "l1", name: "A Setlist With A Rather Long Name For The Evening", items: SHEETS.map((s) => ({ sheet_id: s.id, newest: true })), updated_at: null, created_at: null }],
  },
  "/api/sheets/s1": DETAIL,
};

// the fake hub's start data plus the Sheets program
const withSheets = (b, look) => ({
  ...b,
  // the windows shell keeps its windows on the hub: Sheets is open and in front
  prefs: { ...b.prefs, look, desktop: { ...b.prefs.desktop, open: ["sheets"], focus: "sheets" } },
  modules: [...b.modules, { id: "page.sheets", kind: "page", admin: false, needs: null, allowed: true }],
  workspaces: [...b.workspaces, { ...b.workspaces[0], key: "sheets", title: "Sheets", modules: ["page.sheets"], position: 28 }],
});

const problems = [];
let runs = 0;
const fail = (where, what) => problems.push(`${where}: ${what}`);

/** Runs in the page: the library table. */
function measureLibrary() {
  const table = document.querySelector("[data-testid=sheets-list]");
  if (!table) return null;
  const shown = (el) => el.getClientRects().length > 0;
  const lines = (el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    return new Set([...r.getClientRects()].map((q) => Math.round(q.top))).size;
  };
  const wrap = table.parentElement.getBoundingClientRect();
  return {
    vw: window.innerWidth,
    pageScrollX: document.documentElement.scrollWidth - window.innerWidth,
    tableRight: table.getBoundingClientRect().right,
    wrapRight: Math.min(wrap.right, window.innerWidth),
    heads: [...table.querySelectorAll("th")].filter(shown).filter((th) => lines(th) > 1).map((th) => th.textContent.trim()),
    keys: [...table.querySelectorAll(".sheets-col-key")].filter((td) => lines(td) > 1).map((td) => td.textContent.trim()),
    // one row per song, its title the only link (#159)
    rows: table.querySelectorAll("tbody tr").length,
    links: [...table.querySelectorAll("tbody tr")].filter((tr) => tr.querySelectorAll("a").length !== 1).length,
  };
}

/** Runs in the page: what in a list of entries runs out of it sideways or is cut. */
function measureWide(selector) {
  const root = document.querySelector(selector);
  if (!root) return null;
  const right = Math.min(root.getBoundingClientRect().right, window.innerWidth) + 0.5;
  return {
    diff: !!root.querySelector("[data-testid=sheet-history-diff]"),
    out: [...root.querySelectorAll("*")]
      .filter((el) => el.getClientRects().length && (el.getBoundingClientRect().right > right || el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).display !== "inline"))
      .map((el) => `"${el.textContent.trim().slice(0, 40)}" does not fit`),
  };
}

/** Runs in the page: the protected card's own content (a shadow root, which measureWide cannot see). */
function measureCard() {
  const host = document.querySelector("[data-testid=sheet-proposed] [data-trusted-surface]");
  const root = host?.shadowRoot;
  if (!root || root.querySelectorAll("button").length < 2) return null;
  const folds = [...root.querySelectorAll(".change-notes details")];
  if (folds.length !== 2) return [`card: ${folds.length} folded contents for 2 parts`];
  for (const d of folds) d.open = true;
  const right = Math.min(host.getBoundingClientRect().right, window.innerWidth) + 0.5;
  return [...root.querySelectorAll("button, a, p, li, h3, summary")]
    .filter((el) => el.getClientRects().length && el.getBoundingClientRect().right > right)
    .map((el) => `card: "${el.textContent.trim().slice(0, 40)}" does not fit`);
}

/** Runs in the page: the stage's bar. */
function measureStage() {
  const tools = document.querySelector(".sheet-stage-tools");
  if (!tools) return null;
  return {
    vw: window.innerWidth,
    opacity: Number(getComputedStyle(tools).opacity),
    // two tools on top of each other (a narrow stage puts them on two or three rows)
    overlaps: (() => {
      const bs = [...tools.querySelectorAll("button")].map((b) => ({ text: b.textContent.trim(), r: b.getBoundingClientRect() }));
      const hits = [];
      for (let i = 0; i < bs.length; i++)
        for (let j = i + 1; j < bs.length; j++) {
          const a = bs[i].r, b = bs[j].r;
          if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) hits.push(`"${bs[i].text}" and "${bs[j].text}"`);
        }
      return hits;
    })(),
    // CSS size, not the drawn box: the Schreibtisch look draws its windows scaled to 97.5 %
    small: [...tools.querySelectorAll(".sheet-stage-transpose button:not(.sheet-transpose-reset)")]
      .filter((b) => b.offsetWidth < 44 || b.offsetHeight < 44)
      .map((b) => `"${b.textContent.trim()}" is ${b.offsetWidth}x${b.offsetHeight}`),
    out: [...tools.querySelectorAll("button")]
      .map((b) => ({ text: b.textContent.trim(), r: b.getBoundingClientRect() }))
      .filter(({ r }) => r.right > window.innerWidth + 0.5 || r.left < -0.5 || r.bottom > window.innerHeight + 0.5)
      .map(({ text, r }) => `"${text}" ends at ${Math.round(r.right)}`),
    // inside the window but under something else (the windows shell's taskbar covered "Leave")
    covered: [...tools.querySelectorAll("button")]
      .filter((b) => {
        const r = b.getBoundingClientRect();
        const x = Math.min(r.left + r.width / 2, window.innerWidth - 1);
        const y = Math.min(r.top + r.height / 2, window.innerHeight - 1);
        const hit = document.elementFromPoint(x, y);
        return !hit || !b.contains(hit);
      })
      .map((b) => b.textContent.trim()),
  };
}

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM ?? undefined, args: ["--no-sandbox"] });
const server = await serve(dist);
const base = `http://127.0.0.1:${server.address().port}/`;
try {
  for (const look of LOOKS) for (const shell of SHELLS) for (const lang of LANGS) {
    for (const [w, h] of SIZES) {
      // the overlay is the desktop client's: a PC screen, no phone
      if (shell === "overlay" && w < 1024) continue;
      const where = `${w}x${h} ${lang} ${shell} ${look}`;
      const touch = w < NARROW_PX;
      const ctx = await browser.newContext({ viewport: { width: w, height: h }, locale: lang, hasTouch: touch, isMobile: touch, reducedMotion: "reduce" });
      await ctx.addInitScript(([s, client]) => {
        localStorage.setItem("topcoat.devToken", "t");
        localStorage.setItem("topcoat.shell", s === "overlay" ? "windows" : s);
        if (s === "overlay") window.topcoatClient = Object.assign(window.topcoatClient || {}, { config: client });
      }, [shell, CLIENT]);
      const page = await ctx.newPage();
      watchCsp(page, (m) => problems.push(`content security policy: ${m}`));
      let prefs = withSheets(JSON_ROUTES["/api/ui/bootstrap"], look).prefs;
      await page.route("**/api/**", (route) => {
        const path = new URL(route.request().url()).pathname;
        // the windows shell saves where its windows are (and what they show) on the hub and reads it back
        if (path === "/api/ui/prefs" && route.request().method() === "PUT") {
          prefs = { ...prefs, ...route.request().postDataJSON() };
          return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(prefs) });
        }
        if (path === "/api/stream") return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
        let body = SHEET_ROUTES[path] ?? JSON_ROUTES[path];
        if (path === "/api/me") body = { ...body, language: lang };
        if (path === "/api/ui/workspaces/sheets/agent") body = JSON_ROUTES["/api/ui/workspaces/chat/agent"];
        if (path === "/api/ui/bootstrap") body = { ...withSheets(body, look), prefs };
        return route.fulfill({ status: body === undefined ? 404 : 200, contentType: "application/json", body: JSON.stringify(body ?? {}) });
      });
      const shot = async (name) => SHOTS && page.screenshot({ path: join(SHOTS, `${w}x${h}-${lang}-${shell}-${look}-${name}.png`) });
      // a full load lands on the start page in some shells: load "/", then set the address (deep links)
      await page.goto(shell === "overlay" ? `${base}?overlay=1&screen=s1` : base);
      await page.waitForTimeout(600);
      await page.keyboard.press("Escape");
      await page.evaluate(() => (location.hash = "#/sheets"));
      await page.waitForSelector("[data-testid=sheets-list]", { timeout: 10000 }).catch(() => undefined);
      await page.waitForTimeout(250);
      await shot("library");
      const lib = await page.evaluate(measureLibrary);
      runs++;
      if (!lib) fail(where, "no library table");
      else {
        if (lib.pageScrollX > 0) fail(`${where} library`, `the page scrolls ${lib.pageScrollX} px sideways`);
        if (lib.tableRight > lib.wrapRight + 0.5) fail(`${where} library`, `the table ends at ${Math.round(lib.tableRight)}, its column at ${Math.round(lib.wrapRight)}`);
        for (const th of lib.heads) fail(`${where} library`, `the column title "${th}" breaks`);
        for (const k of lib.keys) fail(`${where} library`, `the key "${k}" breaks`);
        if (lib.rows !== 4) fail(`${where} library`, `${lib.rows} rows for 4 songs`);
        if (lib.links) fail(`${where} library`, `${lib.links} row(s) with more links than the title`);
      }

      // a chosen setlist takes the table's place: nothing of it may stand outside the page
      await page.click(".setlist-picker li:nth-child(2) button", { timeout: 2000 }).catch(() => undefined);
      await page.waitForSelector("[data-testid=setlist-items]", { timeout: 2000 }).catch(() => undefined);
      await shot("setlist");
      const set = await page.evaluate(measureWide, "[data-testid=setlists] .sheets-library-main");
      const setScroll = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      runs++;
      if (!set || !(await page.$("[data-testid=setlist-items]"))) fail(`${where} setlist`, "the setlist cannot be opened");
      else for (const o of set.out) fail(`${where} setlist`, o);
      if (setScroll > 0) fail(`${where} setlist`, `the page scrolls ${setScroll} px sideways`);
      await page.click(".setlist-picker li:nth-child(1) button", { timeout: 2000 }).catch(() => undefined);

      await page.click("[data-testid=sheets-trash-open]", { timeout: 2000 }).catch(() => undefined);
      await page.waitForSelector("[data-testid=sheets-trash]", { timeout: 2000 }).catch(() => undefined);
      await shot("trash");
      const bin = await page.evaluate(measureWide, "[data-testid=sheets-trash]");
      runs++;
      if (!bin) fail(`${where} trash`, "the trash cannot be opened");
      else for (const o of bin.out) fail(`${where} trash`, o);
      await page.keyboard.press("Escape");

      // open the song like a person does: its title in the library
      await page.click(".sheets-col-title a[href='#/sheets/s1']", { timeout: 2000 }).catch(() => undefined);
      await page.waitForSelector("[data-testid=sheet-stage-open]", { timeout: 10000 }).catch(() => undefined);
      await page.waitForTimeout(250);
      await shot("sheet");
      await page.click(".sheet-tabs button:nth-child(2)", { timeout: 2000 }).catch(() => undefined);
      const sources = [];
      for (const n of [1, 2]) {
        await page.click(`.sheet-sources li:nth-child(${n}) button[aria-expanded]`, { timeout: 2000 }).catch(() => undefined);
        await page.waitForSelector(`.sheet-sources li:nth-child(${n}) [data-testid=sheet-source-text]`, { timeout: 2000 }).catch(() => sources.push(`no full text of source ${n}`));
        await shot(`sources-${n}`);
        sources.push(...((await page.evaluate(measureWide, ".sheet-sources"))?.out ?? ["no sources"]));
      }
      runs++;
      for (const o of sources) fail(`${where} sources`, o);
      await page.click(".sheet-tabs button:nth-last-child(2)", { timeout: 2000 }).catch(() => undefined);
      await page.click(".sheet-history li:nth-child(2) button", { timeout: 2000 }).catch(() => undefined);
      await page.waitForSelector("[data-testid=sheet-history-diff]", { timeout: 2000 }).catch(() => undefined);
      await shot("history");
      const hist = await page.evaluate(measureWide, "[data-testid=sheet-history]");
      runs++;
      if (!hist || !hist.diff) fail(`${where} history`, "no history with its diff");
      else for (const o of hist.out) fail(`${where} history`, o);
      // the same change as a proposal: drawn in the sheet, with the card that decides it
      await page.evaluate((id) => (location.hash = `#/sheets/s1/proposal/${id}`), PROPOSAL);
      await page.waitForSelector("[data-testid=sheet-proposed]", { timeout: 5000 }).catch(() => undefined);
      await page.waitForTimeout(250);
      await shot("proposal");
      await page.evaluate(() => document.querySelector("[data-trusted-surface]")?.scrollIntoView({ block: "end" }));
      await shot("proposal-card");
      const offered = await page.evaluate(measureWide, "[data-testid=sheet-proposed]");
      const buttons = await page.evaluate(measureCard);
      await page.evaluate(() => document.querySelector("[data-trusted-surface]")?.scrollIntoView({ block: "end" }));
      await shot("proposal-card-open");
      runs++;
      if (!offered || !buttons) fail(`${where} proposal`, "no proposed change with its card");
      else for (const o of [...offered.out, ...buttons]) fail(`${where} proposal`, o);
      await page.evaluate(() => (location.hash = "#/sheets/s1"));
      await page.waitForSelector("[data-testid=sheet-stage-open]", { timeout: 5000 }).catch(() => undefined);
      if (!(await page.click("[data-testid=sheet-stage-open]", { timeout: 2000 }).then(() => true, () => false))) {
        fail(where, "the stage cannot be opened");
        await ctx.close();
        continue;
      }
      await page.waitForTimeout(400);
      await shot("stage");
      const st = await page.evaluate(measureStage);
      runs++;
      if (!st) fail(`${where} stage`, "no tools");
      else {
        for (const o of st.out) fail(`${where} stage`, `${o}, the window at ${st.vw}`);
        for (const c of st.covered) fail(`${where} stage`, `"${c}" is covered by another element`);
        for (const o of st.overlaps) fail(`${where} stage`, `${o} overlap`);
        for (const sm of st.small) fail(`${where} stage`, `${sm}, under 44 px`);
        if (touch && st.opacity < 1) fail(`${where} stage`, `the tools are dimmed (${st.opacity}) on a touch screen`);
      }
      await ctx.close();
    }
  }
} finally {
  await browser.close();
  server.close();
}

if (problems.length) {
  console.error(`sheets-check: ${problems.length} problem(s) in ${runs} measurements`);
  for (const p of problems) console.error(`  ${p}`);
  process.exit(1);
}
console.log(`sheets-check: ${runs} measurements, no problems`);
