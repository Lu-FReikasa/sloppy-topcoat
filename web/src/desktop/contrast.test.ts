// The text of each look against the background it really stands on, at least 4.5:1 (WCAG AA, #75):
// status badges (text on their fill), the application tags, the closed programs on the control
// room's taskbar, and the links and names on the desk's paper. The colours are read from the
// shipped style sheets, so a change of a token is measured here.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { paletteOf } from "../shell/trustedLook";
import { TRUSTED_CSS } from "../shell/trustedStyle";
import { resolveTheme } from "./theme";

const MIN = 4.5;

interface Rule {
  selector: string;
  /** The at-rule the rule sits in ("" at the top level). */
  within: string;
  decls: Record<string, string>;
}

// Block comments, which hold braces and colons we must not read: matches "/* a { b } */", not "a { b }".
const COMMENT = /\/\*[\s\S]*?\*\//g;
/** One brace of a block: matches "{" and "}", nothing else. */
const BRACE = /[{}]/g;
/** Runs of white space, folded to one space so selectors compare: matches "\n  ", not "a". */
const SPACE = /\s+/g;

/** The rules of a style sheet, with the at-rule each sits in. Enough for our own sheets. */
function parse(file: string): Rule[] {
  return parseCss(readFileSync(`src/${file}`, "utf8"));
}

/** The rules of style sheet text (a file, or the `css` of a built-in theme). */
function parseCss(text: string): Rule[] {
  const css = text.replace(COMMENT, "");
  const fold = (text: string) => text.trim().replace(SPACE, " ");
  const declarations = (body: string): Record<string, string> =>
    Object.fromEntries(
      body
        .split(";")
        .map((d) => [d.slice(0, d.indexOf(":")), d.slice(d.indexOf(":") + 1)] as const)
        .filter(([name]) => name.trim() !== "")
        .map(([name, value]) => [name.trim(), fold(value)]),
    );
  const walk = [...css.matchAll(BRACE)].reduce(
    (acc, m) => {
      const at = m.index;
      const text = css.slice(acc.start, at);
      if (m[0] === "{") return { ...acc, stack: [...acc.stack, fold(text)], start: at + 1 };
      const prelude = acc.stack.at(-1) ?? "";
      const stack = acc.stack.slice(0, -1);
      const within = stack.filter((s) => s.startsWith("@")).join(" ");
      const rules = prelude.startsWith("@")
        ? acc.rules
        : [...acc.rules, { selector: prelude, within, decls: declarations(text) }];
      return { rules, stack, start: at + 1 };
    },
    { rules: [] as Rule[], stack: [] as string[], start: 0 },
  );
  return walk.rules;
}

const SHEETS = Object.fromEntries(
  ["styles.css", "inbox/inbox.css", "chat-layout.css", "desktop/desktop.css", "desktop/leitstand.css", "desktop/schreibtisch.css", "project/project.css", "sheets/sheets.css", "releases/releases.css", "persona/clipper.css"].map(
    (f) => [f, parse(f)],
  ),
);

/** The declarations of the top-level rules of `file` with exactly this selector, later ones winning. */
function decls(file: string, selector: string): Record<string, string> {
  const found = SHEETS[file]!.filter((r) => r.selector === selector && r.within === "");
  expect(found.length, `${selector} in ${file}`).toBeGreaterThan(0);
  return Object.assign({}, ...found.map((r) => r.decls));
}

type RGB = [number, number, number];
type Vars = Record<string, string>;

const CHANNEL_MAX = 255;
const PERCENT = 100;
/** How deep a variable may refer to another before we give up (a cycle would loop). */
const MAX_VAR_DEPTH = 10;
/** A `var()` with an optional plain fallback: matches "var(--ok)" and "var(--pg-hue, 140)", not "--ok". */
const VAR = /var\((--[\w-]+)(?:,\s*([^()]+))?\)/g;
/** The only calc() the looks use, a percentage times a factor: matches "calc(70% * 0.3)", not "calc(1px + 2px)". */
const CALC = /calc\(\s*([\d.]+)%\s*\*\s*([\d.]+)\s*\)/g;
/** A hex colour of three or six digits: matches "#fff" and "#1b2230", not "#ffff". */
const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;
/** hsl() with space or comma syntax, no alpha: matches "hsl(200 60% 24%)", not "hsl(200 60% 24% / 0.5)". */
const HSL = /^hsl\(\s*([\d.]+)[\s,]+([\d.]+)%[\s,]+([\d.]+)%\s*\)$/;

