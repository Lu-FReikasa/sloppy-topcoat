// The measurements of browser.audit (E6-02), written as ONE self-contained function: Playwright
// serialises it and runs it inside the page, so it must not use anything from this module. The unit
// tests (audit-page.test.ts) run the same function in jsdom with a stubbed layout.
//
// It returns violations only, each with a selector and the numbers that make it one. Nothing here
// returns a DOM or a picture.

/**
 * @param {{checks: string[], opts: {minTarget: number, minFont: number, minContrast: number, maxPerCheck: number}}} arg
 *   checks: which checks to run (see CHECKS in audit.mjs). One argument, because that is what
 *   page.evaluate passes.
 */
export function auditInPage({ checks, opts }) {
  const { minTarget, minFont, minContrast, maxPerCheck } = opts;
  const out = [];
  const counts = {};
  const add = (check, el, data) => {
    counts[check] = (counts[check] ?? 0) + 1;
    if (counts[check] <= maxPerCheck) out.push({ check, selector: selectorOf(el), ...data });
  };

  function selectorOf(el) {
    if (!el || !el.tagName) return "";
    const parts = [];
    let node = el;
    for (let depth = 0; node && node.nodeType === 1 && depth < 3; depth++) {
      let part = node.tagName.toLowerCase();
      if (node.id) {
        parts.unshift(`${part}#${node.id}`);
        break;
      }
      const cls = typeof node.className === "string" ? node.className.trim().split(/\s+/).filter(Boolean) : [];
      if (cls.length) part += "." + cls.slice(0, 2).join(".");
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(" > ");
  }

  const round = (n) => Math.round(n * 100) / 100;
  // the content of a closed fold (<details> without open) is not on the page, only its summary is;
  // browsers still give it a box
  const inClosedFold = (el) => {
    for (let d = el.parentElement?.closest("details:not([open])"); d; d = d.parentElement?.closest("details:not([open])")) {
      const summary = [...d.children].find((c) => c.tagName === "SUMMARY");
      if (!summary || !summary.contains(el)) return true;
    }
    return false;
  };
  const visible = (el) => {
    if (inClosedFold(el)) return false;
    const s = getComputedStyle(el);
    if (s.display === "none" || s.visibility === "hidden" || Number(s.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  // the boxes around an element that cut it, from the inside out, per axis: "cut" (what is outside is
  // gone) or "scroll" (it can be scrolled into view)
  const cutters = new Map();
  const cuttersOf = (el) => {
    if (cutters.has(el)) return cutters.get(el);
    const found = [];
    const how = (overflow) => (/(auto|scroll)/.test(overflow) ? "scroll" : /(hidden|clip)/.test(overflow) ? "cut" : "");
    let position = getComputedStyle(el).position;
    for (let n = el.parentElement; n && n !== document.body && position !== "fixed"; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (/^(inline|contents)$/.test(s.display)) continue; // overflow does nothing on these
      // a box that is not positioned does not cut what is placed out of the flow inside it
      if (position === "absolute" && s.position === "static") continue;
      const [x, y] = [how(s.overflowX), how(s.overflowY)];
      if (x || y) found.push({ node: n, x, y, box: n.getBoundingClientRect() });
      position = s.position;
    }
    cutters.set(el, found);
    return found;
  };
  // text for a screen reader alone (the "sr-only" pattern): a box of one pixel, cut on purpose
  const srOnly = (el) => {
    const pixel = (r) => r.width <= 1 && r.height <= 1;
    if (pixel(el.getBoundingClientRect()) && /(hidden|clip)/.test(getComputedStyle(el).overflowX)) return true;
    return cuttersOf(el).some((c) => c.x && c.y && pixel(c.box));
  };
  // the part of an element that can meet `other`: what a box around it cuts off or has scrolled away
  // is not there. A scrolling box that holds both does not count: it moves them together, so two
  // controls on each other below its fold are a fault, although neither is in view now
  const meetingBox = (el, other) => {
    let { left, top, right, bottom } = el.getBoundingClientRect();
    let [x, y] = [true, true];
    for (const c of cuttersOf(el)) {
      const both = c.node.contains(other);
      if (both && c.x === "scroll") x = false;
      if (both && c.y === "scroll") y = false;
      if (x && c.x) [left, right] = [Math.max(left, c.box.left), Math.min(right, c.box.right)];
      if (y && c.y) [top, bottom] = [Math.max(top, c.box.top), Math.min(bottom, c.box.bottom)];
    }
    return { left, top, right, bottom };
  };
  // What lies over the page on purpose. A z-index alone does not say so (a button with one can lie on
  // its neighbour by mistake, a fixed bar can hide the last button of a page), so the layer must also
  // be something that was opened, fill the whole view, or be a window beside the other one's window.
  const zLayer = (n) => {
    const s = getComputedStyle(n);
    return /(absolute|fixed)/.test(s.position) && /^\d+$/.test(s.zIndex);
  };
  const painted = (n) => {
    const s = getComputedStyle(n);
    return !/^(|transparent|rgba\(.*, 0\))$/.test(s.backgroundColor) || !/^(|none)$/.test(s.backgroundImage);
  };
  const opened = (n) =>
    /^(menu|listbox|dialog|alertdialog|tooltip)$/.test(n.getAttribute("role") ?? "") ||
    n.tagName === "DIALOG" ||
    n.hasAttribute("popover") ||
    n.previousElementSibling?.getAttribute("aria-expanded") === "true" ||
    (n.tagName !== "SUMMARY" && !!n.parentElement?.matches("details[open]"));
  const fillsView = (n) => {
    const r = n.getBoundingClientRect();
    return r.left <= 0 && r.top <= 0 && r.right >= window.innerWidth && r.bottom >= window.innerHeight;
  };
  const layered = (a, b) => {
    let isLayer = false;
    let isOpened = false;
    for (let n = a; n && n !== document.body && !n.contains(b); n = n.parentElement) {
      isOpened ||= opened(n);
      if (zLayer(n)) {
        isLayer = true;
        if (n !== a && painted(n)) {
          if (fillsView(n)) return true;
          const beside = [...n.parentElement.children].find((m) => m.contains(b));
          if (beside && beside !== b && zLayer(beside) && painted(beside)) return true;
        }
      }
      if (isLayer && isOpened) return true;
    }
    return false;
  };
  const INTERACTIVE = 'a[href], button, input:not([type="hidden"]), select, textarea, summary, [role="button"], [role="link"], [role="tab"], [role="menuitem"], [tabindex]:not([tabindex="-1"])';
  const interactive = () =>
    [...document.querySelectorAll(INTERACTIVE)].filter((el) => !el.disabled && visible(el));
  const hasText = (el) => [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 0);

  const run = new Set(checks);

  if (run.has("page_scroll")) {
    const root = document.documentElement;
    const over = root.scrollWidth - window.innerWidth;
    if (over > 1) add("page_scroll", root, { overflow_x: over, viewport: window.innerWidth });
  }

  if (run.has("inner_scroll")) {
    const intended = (el) =>
      !!el.closest("[data-scroll]") ||
      ["log", "list", "listbox", "grid", "tree", "textbox", "feed"].includes(el.getAttribute("role") ?? "") ||
      ["TEXTAREA", "PRE", "CODE", "SELECT", "TABLE"].includes(el.tagName) ||
      el === document.body ||
      el === document.documentElement;
    for (const el of document.querySelectorAll("*")) {
      const s = getComputedStyle(el);
      const scrollsY = /(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
      const scrollsX = /(auto|scroll)/.test(s.overflowX) && el.scrollWidth > el.clientWidth + 1;
      if ((scrollsY || scrollsX) && !intended(el) && visible(el)) {
        add("inner_scroll", el, {
          scroll_height: el.scrollHeight,
          client_height: el.clientHeight,
          scroll_width: el.scrollWidth,
          client_width: el.clientWidth,
        });
      }
    }
  }

  if (run.has("clipped_text")) {
    for (const el of document.querySelectorAll("*")) {
      if (!hasText(el) || !visible(el) || srOnly(el)) continue;
      const s = getComputedStyle(el);
      const clips = /(hidden|clip)/.test(s.overflowX) || /(hidden|clip)/.test(s.overflowY);
      if (!clips || s.textOverflow === "ellipsis") continue; // an ellipsis is a decision, not an accident
      if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) {
        add("clipped_text", el, {
          scroll_width: el.scrollWidth,
          client_width: el.clientWidth,
          scroll_height: el.scrollHeight,
          client_height: el.clientHeight,
        });
      }
    }
  }

  if (run.has("target_size") || run.has("overlap")) {
    const items = interactive();
    if (run.has("target_size")) {
      // a checkbox or a radio is hit through its labels too: it passes when one of them (or the box
      // itself) is large enough; otherwise the largest of them is reported
      const big = (r) => r.width >= minTarget && r.height >= minTarget;
      const targetBox = (el) => {
        const boxes = [el, ...(["checkbox", "radio"].includes(el.type) ? [...(el.labels ?? [])] : [])].map((x) => x.getBoundingClientRect());
        return boxes.find(big) ?? boxes.reduce((a, b) => (b.width * b.height > a.width * a.height ? b : a));
      };
      // a link inside a sentence may keep the height of the line (WCAG 2.5.8, "inline")
      const inSentence = (el) => el.tagName === "A" && !!el.parentElement && hasText(el.parentElement);
      for (const el of items) {
        if (inSentence(el) || srOnly(el)) continue;
        const r = targetBox(el);
        if (!big(r)) {
          add("target_size", el, { width: round(r.width), height: round(r.height), min: minTarget });
        }
      }
    }
    if (run.has("overlap")) {
      const list = items.filter((el) => !srOnly(el)).slice(0, 300);
      const boxes = new Map(list.map((el) => [el, el.getBoundingClientRect()]));
      const common = (ra, rb) => [
        Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left),
        Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top),
      ];
      for (let i = 0; i < list.length; i++) {
        for (let j = i + 1; j < list.length; j++) {
          const a = list[i];
          const b = list[j];
          if (a.contains(b) || b.contains(a)) continue;
          if (common(boxes.get(a), boxes.get(b)).some((n) => n <= 2)) continue;
          const [w, h] = common(meetingBox(a, b), meetingBox(b, a));
          if (w > 2 && h > 2 && !layered(a, b) && !layered(b, a)) add("overlap", a, { with: selectorOf(b), overlap_width: round(w), overlap_height: round(h) });
        }
      }
    }
  }

  if (run.has("font_size")) {
    for (const el of document.querySelectorAll("body *")) {
      if (!hasText(el) || !visible(el) || srOnly(el)) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (size < minFont) add("font_size", el, { font_size: round(size), min: minFont });
    }
  }

  if (run.has("contrast")) {
    const parse = (c) => {
      const m = /rgba?\(([^)]+)\)/.exec(c);
      if (!m) return null;
      const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
      return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
    };
    const over = (top, under) => ({
      r: top.r * top.a + under.r * (1 - top.a),
      g: top.g * top.a + under.g * (1 - top.a),
      b: top.b * top.a + under.b * (1 - top.a),
      a: 1,
    });
    const lum = ({ r, g, b }) => {
      const f = (v) => {
        const c = v / 255;
        return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
    };
    const background = (el) => {
      const layers = [];
      for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
        const c = parse(getComputedStyle(n).backgroundColor);
        if (c && c.a > 0) layers.push(c);
        if (c && c.a >= 1) break;
      }
      let base = { r: 255, g: 255, b: 255, a: 1 }; // the canvas
      for (const layer of layers.reverse()) base = over(layer, base);
      return base;
    };
    for (const el of document.querySelectorAll("body *")) {
      if (!hasText(el) || !visible(el) || srOnly(el)) continue;
      const s = getComputedStyle(el);
      const fg = parse(s.color);
      if (!fg) continue;
      const bg = background(el);
      const text = over(fg, bg);
      const l1 = lum(text);
      const l2 = lum(bg);
      const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
      const size = parseFloat(s.fontSize);
      const large = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700);
      const need = large ? Math.min(minContrast, 3) : minContrast;
      if (ratio < need) add("contrast", el, { ratio: round(ratio), need, font_size: round(size) });
    }
  }

  if (run.has("focus")) {
    const items = interactive();
    for (const el of items) {
      if (Number(el.getAttribute("tabindex")) > 0) add("focus", el, { problem: "positive tabindex changes the focus order" });
    }
    const before = (el) => {
      const s = getComputedStyle(el);
      return `${s.outlineStyle}|${s.outlineWidth}|${s.outlineColor}|${s.boxShadow}|${s.borderColor}|${s.backgroundColor}`;
    };
    const active = document.activeElement;
    for (const el of items.slice(0, 120)) {
      const rest = before(el);
      el.focus({ preventScroll: true });
      const s = getComputedStyle(el);
      const focused = before(el);
      const outline = s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0;
      if (document.activeElement === el && !outline && focused === rest) {
        add("focus", el, { problem: "no visible focus indication" });
      }
    }
    if (active && active.focus) active.focus({ preventScroll: true });
  }

  return { violations: out, counts };
}
