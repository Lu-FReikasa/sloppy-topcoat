// The parts of the GUI census (gui-census.mjs) that need no browser: which addresses to open, which
// texts are not translated, and the summary.

/** What to open: every view of the GUI map (proto/ui/gui-map.json), so a new page is in the census
 *  without a change here, and the views that need an item where `items` knows one. Pure.
 *  @param items view id -> {name: address, or {href, steps: texts to click}}
 *  @param only parts of view ids; empty = all */
export function targetsOf(map, items = {}, only = []) {
  const targets = [];
  const closed = [];
  for (const v of map.views) {
    if (v.id.startsWith("shell.")) continue;
    if (only.length && !only.some((o) => v.id.replace(/^page\./, "") === o || v.id === o)) continue;
    if (v.link) targets.push({ view: v.id, item: "", href: v.link, steps: [] });
    else if (!items[v.id]) closed.push(v.id);
    for (const [item, at] of Object.entries(items[v.id] ?? {}))
      targets.push({ view: v.id, item, ...(typeof at === "string" ? { href: at, steps: [] } : at) });
  }
  return { targets, closed };
}

function flatten(catalogue, prefix = "", out = new Map()) {
  for (const [k, v] of Object.entries(catalogue))
    if (v && typeof v === "object") flatten(v, `${prefix}${k}.`, out);
    else out.set(prefix + k, String(v).replace(/\s+/g, " ").trim());
  return out;
}

const PLACE = /\{\{[^}]*\}\}/;

const letters = (s) => s.replace(/[^\p{L}]/gu, "").length;

/** One language: does a text on the screen come from its catalogue? */
function matcher(entries) {
  const values = [...entries.values()];
  const exact = new Set(values);
  // a sentence with a link in it reaches the screen in pieces
  const blob = values.join("\n");
  const places = new RegExp(PLACE, "g");
  const patterns = values
    .filter((v) => PLACE.test(v) && letters(v.replace(places, "")) >= 2)
    .map((v) => ({
      re: new RegExp(`^${v.split(places).map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("(.*)")}$`, "s"),
      sure: letters(v.replace(places, "")) >= 8,
    }));
  const whole = new Map();
  return (text, data = "") => {
    if (!whole.has(text)) whole.set(text, exact.has(text) || (text.length >= 12 && blob.includes(text)));
    if (whole.get(text)) return true;
    return patterns.some(({ re, sure }) => {
      const filled = re.exec(text)?.slice(1);
      // "{{a}} of {{b}}" fits many a text: what fills it must be known too
      return !!filled && (sure || filled.every((p) => letters(p) < 3 || data.includes(p) || exact.has(p)));
    });
  };
}

/** Finds the texts of a view that are not in the language of the GUI. `data` is everything the hub
 *  sent (the person's own words are in whatever language they are).
 *  @returns {(lang: "en"|"de", texts: {text: string, at: string}[], data: string) => {kind: string, at: string, what: string}[]} */