/** hsl to rgb, the CSS Color 4 formula. */
function fromHsl(h: number, s: number, l: number): RGB {
  const HUE_SECTOR = 30;
  const SECTORS = 12;
  const k = (n: number) => (n + h / HUE_SECTOR) % SECTORS;
  const a = s * Math.min(l, 1 - l);
  const f = (n: number) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  const RED = 0;
  const GREEN = 8;
  const BLUE = 4;
  return [f(RED), f(GREEN), f(BLUE)].map((x) => Math.round(x * CHANNEL_MAX)) as RGB;
}

/** A colour value with its variables filled in: hex, or hsl() (with calc() of a percentage). */
function colour(value: string, vars: Vars): RGB {
  const fill = (text: string, depth: number): string => {
    if (!text.includes("var(")) return text;
    if (depth >= MAX_VAR_DEPTH) throw new Error(`variables nest too deep in ${value}`);
    const once = text.replace(VAR, (_, name: string, fallback?: string) => {
      const got = vars[name] ?? fallback;
      if (got === undefined) throw new Error(`${name} is not defined (in ${value})`);
      return got;
    });
    return fill(once, depth + 1);
  };
  const v = fill(value, 0).replace(CALC, (_, a: string, b: string) => `${Number(a) * Number(b)}%`);
  const hex = HEX.exec(v);
  if (hex) {
    const digits = hex[1]!;
    const six = digits.length === 3 ? [...digits].map((c) => c + c).join("") : digits;
    return [0, 2, 4].map((i) => parseInt(six.slice(i, i + 2), 16)) as RGB;
  }
  const hsl = HSL.exec(v);
  if (hsl) return fromHsl(Number(hsl[1]), Number(hsl[2]) / PERCENT, Number(hsl[3]) / PERCENT);
  throw new Error(`cannot read the colour ${value} (${v})`);
}

/** Relative luminance and contrast ratio as WCAG 2 defines them. */
const WCAG = { knee: 0.03928, slope: 12.92, offset: 0.055, scale: 1.055, gamma: 2.4, flare: 0.05 };
const WEIGHTS: RGB = [0.2126, 0.7152, 0.0722];

function luminance(rgb: RGB): number {
  const linear = (c: number) => {
    const x = c / CHANNEL_MAX;
    return x <= WCAG.knee ? x / WCAG.slope : ((x + WCAG.offset) / WCAG.scale) ** WCAG.gamma;
  };
  return rgb.reduce((sum, c, i) => sum + WEIGHTS[i]! * linear(c), 0);
}

function ratio(a: RGB, b: RGB): number {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p) as [number, number];
  return (x + WCAG.flare) / (y + WCAG.flare);
}

/** The custom properties in force inside a look, as the cascade gives them (later wins). */
function looksVars(look: "terminal" | "leitstand" | "schreibtisch", hue: number): Vars {
  return {
    "--ws-hue": String(hue),
    ...decls("styles.css", ":root"),
    ...decls("inbox/inbox.css", ":root"),
    ...decls("desktop/desktop.css", ".dt-root"),
    ...(look === "terminal" ? {} : decls(`desktop/${look}.css`, `.dt-look-${look}`)),
  };
}

/** The person's hue moves the surfaces of the terminal and the desk: every 15 degrees is measured. */
const HUE_STEP = 15;
const FULL_CIRCLE = 360;
const HUES = Array.from({ length: FULL_CIRCLE / HUE_STEP }, (_, i) => i * HUE_STEP);
/** Every hue a program can get (`programHue` hashes unknown keys onto the whole circle). */
const ALL_HUES = Array.from({ length: FULL_CIRCLE }, (_, h) => h);
/** The default hue (`Desktop.tsx`), also used for the parts that do not depend on it. */
const ANY_HUE = 140;
const MIN_TAG_PX = 12;
const APPS = ["chat", "research", "dev", "admin", "project"];
/** A badge's fill and text, as `styles.css` pairs them. */
interface Badge {
  name: string;
  fill: string;
  text: string;
}
/** The fills of the status badges (ok, warn, off): light in the dark looks, dark inks on paper. */
const SIGNAL_FILLS = ["var(--ok)", "var(--warn)", "var(--off)"];
/** The badges on the accent fill take the accent's own text colour, like a primary button. The
 *  terminal's accent follows the person's hue, so they are measured at every hue. */
const ACCENT_FILL = "var(--accent)";
/** Every badge rule of `styles.css` on one of these fills, found by its background so a new badge is
 *  measured without being listed here; its text is its own colour or the one `.badge` gives. */
