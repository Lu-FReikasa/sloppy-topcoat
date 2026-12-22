// GUI census: every application of the navigation shell, every view in it and every tab of a view,
// each as a screenshot, a compact tree of what a person can perceive and operate
// (lib/snapshot-page.mjs, the same tree browser.snapshot gives the agents) and the layout audit
// (lib/audit-page.mjs). Plus one summary line per view, so a reader (a person, Claude, a local
// model) sees where the GUI is crowded without looking at every picture.
//
//   BASE=https://127.0.0.1:18443 TC_TOKEN=<dev token> OUT=<dir> node web/scripts/gui-census.mjs
//
// scripts/dev/gui-census.sh does that against the live hub: it forwards the hub's port over ssh and
// reads the token there, so it is never written to disk.
//
// It only looks. The clicks are navigation: an application link, a view in the shell's navigation,
// a `role=tab`. Nothing that saves, starts or deletes is pressed (tabs whose name says so are
// skipped). The output holds real data of the hub (names, hosts): keep OUT outside the repo.
//
// SIZE=1920x1080, LANG_GUI=de, APPS=projects,wiki limits the applications, MAX_TABS=8 per view,
// CHANNEL=msedge (default; "chromium" for Playwright's own), SHOTS=0 skips the pictures.
import fs from "node:fs";
import path from "node:path";
import { auditInPage } from "./lib/audit-page.mjs";
import { snapshotInPage } from "./lib/snapshot-page.mjs";

const base = (process.env.BASE ?? "").replace(/\/$/, "");
const token = process.env.TC_TOKEN ?? "";
if (!base || !token) {
  console.error(
    "BASE and TC_TOKEN are needed (scripts/dev/gui-census.sh sets both)",
  );
  process.exit(2);
}
const out = process.env.OUT ?? "gui-census";
const [w, h] = (process.env.SIZE ?? "1920x1080").split("x").map(Number);
const lang = process.env.LANG_GUI ?? "de";
const onlyApps = (process.env.APPS ?? "").split(",").filter(Boolean);
const maxTabs = Number(process.env.MAX_TABS ?? 8);
const shots = process.env.SHOTS !== "0";
const channel = process.env.CHANNEL ?? "msedge";
// a tab whose name says it acts is not navigation
const ACTING =
  /^(l[öo]sch|delete|start|run|send|senden|speichern|save|apply|anwenden|einspielen|roll)/i;

const LIMITS = { minTarget: 40, minFont: 12, minContrast: 4.5, maxPerCheck: 5 };
const CHECKS = ["clipped_text", "overlap", "inner_scroll", "page_scroll"];

// playwright or playwright-core, whichever is there (not a dependency of the web package, like the
// overlay checks)
let chromium;
for (const name of ["playwright", "playwright-core"]) {
  chromium = (await import(name).catch(() => null))?.chromium;
  if (chromium) break;
}
if (!chromium) {
  console.error("gui-census needs `playwright` or `playwright-core`");
  process.exit(2);
}
const browser = await chromium.launch(
  channel === "chromium" ? {} : { channel },
);
const ctx = await browser.newContext({
  viewport: { width: w, height: h },
  ignoreHTTPSErrors: true, // the hub's own certificate, reached through a forwarded port
  locale: lang,
});
await ctx.addInitScript(
  ([tok, l]) => {
    localStorage.setItem("topcoat.devToken", tok);
    localStorage.setItem("topcoat.shell", "nav");
    localStorage.setItem("topcoat.language", l);
  },
  [token, lang],
);
const page = await ctx.newPage();
fs.mkdirSync(out, { recursive: true });

const boot = await (
  await fetch(`${base}/api/ui/bootstrap`, {
    headers: { Authorization: `Bearer ${token}` },
  }).catch((e) => {
    console.error(
      `hub not reached: ${e.message} (self-signed? NODE_TLS_REJECT_UNAUTHORIZED=0)`,
    );
    process.exit(1);
  })
).json();
console.log(
  `workspaces: ${(boot.workspaces ?? []).map((ws) => ws.key).join(", ")}`,
);
const apps = (boot.workspaces ?? [])
  .filter((ws) => !onlyApps.length || onlyApps.includes(ws.key))
  .sort((a, b) => a.position - b.position);

const slug = (s) =>
  String(s)
    .toLowerCase()
    .replace(/[^a-z0-9äöüß]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 40) || "x";

const settle = async () => {
  await page
    .waitForLoadState("networkidle", { timeout: 8000 })
    .catch(() => undefined);
  await page.waitForTimeout(600);
};

