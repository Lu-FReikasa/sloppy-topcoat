// "Arrange my windows" (#321): the client draws the tiles (rects in CSS pixels of this window);
// Windows draws the live thumbnails over each tile below its title. Keys and clicks go back to the
// client; this page decides nothing about windows itself.
"use strict";

const invoke = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);
const de = (navigator.language || "").toLowerCase().startsWith("de");
const T = de
  ? {
      covered: "Verdeckt: ein Chromium-Fenster zeigt seine Seite erst, wenn es vorne ist.",
      hint: "Pfeile wählen · Enter zoomt hinein · Rücktaste zoomt heraus · Esc ordnet die Fenster so an und endet",
    }
  : {
      covered: "Covered: a Chromium window shows its page only when it is in front.",
      hint: "Arrows choose · Enter zooms in · Backspace zooms out · Esc places the windows like this and ends",
    };
document.documentElement.lang = de ? "de" : "en";
document.getElementById("hint").textContent = T.hint;

let tiles = [];
let on = 0;

function draw() {
  const nest = document.getElementById("nest");
  nest.replaceChildren();
  tiles.forEach((t, i) => {
    const el = document.createElement("div");
    el.className = "tile" + (i === on ? " on" : "");
    Object.assign(el.style, { left: t.x + "px", top: t.y + "px", width: t.w + "px", height: t.h + "px" });
    el.setAttribute("aria-current", i === on ? "true" : "false");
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
}

// called by the client: {tiles: [{hwnd, title, x, y, w, h, covered}], on: hwnd?}
window.arrangeShow = (state) => {
  tiles = state.tiles || [];
  on = Math.max(0, tiles.findIndex((t) => t.hwnd === state.on));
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

// the client draws the tiles once the page can take them
invoke("arrange_ready");