function badges(fills: string[]): Badge[] {
  const base = decls("styles.css", ".badge").color!;
  return SHEETS["styles.css"]!
    .filter((r) => r.within === "" && r.selector.includes("badge") && fills.includes(r.decls.background ?? ""))
    .map((r) => {
      const d = decls("styles.css", r.selector);
      return { name: r.selector, fill: d.background!, text: d.color ?? base };
    });
}
const SIGNAL_BADGES = badges(SIGNAL_FILLS);
const BADGES = [...SIGNAL_BADGES, ...badges([ACCENT_FILL])];

function worst(pairs: { what: string; fg: RGB; bg: RGB }[]) {
  return pairs
    .map((p) => ({ what: p.what, ratio: Math.round(ratio(p.fg, p.bg) * PERCENT) / PERCENT }))
    .filter((p) => p.ratio < MIN);
}

describe.each(["terminal", "leitstand", "schreibtisch"] as const)("the %s look on its dark ground", (look) => {
  it("puts readable text on every status badge", () => {
    const pairs = HUES.flatMap((hue) => {
      const vars = looksVars(look, hue);
      return BADGES.map((b) => ({
        what: `${b.name} hue ${hue}`,
        fg: colour(b.text, vars),
        bg: colour(b.fill, vars),
      }));
    });
    expect(worst(pairs)).toEqual([]);
  });

  it("gives the approval card its own colours at every hue, not the shell's (D113)", () => {
    const desk = look === "schreibtisch" ? decls("desktop/schreibtisch.css", ".dt-look-schreibtisch .dt-program") : {};
    const refused = HUES.filter((hue) => {
      const vars = { ...looksVars(look, hue), ...desk };
      const read = (name: string) => {
        try {
          return colour(vars[name] ?? "", vars);
        } catch {
          return null; // a see-through colour: the shell does not take it either
        }
      };
      return paletteOf(read, read("--surface") ?? read("--paper")) === null;
    });
    expect(refused).toEqual([]);
  });

  it("puts readable text on a task's filled application badge", () => {
    expect(worst(writeBadges(looksVars(look, ANY_HUE), look))).toEqual([]);
  });

  it("writes the names and signs in a program's hue readable on the dark grounds, whatever the hue", () => {
    const inks = [".chat-origin-app", ".open-chats-app"].map((sel) => [sel, decls("styles.css", sel).color!] as const);
    const pairs = ALL_HUES.flatMap((hue) => {
      const vars = { ...looksVars(look, ANY_HUE), "--pg-hue": String(hue) };
      return inks.flatMap(([sel, ink]) =>
        ["--surface", "--bg", "--track"].map((ground) => ({
          what: `${sel} hue ${hue} on ${ground}`,
          fg: colour(ink, vars),
          bg: colour(`var(${ground})`, vars),
        })),
      );
    });
    expect(worst(pairs)).toEqual([]);
  });

  it("shows every application tag readable on the surface and the ground", () => {
    const pairs = HUES.flatMap((hue) => {
      const vars = looksVars(look, hue);
      return APPS.flatMap((app) =>
        ["--surface", "--bg"].map((ground) => ({
          what: `${app} on ${ground} hue ${hue}`,
          fg: colour(`var(--app-${app})`, vars),
          bg: colour(`var(${ground})`, vars),
        })),
      );
    });
    expect(worst(pairs)).toEqual([]);
  });
});

/** A task that may propose changes wears its application's colour as a fill (`AppBadge`). */
function writeBadges(vars: Vars, what: string) {
  const d = decls("styles.css", ".app-badge.is-write");
  return APPS.map((app) => ({
    what: `${app} write badge ${what}`,
    fg: colour(d.color!, vars),
    bg: colour(d.background!, { ...vars, "--app-color": `var(--app-${app})` }),
  }));
}

describe("the status badges", () => {
  it("are found by their fill, the unread count among them", () => {
    expect(BADGES.map((b) => b.name)).toEqual(
      expect.arrayContaining([".badge-available", ".badge-degraded", ".badge-offline", ".badge-busy_gaming", ".nav-badge"]),
    );
  });

  it("give every state of an issue fix a colour of its card (P4 finding 2: white on paper before)", () => {
    for (const state of ["draft", "applying", "testing", "passed", "failed", "queued", "live", "rolled_back", "refused", "discarded", "waiting"]) {
      expect(TRUSTED_CSS, state).toMatch(new RegExp(`\\.trusted \\.fix-${state}[,\\s]`));
    }
  });

  it("are not faded by an offline machine's row", () => {
    // opacity fades the "Offline" badge's fill and text together: 3.3:1 at 0.75 in the dark looks
    expect(decls("styles.css", ".state-offline").opacity).toBeUndefined();
  });
});