const rows = [];
async function capture(app, view, tab) {
  const name = [app.key, view, tab].filter(Boolean).map(slug).join("--");
  // the snapshot's scope is a ref: register the shell's main area under one (the navigation on the
  // left is the same in every view and would only repeat)
  const scoped = await page.evaluate(() => {
    const main = document.querySelector(".ws-main");
    if (!main) return false;
    window.__tcRefs ??= new Map();
    window.__tcRefs.set("main", main);
    return true;
  });
  const snap = await page.evaluate(snapshotInPage, {
    scope: scoped ? "main" : undefined,
    layout: false,
    maxNodes: 1500,
  });
  const audit =
    (
      await page
        .evaluate(auditInPage, { checks: CHECKS, opts: LIMITS })
        .catch(() => null)
    )?.violations ?? [];
  const count = (re) => snap.nodes.filter((n) => re.test(n.role)).length;
  const row = {
    name,
    app: app.title,
    view: view ?? "",
    tab: tab ?? "",
    buttons: count(/^button$/),
    fields: count(/^(textbox|searchbox|spinbutton|checkbox|radio|slider)$/),
    selects: count(/^(combobox|listbox)$/),
    links: count(/^link$/),
    text: snap.nodes
      .filter((n) => n.role === "text")
      .reduce((s, n) => s + n.name.length, 0),
    nodes: snap.shown + snap.omitted,
    findings: audit.length,
  };
  rows.push(row);
  const lines = snap.nodes.map(
    (n) =>
      `${"  ".repeat(Math.min(n.d ?? 0, 12))}${n.role} "${n.name}"${n.state ? ` ${JSON.stringify(n.state)}` : ""}`,
  );
  const head = `# ${row.app} / ${row.view} / ${row.tab}\n# ${row.buttons} buttons, ${row.fields} fields, ${row.selects} selects, ${row.text} chars of text\n`;
  const auditText = audit.length
    ? `\n# audit\n${audit.map((a) => `- ${JSON.stringify(a)}`).join("\n")}\n`
    : "";
  fs.writeFileSync(
    path.join(out, `${name}.txt`),
    head + lines.join("\n") + "\n" + auditText,
  );
  if (shots) await page.screenshot({ path: path.join(out, `${name}.png`) });
  console.log(
    `${name}: ${row.buttons}b ${row.fields}f ${row.selects}s ${row.findings} findings`,
  );
}

async function tabsOf(app, view) {
  const tabs = page.locator(".ws-main [role='tab']");
  const n = Math.min(await tabs.count(), maxTabs);
  const names = [];
  for (let i = 0; i < n; i++)
    names.push(((await tabs.nth(i).textContent()) ?? "").trim());
  for (let i = 0; i < names.length; i++) {
    if (!names[i] || ACTING.test(names[i])) continue;
    if (i > 0) {
      const clicked = await tabs
        .nth(i)
        .click({ timeout: 2000 })
        .then(
          () => true,
          () => false,
        );
      if (!clicked) continue;
      await settle();
    }
    await capture(app, view, names[i]);
  }
  return names.length;
}

// Deeper steps per application: texts of things to open one after the other (an Akte, a card), each
// captured. DEEP=project=Akte: Topcoat>2.66;wiki=… replaces the default.
const DEEP = Object.fromEntries(
  // the board sits in the "View" menu since Akten A2; the second click closes the menu again
  (process.env.DEEP ?? "project=Ablage: Topcoat>Ansicht ▾>Board>Ansicht ▾>2.66")
    .split(";")
    .filter(Boolean)
    .map((e) => [
      e.slice(0, e.indexOf("=")),
      e.slice(e.indexOf("=") + 1).split(">"),
    ]),
);
async function deeper(app) {
  for (const label of DEEP[app.key] ?? []) {
    // a control with exactly that name first, else any text that is exactly it
    const main = page.locator(".ws-main");
    const byRole = main
      .getByRole("button", { name: label, exact: true })
      .first();
    const target = (await byRole.count())
      ? byRole
      : main.getByText(label, { exact: true }).first();
    const clicked = await target.click({ timeout: 4000 }).then(
      () => true,
      () => false,
    );
    if (!clicked) {
      console.log(`${app.key}: "${label}" not found, deeper steps end`);
      return;
    }
    await settle();
    await capture(app, label, null);
  }
}

// The start page belongs to no application: its link stands above them.
if (!onlyApps.length || onlyApps.includes("overview")) {
  const start = { key: "overview", title: "Overview" };
  await page.goto(`${base}/`);
  await settle();
  const link = page.locator(".ws-nav-overview").first();
  if (
    await link.click({ timeout: 4000 }).then(
      () => true,
      () => false,
    )
  ) {
    await settle();
    await capture(start, null, null);
  } else console.log("no link to the overview");
}

for (const app of apps) {
  await page.goto(`${base}/#/w/${encodeURIComponent(app.key)}`);
  await settle();
  const viewButtons = page.locator(".ws-nav-views button");
  const views = [];
  for (let i = 0; i < (await viewButtons.count()); i++)
    views.push(((await viewButtons.nth(i).textContent()) ?? "").trim());
  if (!views.length) {
    if (!(await tabsOf(app, null))) await capture(app, null, null);
    await deeper(app);
    continue;
  }
  for (let i = 0; i < views.length; i++) {
    const clicked = await viewButtons
      .nth(i)
      .click({ timeout: 3000 })
      .then(
        () => true,
        () => false,
      );
    if (!clicked) continue;
    await settle();
    if (!(await tabsOf(app, views[i]))) await capture(app, views[i], null);
  }
}
await browser.close();

const heavy = [...rows].sort(
  (a, b) =>
    b.buttons + b.fields + b.selects - (a.buttons + a.fields + a.selects),
);
const table = (rs) =>
  [
    "| view | buttons | fields | selects | links | text chars | audit |",
    "|---|---:|---:|---:|---:|---:|---:|",
    ...rs.map(
      (r) =>
        `| ${[r.app, r.view, r.tab].filter(Boolean).join(" / ")} | ${r.buttons} | ${r.fields} | ${r.selects} | ${r.links} | ${r.text} | ${r.findings} |`,
    ),
  ].join("\n");
fs.writeFileSync(
  path.join(out, "summary.md"),
  `# GUI census ${new Date().toISOString().slice(0, 16)} (${w}x${h}, ${lang})\n\n` +
    `${rows.length} views. Files per view: \`<name>.txt\` (tree + audit)${shots ? ", `<name>.png`" : ""}.\n\n` +
    `## The 10 with the most controls\n\n${table(heavy.slice(0, 10))}\n\n## All\n\n${table(rows)}\n`,
);
fs.writeFileSync(path.join(out, "views.json"), JSON.stringify(rows, null, 1));
console.log(`${rows.length} views -> ${out}/summary.md`);
