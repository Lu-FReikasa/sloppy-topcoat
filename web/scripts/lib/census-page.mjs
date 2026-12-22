// What the GUI census measures in a page (gui-census.mjs). `censusInPage` runs inside the page, so it
// uses nothing from this module's scope. Unlike browser.audit (audit-page.mjs), which looks at the
// whole document, it looks at one view and counts only what a person can see of it: an element that
// is scrolled out of its container neither overlaps nor fills anything.

/**
 * @param {{scope: string, perKind: number}} arg scope: selector of the view, "body" for the shell
 * @returns {{texts: {text: string, at: string}[], findings: {kind: string, at: string, what: string}[],
 *   more: Record<string, number>, empty: number, disabled: number}}
 */
export function censusInPage({ scope, perKind }) {
  const root = [...document.querySelectorAll(scope)].filter((el) => el.getClientRects().length).pop();
  if (!root) return null;
  const findings = [];
  const counts = {};
  const add = (kind, el, what) => {
    counts[kind] = (counts[kind] ?? 0) + 1;
    if (counts[kind] <= perKind) findings.push({ kind, at: nameOf(el), what });
  };
  const nameOf = (el) => {
    const cls = typeof el.className === "string" ? el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
    const own = [el.tagName.toLowerCase(), ...cls].join(".");
    if (cls.length || !el.parentElement || el === root) return own;
    return `${nameOf(el.parentElement)} > ${own}`;
  };
  const words = (el) =>
    (el.getAttribute("aria-label") || el.labels?.[0]?.firstChild?.textContent || el.getAttribute("placeholder") || el.innerText || "")
      .replace(/\s+/g, " ").trim().slice(0, 60);
  const cut = (a, b) => ({
    left: Math.max(a.left, b.left), top: Math.max(a.top, b.top),
    right: Math.min(a.right, b.right), bottom: Math.min(a.bottom, b.bottom),
  });

  // the part of the window through which an element's content is seen
  const ports = new Map();
  const port = (el) => {
    if (!el) return { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
    if (!ports.has(el)) {
      const s = getComputedStyle(el);
      const outer = port(s.position === "fixed" ? null : el.parentElement);
      ports.set(el, s.overflowX === "visible" && s.overflowY === "visible" ? outer : cut(outer, el.getBoundingClientRect()));
    }
    return ports.get(el);
  };
  // a text for screen readers only is clipped away on purpose
  const spoken = (el) => {
    const s = getComputedStyle(el);
    return (el.offsetWidth <= 1 && el.offsetHeight <= 1) || (s.position === "absolute" && (s.clip !== "auto" || s.clipPath !== "none"));
  };
  const shown = (el) => {
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || spoken(el)) return null;
    const r = cut(el.getBoundingClientRect(), port(getComputedStyle(el).position === "fixed" ? null : el.parentElement));
    return r.right - r.left > 1 && r.bottom - r.top > 1 ? r : null;
  };

  const all = [root, ...root.querySelectorAll("*")].filter((el) => el.checkVisibility({ visibilityProperty: true }));
  const ownText = (el) => [...el.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
  const VERBATIM = "pre, code, textarea, kbd, script, style";

  // --- text, and text that is cut ---
  const texts = [];
  for (const el of all) {
    if (el.closest(VERBATIM)) continue;
    for (const n of ownText(el)) texts.push({ text: n.textContent.replace(/\s+/g, " ").trim(), at: nameOf(el) });
    for (const a of ["placeholder", "title", "aria-label"])
      if (el.getAttribute(a)?.trim()) texts.push({ text: el.getAttribute(a).replace(/\s+/g, " ").trim(), at: `${nameOf(el)} [${a}]` });
    const s = getComputedStyle(el);
    const hides = (v) => v === "hidden" || v === "clip";
    // an inline element has no box of its own to cut anything
    if (!ownText(el).length || !el.clientWidth || spoken(el)) continue;
    const wide = hides(s.overflowX) && el.scrollWidth > el.clientWidth + 1;
    const high = hides(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
    if (!wide && !high) continue;
    const marked = s.textOverflow === "ellipsis" || s.webkitLineClamp !== "none";
    // shortened with "…" is a decision as long as the whole text can be had
    if (!marked) add("cut", el, `"${words(el)}" is cut off (${el.scrollWidth}x${el.scrollHeight} in ${el.clientWidth}x${el.clientHeight})`);
    else if (!el.closest("[title], [aria-label]")) add("shortened", el, `"${words(el)}" ends in … and no title holds the rest`);
  }

  // --- overflow ---
  if (document.documentElement.scrollWidth > innerWidth + 1)
    add("overflow", document.documentElement, `the page scrolls ${document.documentElement.scrollWidth - innerWidth} px sideways`);
  const scrolls = (el, axis) => {
    const s = getComputedStyle(el);
    return axis === "x"
      ? /auto|scroll/.test(s.overflowX) && el.scrollWidth > el.clientWidth + 1
      : /auto|scroll/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
  };
  for (const el of all) {
    if (el.closest(VERBATIM) || !shown(el)) continue;
    if (scrolls(el, "x")) add("overflow", el, `scrolls ${el.scrollWidth - el.clientWidth} px sideways`);
    if (scrolls(el, "y"))
      for (let p = el.parentElement; p; p = p.parentElement)
        if (scrolls(p, "y")) {
          add("overflow", el, `a scroll area inside another one (${nameOf(p)})`);
          break;
        }
  }

  // --- controls on top of each other ---
  const CONTROLS = "a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [role=menuitem]";
  const controls = all.filter((el) => el.matches(CONTROLS));
  // a link that breaks over two lines is two boxes, not the one around both
  const boxes = controls
    .filter((el) => shown(el))
    .flatMap((el) => [...el.getClientRects()].map((r) => [el, cut(r, port(el.parentElement))]));
  boxes.forEach(([a, ra], i) => {
    for (const [b, rb] of boxes.slice(i + 1)) {
      if (a.contains(b) || b.contains(a)) continue;
      const r = cut(ra, rb);
      if (r.right - r.left > 2 && r.bottom - r.top > 2) add("overlap", a, `"${words(a)}" and "${words(b)}" (${nameOf(b)}) lie on each other`);
    }
  });

  // --- the largest empty rectangle of the visible view, in cells of 24 px ---
  const CELL = 24;
  const area = cut(port(root), innerRect(root));
  function innerRect(el) {
    // the room the view has, not the height of its content: the nearest area that scrolls or clips
    for (let p = el; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.overflowY !== "visible" || p === document.body) return p.getBoundingClientRect();
    }
    return el.getBoundingClientRect();
  }
  const cols = Math.floor((area.right - area.left) / CELL);
  const rows = Math.floor((area.bottom - area.top) / CELL);
  let empty = 0;
  if (cols > 0 && rows > 0) {
    const full = Array.from({ length: rows }, () => new Uint8Array(cols));
    for (const el of all) {
      if (!ownText(el).length && !el.matches(`${CONTROLS}, img, svg, canvas, video, progress, meter`)) continue;
      const r = shown(el);
      if (!r) continue;
      const to = (v, max) => Math.min(max, Math.ceil(v / CELL));
      for (let y = Math.max(0, Math.floor((r.top - area.top) / CELL)); y < to(r.bottom - area.top, rows); y++)
        full[y].fill(1, Math.max(0, Math.floor((r.left - area.left) / CELL)), Math.max(0, to(r.right - area.left, cols)));
    }
    let best = { cells: 0, w: 0, h: 0 };
    const height = new Array(cols).fill(0);
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) height[x] = full[y][x] ? 0 : height[x] + 1;
      for (let x = 0; x < cols; x++)
        for (let h = height[x], to = x; to < cols && h > 0; to++) {
          h = Math.min(h, height[to]);
          if (h * (to - x + 1) > best.cells) best = { cells: h * (to - x + 1), w: to - x + 1, h };
        }
    }
    empty = Math.round((100 * best.cells) / (cols * rows));
    if (empty >= 75) add("empty", root, `${empty} % of the view is one empty area (${best.w * CELL}x${best.h * CELL} px)`);
  }

  // --- a page that did not come up ---
  for (const el of all) {
    if (el.matches(".ws-failed")) add("failed", el, el.innerText.replace(/\s+/g, " ").slice(0, 200));
    else if (ownText(el).length && /^((lade|loading)\b.{0,20}|.{0,40}\bgeladen ?)…$/i.test(words(el)) && shown(el)) add("failed", el, `"${words(el)}" stays`);
  }

  const more = Object.fromEntries(Object.entries(counts).filter(([, n]) => n > perKind).map(([k, n]) => [k, n - perKind]));
  return { texts, findings, more, empty, disabled: controls.filter((el) => el.disabled || el.getAttribute("aria-disabled") === "true").length };
}