describe("the application tags", () => {
  it("are at least 12 px and take the button's text in the chosen filter", () => {
    const size = decls("inbox/inbox.css", ".app-tag")["font-size"]!;
    const root = parseFloat(decls("styles.css", ":root")["font-size"]!);
    expect(parseFloat(size) * (size.endsWith("rem") ? root : 1)).toBeGreaterThanOrEqual(MIN_TAG_PX);
    expect(decls("inbox/inbox.css", ".inbox-tabs button.primary .app-tag")["--app-color"]).toBe("currentColor");
  });
});

describe("the control room's taskbar", () => {
  it("keeps the legend of a closed program readable on its dark key", () => {
    const vars = looksVars("leitstand", ANY_HUE);
    const key = decls("desktop/leitstand.css", ".dt-look-leitstand .dt-task");
    const minimised = decls("desktop/leitstand.css", ".dt-look-leitstand .dt-task.dt-min");
    const bg = colour(key.background!, vars);
    expect(ratio(colour(key.color!, vars), bg)).toBeGreaterThanOrEqual(MIN);
    expect(ratio(colour(minimised.color!, vars), bg)).toBeGreaterThanOrEqual(MIN);
  });
});

/** The rules that give a slip its paper: `.dt-look-schreibtisch .dt-program[data-paper="legal"]`. */
const PAPER_RULE = '.dt-look-schreibtisch .dt-program[data-paper="';
/** The opaque colours in a paper's background: matches "#efe398", not "rgba(60, 100, 160, 0.2)". */
const PAPER_HEX = /#[0-9a-f]{6}\b/gi;

describe("the desk's paper", () => {
  const sheet = "desktop/schreibtisch.css";
  const slip = decls(sheet, ".dt-look-schreibtisch .dt-program");
  /** Every paper a slip can be: the default one and each `data-paper` (both stripes of green-bar). */
  const papers: [string, RGB][] = [
    ["default", colour(slip["--paper"]!, {})],
    ...SHEETS[sheet]!.filter((r) => r.selector.startsWith(PAPER_RULE) && r.decls.background).flatMap((r) =>
      [...r.decls.background!.matchAll(PAPER_HEX)].map(
        (m) => [`${r.selector.slice(PAPER_RULE.length).split('"')[0]} ${m[0]}`, colour(m[0], {})] as [string, RGB],
      ),
    ),
  ];
  const vars = { ...looksVars("schreibtisch", ANY_HUE), ...slip };

  it("knows every paper", () => {
    expect(papers.map(([name]) => name.split(" ")[0])).toEqual(
      expect.arrayContaining(["default", "legal", "plain", "card", "ledger", "carbon", "green"]),
    );
  });

  it("puts readable text on every status badge", () => {
    const pairs = BADGES.map((b) => ({ what: b.name, fg: colour(b.text, vars), bg: colour(b.fill, vars) }));
    expect(worst(pairs)).toEqual([]);
  });

  it("writes the application tags in inks readable on every paper", () => {
    const pairs = papers.flatMap(([name, paper]) =>
      APPS.map((app) => ({ what: `${app} on ${name}`, fg: colour(`var(--app-${app})`, vars), bg: paper })),
    );
    expect(worst(pairs)).toEqual([]);
  });

  it("puts readable text on a task's filled application badge", () => {
    expect(worst(writeBadges(vars, "on paper"))).toEqual([]);
  });

  it("writes the link in a chat window's bar in the look's ink, readable on every paper", () => {
    const link = colour(decls(sheet, ".dt-look-schreibtisch .dt-program .chat-window[data-app] .talk-head-actions .linklike").color!, vars);
    const pairs = papers.map(([name, paper]) => ({ what: `link on ${name}`, fg: link, bg: paper }));
    expect(worst(pairs)).toEqual([]);
  });

  it("writes the grey lettering (rail labels, table headings) readable on every paper", () => {
    const muted = colour("var(--muted)", vars);
    expect(worst(papers.map(([name, paper]) => ({ what: `muted on ${name}`, fg: muted, bg: paper })))).toEqual([]);
  });

  it("writes an application's name in its hue as an ink readable on every paper, whatever the hue", () => {
    const name = decls(
      sheet,
      ".dt-look-schreibtisch .dt-program .open-chats-app, .dt-look-schreibtisch .dt-program .chat-origin-app",
    );
    const pairs = ALL_HUES.flatMap((hue) =>
      papers.map(([paper, bg]) => ({
        what: `hue ${hue} on ${paper}`,
        fg: colour(name.color!, { ...vars, "--pg-hue": String(hue) }),
        bg,
      })),
    );
    expect(worst(pairs)).toEqual([]);
  });
});

