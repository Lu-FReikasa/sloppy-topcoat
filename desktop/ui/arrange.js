// "Arrange my windows" (#321): the client draws the tiles (rects in CSS pixels of this window);
// Windows draws the live thumbnails over each tile below its title. Keys and clicks go back to the
// client; this page decides nothing about windows itself.
"use strict";

const invoke = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);
const de = (navigator.language || "").toLowerCase().startsWith("de");
const T = de
  ? {
      covered: "Verdeckt: ein Chromium-Fenster zeigt seine Seite erst, wenn es vorne ist.",
      list: "Fenster",
      hint: "Pfeile wählen · Enter zoomt hinein · Rücktaste zoomt heraus · Esc ordnet die Fenster so an und endet",
    }
  : {
      covered: "Covered: a Chromium window shows its page only when it is in front.",
      list: "Windows",
      hint: "Arrows choose · Enter zooms in · Backspace zooms out · Esc places the windows like this and ends",
    };
document.documentElement.lang = de ? "de" : "en";
document.getElementById("hint").textContent = T.hint;
document.getElementById("nest").setAttribute("aria-label", T.list);

// tiles and strips in physical pixels, as Windows places the thumbnails
let tiles = [];
let strips = { titleStrip: 26, hintStrip: 28 };
let on = 0;

function draw() {
  // physical to CSS pixels by this page's own ratio (it follows the screen the window is on)
  const k = window.devicePixelRatio || 1;
  const css = (v) => v / k + "px";
  const root = document.documentElement.style;
  root.setProperty("--title", css(strips.titleStrip));
  root.setProperty("--hint", css(strips.hintStrip));
  const nest = document.getElementById("nest");
  nest.replaceChildren();
  tiles.forEach((t, i) => {
    const el = document.createElement("div");
    el.className = "tile" + (i === on ? " on" : "");
    Object.assign(el.style, { left: css(t.x), top: css(t.y), width: css(t.w), height: css(t.h) });
    el.setAttribute("role", "option");
    el.setAttribute("aria-selected", i === on ? "true" : "false");
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = t.title; // window titles are other programs' text: text only, never HTML
    el.append(title);
    if (t.covered) {
      const c = document.createElement("div");
      c.className = "covered";
      c.textContent = T.covered;
      el.append(c);
    }
    el.addEventListener("click", () => invoke("arrange_zoom", { hwnd: t.hwnd }));
    nest.append(el);
  });
  say();
}

// a screen reader hears the chosen window once, when the choice changes (the list itself is no live
// region: it is drawn anew on every key)
let said = null;
function say() {
  const t = tiles[on];
  // with its place (2/5): two windows of the same title still sound like two steps
  const text = t ? `${t.title} (${on + 1}/${tiles.length})${t.covered ? `. ${T.covered}` : ""}` : "";
  if (text === said) return;
  said = text;
  document.getElementById("said").textContent = text;
}

// called by the client: {tiles: [{hwnd, title, x, y, w, h, covered}], titleStrip, hintStrip, on: hwnd?},
// all sizes in physical pixels of the arranger's window
window.arrangeShow = (state) => {
  tiles = state.tiles || [];
  strips = { titleStrip: state.titleStrip ?? 26, hintStrip: state.hintStrip ?? 28 };
  on = Math.max(0, tiles.findIndex((t) => t.hwnd === state.on));
  // a new view from the client (opened again, zoomed in or out): the page stays loaded while the
  // arranger is hidden, so say the chosen window again even if it is the one said last time
  said = null;
  draw();
};

// the nearest tile that way: centre beyond, then the smaller gap across (as the nest's keys)
function next(dir) {
  const f = tiles[on];
  if (!f) return on;
  const horiz = dir === "ArrowLeft" || dir === "ArrowRight";
  const sign = dir === "ArrowRight" || dir === "ArrowDown" ? 1 : -1;
  const c = (t, h) => (h ? t.x + t.w / 2 : t.y + t.h / 2);
  let best = -1;
  let score = Infinity;
  tiles.forEach((t, i) => {
    if (i === on || (c(t, horiz) - c(f, horiz)) * sign <= 0) return;
    const s = Math.abs(c(t, !horiz) - c(f, !horiz)) * 4 + Math.abs(c(t, horiz) - c(f, horiz));
    if (s < score) [best, score] = [i, s];
  });
  return best < 0 ? on : best;
}

document.addEventListener("keydown", (e) => {
  if (e.key.startsWith("Arrow")) {
    on = next(e.key);
    draw();
  } else if (e.key === "Enter" && tiles[on]) {
    invoke("arrange_zoom", { hwnd: tiles[on].hwnd });
  } else if (e.key === "Backspace") {
    invoke("arrange_out");
  } else if (e.key === "Escape") {
    invoke("arrange_leave");
  } else {
    return;
  }
  e.preventDefault();
});

// a move to a screen of another scale changes the ratio (and the size): lay the tiles out again
window.addEventListener("resize", draw);

// the client draws the tiles once the page can take them
invoke("arrange_ready");