export function translationCheck(catalogues) {
  const flat = Object.fromEntries(Object.entries(catalogues).map(([l, c]) => [l, flatten(c)]));
  const from = Object.fromEntries(Object.entries(flat).map(([l, c]) => [l, matcher(c)]));
  const keys = new Set(Object.values(flat).flatMap((c) => [...c.keys()]));
  return (lang, texts, data) => {
    const found = new Map();
    for (const { text, at } of texts) {
      if (found.has(text) || !/\p{L}{3}/u.test(text) || from[lang](text, data)) continue;
      const other = Object.keys(from).find((l) => l !== lang && from[l](text, data));
      const add = (what) => found.set(text, { kind: "untranslated", at, what: `"${text.slice(0, 80)}" ${what}` });
      // "node-amd: Hausmodell", "Runden (Schnell)": put together from texts that are fine
      const parts = text.split(/[:,·()„“"›]/).map((p) => p.trim());
      if (keys.has(text) || /^[a-z]\w*(\.\w+){2,}$/i.test(text)) add("is the key of a text, not the text");
      else if (data.includes(text) || parts.every((p) => !/\p{L}{3}/u.test(p) || from[lang](p, data) || data.includes(p))) continue;
      else if (other) add(`is the text for "${other}"`);
      // one word may be a name; two and more that no catalogue has are written into the code
      else if (/\p{L}{3}\S*\s+(.*\s)?\S*\p{L}{3}/u.test(text) && !/\d/.test(text)) add("is in no catalogue");
    }
    return [...found.values()];
  };
}

/** The English text for a text of any catalogue, so a tab has one name in every variant; a text that
 *  is in none stays as it is. */
export function inEnglish({ en, ...others }) {
  const english = flatten(en);
  const known = new Map();
  for (const c of Object.values(others)) for (const [k, v] of flatten(c)) if (english.has(k) && !known.has(v)) known.set(v, english.get(k));
  const own = new Set(english.values());
  return (text) => (own.has(text) ? text : (known.get(text) ?? text));
}

/** All texts in a hub answer, for `translationCheck`. Pure. */
export function textsIn(value, out = []) {
  if (typeof value === "string") out.push(value.replace(/\s+/g, " "));
  else if (value && typeof value === "object") for (const v of Object.values(value)) textsIn(v, out);
  return out;
}

const KINDS = {
  failed: "a view that did not come up",
  overflow: "scrolls sideways, or a scroll area inside another",
  cut: "text cut off without a mark",
  shortened: "text shortened with … and the rest nowhere",
  overlap: "controls on top of each other",
  empty: "three quarters of the view or more are one empty area",
  untranslated: "text that is not in the GUI's language",
  error: "an error of the page",
};

const cell = (s) => String(s).replace(/\|/g, "\\|").replace(/\s+/g, " ");

/** The one summary: findings per kind, then per view what is wrong and in which variants. Pure.
 *  @param rows one per view and variant (views.json) */
export function summaryOf(rows, { title, missed }) {
  const variants = [...new Set(rows.map((r) => r.variant))];
  const views = new Map();
  for (const r of rows) {
    if (!views.has(r.key)) views.set(r.key, []);
    views.get(r.key).push(r);
  }
  const lines = [`# ${title}`, "", `${views.size} views in ${variants.length} variants (${variants.join(", ")}). Per view and variant: \`<name>.png\`, \`<name>.txt\` (findings, tree of the controls); all of it as data in \`views.json\`.`, ""];

  lines.push("## Findings by kind", "", "| kind | what | views | findings |", "|---|---|---:|---:|");
  for (const [kind, what] of Object.entries(KINDS)) {
    const hit = rows.filter((r) => r.findings.some((f) => f.kind === kind));
    const n = hit.reduce((s, r) => s + r.findings.filter((f) => f.kind === kind).length + (r.more[kind] ?? 0), 0);
    lines.push(`| ${kind} | ${what} | ${new Set(hit.map((r) => r.key)).size} | ${n} |`);
  }
  if (missed.length) lines.push("", "## Not opened", "", ...missed.map((m) => `- ${m}`));

  lines.push("", "## All views", "", "| view | buttons | fields | selects | disabled | empty % | findings |", "|---|---:|---:|---:|---:|---:|---:|");
  const max = (rs, k) => Math.max(...rs.map((r) => r[k]));
  for (const [key, rs] of views)
    lines.push(`| ${cell(key)} | ${["buttons", "fields", "selects", "disabled", "empty"].map((k) => max(rs, k)).join(" | ")} | ${Math.max(...rs.map((r) => r.findings.length))} |`);

  lines.push("", "The highest number of all variants.", "", "## Findings by view", "");
  for (const [key, rs] of views) {
    const seen = new Map();
    for (const r of rs)
      for (const f of r.findings) {
        // the same fault at another size has other numbers
        const id = `${f.kind}|${f.at}|${f.what.replace(/\d+/g, "#")}`;
        if (!seen.has(id)) seen.set(id, { f, at: [] });
        seen.get(id).at.push(r.variant);
      }
    if (!seen.size) continue;
    lines.push(`### ${key}`, "");
    const order = Object.keys(KINDS);
    for (const { f, at } of [...seen.values()].sort((a, b) => order.indexOf(a.f.kind) - order.indexOf(b.f.kind)))
      lines.push(`- **${f.kind}** \`${f.at}\`: ${f.what} (${at.length === variants.length ? "everywhere" : [...new Set(at)].join(", ")})`);
    lines.push("");
  }
  return lines.join("\n");
}