describe("Terminal Nest", () => {
  const rules = parseCss(resolveTheme("terminal-nest").css ?? "");
  const rule = (selector: string) => {
    const found = rules.filter((r) => r.selector === selector && r.within === "");
    expect(found.length, selector).toBeGreaterThan(0);
    return Object.assign({}, ...found.map((r) => r.decls)) as Record<string, string>;
  };

  it("puts readable text on the filled title line and taskbar entry of the program in front, whatever the hues", () => {
    // the fill is the program's hue (any hue: programHue hashes unknown keys), the text follows the person's hue
    const pairs = [".dt-focused .dt-titlebar", ".dt-task.dt-front, .dt-task.dt-front .dt-icon"].flatMap((selector) => {
      const d = rule(selector);
      return HUES.flatMap((hue) => {
        const vars = looksVars("terminal", hue);
        return ALL_HUES.map((pg) => ({
          what: `${selector} program hue ${pg} hue ${hue}`,
          fg: colour(d.color!, vars),
          bg: colour(d.background!, { ...vars, "--pg-hue": String(pg) }),
        }));
      });
    });
    expect(worst(pairs)).toEqual([]);
  });
});

describe("ASCII", () => {
  it("keeps its text readable on its grounds and its inverse titles, whatever the hue", () => {
    // the sheet's bare declarations at its top are its variables
    const css = resolveTheme("ascii").css ?? "";
    const own: Vars = Object.fromEntries(
      [...css.slice(0, css.indexOf("font-family")).matchAll(/(--[a-z-]+): ([^;]+);/g)].map((m) => [m[1]!, m[2]!]),
    );
    const pairs = HUES.flatMap((hue) => {
      const vars: Vars = { ...looksVars("terminal", hue), ...own };
      const on = (fg: string, bg: string) => ({ what: `${fg} on ${bg} hue ${hue}`, fg: colour(`var(${fg})`, vars), bg: colour(`var(${bg})`, vars) });
      return [
        ...["--text", "--muted", "--accent"].flatMap((fg) => ["--bg", "--surface"].map((bg) => on(fg, bg))),
        on("--text", "--track"),
        on("--accent-text", "--accent"),
      ];
    });
    expect(worst(pairs)).toEqual([]);
  });
});

/** The system's palette outside the looks: the light `:root` and its dark twin under the media query. */
const DARK_SCHEME = "@media (prefers-color-scheme: dark)";

describe("the system palette outside the looks", () => {
  const light = decls("styles.css", ":root");
  const darkRules = SHEETS["styles.css"]!.filter((r) => r.selector === ":root" && r.within === DARK_SCHEME);
  const dark: Vars = { ...light, ...Object.assign({}, ...darkRules.map((r) => r.decls)) };

  it("writes error text readable on the dark ground and surface (#69)", () => {
    const pairs = ["--bg", "--surface"].map((ground) => ({
      what: `--bad on ${ground}`,
      fg: colour("var(--bad)", dark),
      bg: colour(`var(${ground})`, dark),
    }));
    expect(darkRules.length).toBeGreaterThan(0);
    expect(worst(pairs)).toEqual([]);
  });

  it("colours the bare .bad alerts like .error (P4 finding 8)", () => {
    const rule = SHEETS["styles.css"]!.find((r) => r.within === "" && r.selector.split(", ").includes(".bad"));
    expect(rule?.decls.color).toBe("var(--bad)");
  });

  it("keeps the light theme's error red", () => {
    expect(light["--bad"]).toBe("#c53030");
  });
});

/** Code in an answer (#816): inline code and code blocks take a tint of the text around them, so
 *  they stay readable on every ground an answer stands on, the figure's fixed light paper included
 *  (the look's dark --track under the paper's dark text was unreadable). */
const TINT = /^color-mix\(in srgb, currentColor (\d+)%, transparent\)$/;

/** A highlight.js ink for both colour schemes: matches "light-dark(#9c249a, #d68cf0)", not "#9c249a". */
const LIGHT_DARK = /^light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)$/i;

interface Ground {
  what: string;
  /** The `color-scheme` in force there, which picks the half of a `light-dark()` ink. */
  scheme: string | undefined;
  fg: RGB;
  bg: RGB;
}

describe("code in an answer", () => {
  const tintOf = (selector: string): number => {
    const d = decls("styles.css", selector);
    expect(d.color, `${selector} color`).toBe("inherit");
    const m = TINT.exec(d.background ?? "");
    expect(m, `${selector} background ${d.background}`).not.toBeNull();
    return Number(m![1]) / PERCENT;
  };
  const mix = (fg: RGB, bg: RGB, share: number): RGB => fg.map((c, i) => Math.round(c * share + bg[i]! * (1 - share))) as RGB;
  /** Text and ground of every place an answer is written: the looks at every hue, the desk's papers,
   *  the system palette, and the figure's light papers (clipper.css). */
  const grounds = (): Ground[] => {
    const root = decls("desktop/desktop.css", ".dt-root");
    const looks = (["terminal", "leitstand"] as const).flatMap((look) =>
      HUES.flatMap((hue) => {
        const vars = looksVars(look, hue);
        return ["--surface", "--bg"].map((g) => ({
          what: `${look} hue ${hue} on ${g}`,
          scheme: root["color-scheme"],
          fg: colour("var(--text)", vars),
          bg: colour(`var(${g})`, vars),
        }));
      }),
    );
    const sheet = "desktop/schreibtisch.css";
    const slip = decls(sheet, ".dt-look-schreibtisch .dt-program");
    const vars = { ...looksVars("schreibtisch", ANY_HUE), ...slip };
    const papers = [
      colour(slip["--paper"]!, {}),
      ...SHEETS[sheet]!.filter((r) => r.selector.startsWith(PAPER_RULE) && r.decls.background).flatMap((r) =>
        [...r.decls.background!.matchAll(PAPER_HEX)].map((m) => colour(m[0], {})),
      ),
    ].map((bg, i) => ({ what: `desk paper ${i}`, scheme: slip["color-scheme"], fg: colour("var(--text)", vars), bg }));
    const light = decls("styles.css", ":root");
    const dark: Vars = {
      ...light,
      ...Object.assign({}, ...SHEETS["styles.css"]!.filter((r) => r.selector === ":root" && r.within === DARK_SCHEME).map((r) => r.decls)),
    };
    const system = Object.entries({ light, dark }).flatMap(([name, v]) =>
      ["--surface", "--bg"].map((g) => ({ what: `system ${name} on ${g}`, scheme: v["color-scheme"], fg: colour("var(--text)", v), bg: colour(`var(${g})`, v) })),
    );
    const clipper = parseCss(readFileSync("src/persona/clipper.css", "utf8"));
    const figure = [".clipper-comic", ".clipper-pixel-line.is-clipper"].map((selector) => {
      const d = Object.assign({}, ...clipper.filter((r) => r.selector === selector && r.within === "").map((r) => r.decls));
      return { what: `figure ${selector}`, scheme: d["color-scheme"], fg: colour(d.color, {}), bg: colour(d.background, {}) };
    });
    return [...looks, ...papers, ...system, ...figure];
  };

  it("keeps inline code and code blocks readable on every ground an answer stands on (#816)", () => {
    const all = grounds();
    expect(all.length).toBeGreaterThan(HUES.length * 4);
    const pairs = [".markdown code", ".code-block pre"].flatMap((selector) => {
      const share = tintOf(selector);
      return all.map((g) => ({ what: `${selector} ${g.what}`, fg: g.fg, bg: mix(g.fg, g.bg, share) }));
    });
    expect(worst(pairs)).toEqual([]);
  });

  it("gives highlighted code the inks of its ground's colour scheme, not the system's (#816)", () => {
    // The desk's papers are left out: their darkest papers need darker inks than the others (open).
    const all = grounds().filter((g) => !g.what.startsWith("desk paper"));
    const schemes = new Set(all.map((g) => g.scheme));
    expect([...schemes].sort()).toEqual(["dark", "light"]);
    const share = tintOf(".code-block pre");
    const inks = SHEETS["styles.css"]!.filter((r) => r.selector.startsWith(".hljs-") && r.decls.color);
    expect(inks.filter((r) => r.within !== ""), "inks inside an at-rule").toEqual([]);
    const pairs = inks.flatMap((r) => {
      const ground = (g: Ground) => mix(g.fg, g.bg, share);
      const comment = TINT.exec(r.decls.color!);
      if (comment) return all.map((g) => ({ what: `${r.selector} ${g.what}`, fg: mix(g.fg, ground(g), Number(comment[1]) / PERCENT), bg: ground(g) }));
      const m = LIGHT_DARK.exec(r.decls.color!);
      expect(m, `${r.selector} color ${r.decls.color}`).not.toBeNull();
      return all.map((g) => ({ what: `${r.selector} ${g.what}`, fg: colour(g.scheme === "light" ? m![1]! : m![2]!, {}), bg: ground(g) }));
    });
    expect(pairs.length).toBeGreaterThan(all.length * 5);
    expect(worst(pairs)).toEqual([]);
  });
});

/** Two colours in one: matches "color-mix(in srgb, var(--muted) 80%, transparent)", not a mix without a share. */
const MIX = /^color-mix\(in srgb, (.+) ([\d.]+)%, (\w+)\)$/;

/** Every ground a page's text stands on: the looks at every hue, and each of the desk's papers. */
function pageGrounds(): { what: string; vars: Vars; bg: RGB }[] {
  const looks = (["terminal", "leitstand"] as const).flatMap((look) =>
    HUES.flatMap((hue) => {
      const vars = looksVars(look, hue);
      return ["--bg", "--surface"].map((g) => ({ what: `${look} hue ${hue} ${g}`, vars, bg: colour(`var(${g})`, vars) }));
    }),
  );
  return [...looks, ...paperGrounds()];
}

function paperGrounds(): { what: string; vars: Vars; bg: RGB }[] {
  const sheet = "desktop/schreibtisch.css";
  const slip = decls(sheet, ".dt-look-schreibtisch .dt-program");
  const vars = { ...looksVars("schreibtisch", ANY_HUE), ...slip };
  const papers = SHEETS[sheet]!.filter((r) => r.selector.startsWith(PAPER_RULE) && r.decls.background).flatMap((r) =>
    [...r.decls.background!.matchAll(PAPER_HEX)].map((m) => ({ what: `${r.selector.slice(PAPER_RULE.length)} ${m[0]}`, vars, bg: colour(m[0], {}) })),
  );
  expect(papers.length).toBeGreaterThan(5);
  return papers;
}

const blend = (fg: RGB, bg: RGB, share: number): RGB => fg.map((c, i) => Math.round(c * share + bg[i]! * (1 - share))) as RGB;

/** A mix with "transparent" as it is painted on `bg`; `current` is the text colour around it. */
function painted(value: string, vars: Vars, bg: RGB, current: RGB): RGB {
  const m = MIX.exec(value);
  if (!m) return colour(value, vars);
  const first = m[1] === "currentColor" ? current : colour(m[1]!, vars);
  return blend(first, m[3] === "currentColor" ? current : bg, Number(m[2]) / PERCENT);
}

/** An icon and the edge of a control need less than text (WCAG 1.4.11). */
const MIN_PART = 3;

describe("the small parts of a page (contrast check of 2026-12-23)", () => {
  const styles = (selector: string) => decls("styles.css", selector);

  it("writes a badge without a fill of its own readable on every ground", () => {
    const badge = styles(".badge");
    const pairs = pageGrounds().map(({ what, vars, bg }) => {
      const fg = colour(badge.color!, vars);
      return { what, fg, bg: painted(badge.background!, vars, bg, fg) };
    });
    expect(worst(pairs)).toEqual([]);
  });

  it("keeps white text on the two fills that need it", () => {
    const vars = looksVars("terminal", ANY_HUE);
    const pairs = [".badge-yielded", ".badge-paused"].map((sel) => ({ what: sel, fg: colour(styles(sel).color!, vars), bg: colour(styles(sel).background!, vars) }));
    expect(worst(pairs)).toEqual([]);
  });

  it("writes hints, priorities, errors and good results in colours of the look, readable on every ground", () => {
    const rules = [
      ["styles.css", "::placeholder"],
      ["project/project.css", ".project-priority.p4, .project-priority.p5"],
      ["project/project.css", ".project-error"],
      ["project/project.css", ".project-ok"],
      ["project/project.css", ".project-due.is-overdue"],
      ["releases/releases.css", ".state-failed"],
      ["sheets/sheets.css", ".sheet-diff-chords h4, .sheet-diff-form h4"],
      ["sheets/sheets.css", ".sheet-diff-chord_detail h4, .sheet-diff-chord_position h4"],
      ["sheets/sheets.css", ".sheet-stage-hint"],
    ] as const;
    const pairs = rules.flatMap(([file, selector]) =>
      pageGrounds().map(({ what, vars, bg }) => ({ what: `${selector} ${what}`, fg: colour(decls(file, selector).color!, vars), bg })),
    );
    expect(worst(pairs)).toEqual([]);
    expect(styles("::placeholder").opacity).toBe("1"); // Firefox fades the hint otherwise
  });

  it("writes the names and chords of a sheet's parts readable on every paper", () => {
    const parts = SHEETS["sheets/sheets.css"]!.filter((r) => r.decls["--part"]);
    expect(parts.length).toBeGreaterThan(8);
    const CHORD = /^var\(--sheet-chord, (.+)\)$/;
    const TINT_OF_PART = 0.1;
    const inks = [".sheet-part-label", ".sheet-chord"].map((s) => decls("desktop/schreibtisch.css", `.dt-look-schreibtisch .dt-program ${s}`).color!);
    const pairs = parts.flatMap((p) =>
      paperGrounds()
        .filter(({ what }) => what.startsWith("plain")) // Sheets lies on the plain paper
        .flatMap(({ vars, bg }) =>
          inks.map((ink) => {
            const own = { ...vars, "--part": p.decls["--part"]! };
            const ground = blend(colour("var(--part)", own), bg, TINT_OF_PART);
            return { what: `${p.selector} ${ink}`, fg: painted(CHORD.exec(ink)?.[1] ?? ink, own, ground, colour("var(--text)", own)), bg: ground };
          }),
        ),
    );
    expect(pairs.length).toBeGreaterThan(parts.length);
    expect(worst(pairs)).toEqual([]);
  });

  it("shows the edge of a field and the faded buttons of the open chats at 3:1", () => {
    const edges = ['input:where(:not([type="checkbox"], [type="radio"]))', "select", "textarea", ".language-switch", '.theme-colour input[type="color"]'].map((s) => styles(s).border!.replace("1px solid ", ""));
    const faded = Number(styles(".open-chats .open-chats-act").opacity);
    const low = pageGrounds().flatMap(({ what, vars, bg }) => {
      const muted = colour("var(--muted)", vars);
      const parts = [...edges.map((e) => [`edge ${e}`, painted(e, vars, bg, muted)] as const), ["open chats", blend(muted, bg, faded)] as const];
      return parts.filter(([, fg]) => ratio(fg, bg) < MIN_PART).map(([name, fg]) => `${name} ${what} ${ratio(fg, bg).toFixed(2)}`);
    });
    expect(low).toEqual([]);
  });

  it("shows the line under the command palette's search field at 3:1", () => {
    const line = decls("desktop/desktop.css", ".dt-palette input")["border-bottom"]!.replace("1px solid ", "");
    const low = pageGrounds().filter(({ vars, bg }) => ratio(painted(line, vars, bg, bg), bg) < MIN_PART);
    expect(low.map((g) => g.what)).toEqual([]);
  });

  it("writes the hint of the figure's small box in the ink of its cream ground, not the look's grey", () => {
    const box = decls("persona/clipper.css", ".clipper-mini-ask textarea");
    const [ink, ground] = [colour(box.color!, {}), colour(box.background!, {})];
    const hint = decls("persona/clipper.css", ".clipper-mini-ask textarea::placeholder").color!;
    expect(ratio(painted(hint, {}, ground, ink), ground)).toBeGreaterThanOrEqual(MIN);
  });

  it("writes the chords of a changed line in the text's ink, readable on its red and green", () => {
    const marks = [".sheet-change del", ".sheet-change ins"].map((s) => decls("sheets/sheets.css", s).background!);
    const pairs = pageGrounds().flatMap(({ what, vars, bg }) =>
      marks.map((m) => ({ what: `${m} ${what}`, fg: colour("var(--text)", vars), bg: painted(m, vars, bg, bg) })),
    );
    expect(worst(pairs)).toEqual([]);
    expect(decls("sheets/sheets.css", ".sheet-change del, .sheet-change ins")["--sheet-chord"]).toBe("currentColor");
  });

  it("does not fade the kind of a node, which is grey already", () => {
    expect(styles(".kind-badge").opacity).toBeUndefined();
  });

  it("keeps the sign of a hovered title bar button readable in Terminal Nest", () => {
    const hover = parseCss(resolveTheme("terminal-nest").css ?? "").find((r) => r.selector === ".dt-titlebar-buttons button:hover")!.decls;
    const pairs = HUES.map((hue) => {
      const vars = looksVars("terminal", hue);
      return { what: `hue ${hue}`, fg: colour(hover.color!, vars), bg: colour(hover.background!, vars) };
    });
    expect(worst(pairs)).toEqual([]);
  });

  it("leaves the headings on a report's white paper in the paper's ink (control room)", () => {
    document.body.innerHTML = '<div class="dt-look-leitstand"><div class="ws-page"><h1 id="page"></h1><div class="report-paper"><h1 id="paper"></h1></div></div></div>';
    const cyan = SHEETS["desktop/leitstand.css"]!.filter((r) => r.selector.includes(".ws-page h1") && r.decls.color);
    expect(cyan).toHaveLength(1);
    expect(document.getElementById("page")!.matches(cyan[0]!.selector)).toBe(true);
    expect(document.getElementById("paper")!.matches(cyan[0]!.selector)).toBe(false);
    document.body.innerHTML = "";
  });
});
