# Themes: how the desktop is drawn and arranged (consolidation step 8)

A **theme** decides how the desktop looks and behaves as a *surface*. The desktop's **core**
(`web/src/desktop/state.ts`: which programs are open, minimised, in front, which view each shows;
the keys; the command palette; what the programs hold and what they may do) does not depend on a
theme. A theme decides how that looks. How the windows stand is the person's own choice (D152,
*Settings › Appearance*): free (overlay only), tiles, nested, or one at a time.

A theme is **data plus CSS, never code**. That is a decision, not a gap: the web page holds the
person's token and the whole API with it, so code that a theme brings would be code with the rights
of the person. What a theme cannot say in the data below, it says in CSS.

## What a theme decides

```json
{
  "key": "wall",
  "name": "Wall",
  "base": "terminal",
  "layout": { "kind": "columns" },
  "bar": { "position": "left", "items": ["programs", "status", "me"] },
  "chrome": { "buttons": ["close", "minimise"], "titlebar": "top" },
  "motion": { "style": "slide", "close": "fade", "overlay": "zoom", "ms": 200 },
  "css": "--accent: hotpink;\n.dt-task { letter-spacing: 1px; }"
}
```

| field | values | meaning |
|---|---|---|
| `base` | `terminal`, `leitstand`, `schreibtisch` | a built-in theme whose style sheet this one starts from |
| `family`, `variant` | text, optional (60 and 40 characters) | themes of one family are one card in the gallery, `variant` names this one there |
| `layout.kind` | `tile`, `columns`, `rows`, `focus`, `cascade`, `nest` | required, but no longer read for the arrangement (D152): write `tile` |
| `bar.position` | `bottom`, `top`, `left`, `right`, `hidden` | where the taskbar is; `hidden`: not drawn (Ctrl+K and the keys still work) |
| `bar.items` | `start`, `programs`, `clock`, `status`, `me` | what the taskbar holds, in this order; an item that is not listed is not there |
| `chrome.buttons` | `minimise`, `maximise`, `close` | the buttons of a program's title bar, in this order |
| `chrome.titlebar` | `top`, `hidden` | whether a program has a title bar |
| `motion.style` | `none`, `fade`, `slide`, `flicker`, `zoom` | how a program window opens |
| `motion.close` | the same; optional, `none` when left out | how a window closes or is minimised |
| `motion.overlay` | the same; optional, `none` when left out | how the overlay of the desktop client appears and goes |
| `motion.ms` | 0 to 2000 | the length of each of them |
| `css` | text, at most 40 000 characters | extra style sheet, see below |

### Version 2: engine, regions, placed views, assets (D113)

A theme with `"version": 2` may say more than how windows stand: which **engine** shows the programs,
a **grid of regions**, which **registered views** stand in them, and its **images by reference**. A
document without `version` is version 1 and reads as before (an engine, regions, views or assets in it
are refused); every version 2 theme names its engine. All other fields stay as above.

```json
{
  "key": "board",
  "name": "Board",
  "version": 2,
  "engine": "dashboard",
  "regions": {
    "areas": ["start main", "start side"],
    "columns": "minmax(16rem, 1fr) 2fr",
    "rows": "repeat(2, 1fr)"
  },
  "views": {
    "*": { "start": ["chat:page.home"], "main": ["project:page.research"] },
    "dev": { "main": ["dev:page.workshop"] }
  },
  "assets": ["asset:bg-1"],
  "layout": { "kind": "tile" },
  "bar": { "position": "bottom", "items": ["start", "programs", "status", "me"] },
  "chrome": { "buttons": ["minimise", "maximise", "close"], "titlebar": "top" },
  "motion": { "style": "fade", "ms": 150 }
}
```

| field | values | meaning |
|---|---|---|
| `version` | `2` | a Theme v2 document; left out: version 1 |
| `engine` | `desktop`, `single`, `dashboard` | `desktop`: windows and the taskbar; `dashboard`: a grid of views from several programs; `single` is kept for stored themes and no longer read (D152) |
| `regions.areas` | 1 to 12 rows of cell names (`.` an empty cell) | the CSS grid areas; every row has the same number of cells and every name is a rectangle |
| `regions.columns`, `regions.rows` | CSS track lists | lengths, `fr`, `auto`, `minmax()`, `repeat()`, `fit-content()`, `calc()`; no other function |
| `views` | program key or `*` → region → 1 to 8 views | the views that stand in a region when that program is shown; `*` for every program (and the one grid of `dashboard`). A program's own entry wins over `*` |
| `assets` | `asset:<id>`, up to 64 | the theme's images as hub files (D114); never a URL or inline data |

A view is written `<plug-in>:<view id>`: a view of a registered plug-in (D105, *Settings ›
Plug-ins*), for example `chat:page.home`. When the theme is saved, the hub refuses a
view or a program that is not registered (`POST /api/ui/themes/check` says so too); a view stands in a
region its grid names.

**The `dashboard` engine** draws the regions as a CSS grid that fills the stage and shows in each
region the views placed for `*` (a program's own entry is for the other engines). A view the person
may not open (an admin's page, a program they are not offered) is left out, so one region can name a
view for admins and one for everybody (`["admin:page.overview", "project:page.research"]`); a region
with several views shows one at a time and a row to switch. The ↗ in a region's title bar opens that
view's program; it lies over the whole grid until it is minimised or closed (Esc). In the overlay of
the desktop client the grid lies on the primary screen and the programs float over it; a solo window
shows its one program. Below 760 px the regions stand one below the other. No built-in theme uses it any more.

### The arrangement "one at a time"

It shows the program in front alone, at the full size of the screen, like a classic web app. The
desktop's state is the same as with windows (which programs are open, which is in front, the view of
each), so a person can change the theme and find everything where it was. The program keeps its title
bar (`chrome.titlebar`) with its name and its settings but no window buttons (`chrome.buttons` is not
read: there is no window to minimise, maximise or close), and its own rail of views; Start's rail lists
the open conversations as it does in a window. `layout`, `regions` and `views` are not read by this
engine yet.

The **navigation** comes from where the bar stands, so it needs no field of its own: `left` or `right`
a sidebar, `top` or `bottom` a row of tabs (both with the bar's `items`; a click shows a program and
minimises nothing), `hidden` only the palette (a search line above the program, and Ctrl+K). A narrow
screen turns the sidebar into tabs. In the overlay of the desktop client the navigation and the program
stand on the primary screen (the program can still be pinned or sent to the next screen); a solo window
shows its one program without a navigation. Esc does not minimise here. The other open programs stay
mounted and hidden. Its parts for a style sheet:
`.dt-root.dt-engine-single`, `.dt-single` (the navigation and the program; `.dt-single-sidebar`,
`.dt-single-tabs` or `.dt-single-palette` on it), `.dt-single-nav` (the bar as navigation, also a
`.dt-taskbar`) and `.dt-single-find` (the search line).

### The nested arrangement: levels and zoom

It keeps the shown programs in splits that nest to any depth: a program that opens splits the
place of the one that was in front, along its longer side; one that closes gives its room to its
neighbours. Each split is a **level**, and the view **zooms** to one of them: the framed group fills
the stage, everything else lies outside it and keeps running (nothing is mounted again, a chat or
an embedded page keeps its state). The tree and the zoom are kept per screen in the browser (the
overlay of the desktop client keeps one per screen window).

| key | does |
|---|---|
| `Alt+↑`, `Alt`+wheel up, pinch apart | zoom in one level, towards the program in front (the last level is the program alone) |
| `Alt+↓`, `Alt`+wheel down, pinch together | zoom out one level (in the browser `Esc` does the same while zoomed in) |
| `Alt+0` | the overview: everything at once |
| `Ctrl+←/→/↑/↓` | the focus goes to the neighbouring window in that direction (every layout, see DESKTOP.md) |
| `Ctrl+Shift+←/→/↑/↓` | the window in front moves to that side of its neighbour; the others make room (#349) |

A plain wheel stays the programs' scrolling; one wheel flick or pinch (events less than 250 ms
apart) is one level. The three zoom commands are also in the command palette. Bringing a program forward that lies outside the frame
(taskbar, `Alt+1`…`Alt+9`) zooms out just far enough to show it. A zoom moves the windows as a
transform for `motion.ms` (none when the system asks for less motion).

A program whose place is smaller than its minimum size (480 × 320 px) is laid out at that size and
drawn **scaled down**; it then takes no input, and a click on it zooms to the first level where it
has its full size. Classes for the style sheet: `.dt-scaled` (a program drawn scaled down) and
`.dt-unframed` (a program outside the zoomed group, off the stage). In the overlay `Esc` stays the
client's key (it hides the overlay) and nest windows are not moved or sized by hand.
On a narrow screen, which shows only the program in front, the nest is not drawn and its keys
do nothing (`Esc` minimises as in the other layouts).

The idea comes from [Trellis](https://github.com/DanFessler/trellis) by Dan Fessler, a layout engine
for web apps with nested, zoomable panels. Topcoat's `nest` is an independent implementation of that
behaviour (`web/src/desktop/nest.ts`); it uses no Trellis code, whose licence does not fit the
AGPL (#12). Not in it for now: tabs inside a window, docking by drag, free pan and pinch zoom,
floating windows inside a nest.

### Animations of one's own

The presets above are CSS animations; a theme can replace any of them by its own `@keyframes` in
`css`, on these classes, for `motion.ms` (the desktop waits that long before a window or the
overlay is really gone, so an animation must end within it and stop where it ends: `forwards`):

| class | when |
|---|---|
| `.dt-program` | a window opens (its `animation` plays when it appears) |
| `.dt-program.dt-closing` | a window closes or is minimised |
| `.dt-arriving` | the overlay has just been shown (on the root) |
| `.dt-leaving` | the overlay is about to be hidden (on the root) |
| `.dt-gone` | the overlay is about to be hidden and paints nothing until it arrives again (on the root) |

```css
@keyframes xp-pop { from { transform: scale(0.6); opacity: 0; } }
@keyframes xp-drop { to { transform: translateY(40vh) scale(0.3); opacity: 0; } }
.dt-program { animation: xp-pop var(--dt-ms) ease-out; }
.dt-program.dt-closing { animation: xp-drop var(--dt-ms) ease-in forwards; }
.dt-leaving { animation: xp-drop var(--dt-ms) ease-in forwards; }
```

`--dt-ms` holds `motion.ms`. A person who asked their system for less motion sees none of it.
The overlay's own animations need the desktop client 0.1.1 or later (older ones show and hide it
at once; Esc still plays the leaving).

What feels like a fault (the hub's lint names each one; live 2026-11-16, Wireframe theme v1 to v3):

* `infinite` on a window, its title bar, the taskbar or an entry: a selected window that wobbles
  all the time. Animate a change once (opening, closing, focus) and let it rest; only a lamp or a
  busy mark (`.dt-lamp`) may go on.
* a fill mode (`forwards`, `both`) on `.dt-program` itself: the window keeps the last frame and with
  it `transform` and `opacity` for good. Only `.dt-program.dt-closing` and the overlay classes end
  with `forwards`.
* `opacity`, `filter` or an animation on `.dt-program:hover` or `:not(:hover)`: windows fade while the
  pointer passes over them. A button (`.dt-close:hover`) may react to the pointer, a whole window not.

The built-in themes are such documents too (`BUILTIN_THEMES` in `theme.ts`). Three of them are
also the bases a theme can start from (`terminal`, `leitstand`, `schreibtisch`); their style sheets
are `desktop.css`, `leitstand.css` and `schreibtisch.css`. The fourth, **Terminal, fine lines**
(`terminal-nest`), is a theme like a custom one: base `terminal`, the taskbar as one line at the top, a thin
title line per program and one-pixel borders between the panes, all in its own `css` within the limits
above. **ASCII** is what a person gets who never chose a theme, and what is drawn when the chosen one does
not exist. The keys of former built-ins (`terminal-single`, `dashboard`) stay kept from custom themes and
draw the terminal.

**Families.** Themes with the same `family` are one card in the gallery, each a variant of it (`variant`
is its name there). The built-in Terminal family holds the terminal and its fine lines; a custom theme
joins it by naming `"family": "Terminal"`.

**ASCII** (`ascii`, `asciiTheme.ts`) is the terminal drawn from characters: frames of `-`, `|` and
`+`, buttons in brackets, letters raining behind the windows, a turning torus where a chat is still
empty. Its pictures are plain text in `content`, changed by keyframes with `step-end`, so nothing
runs as code and the system's wish for less motion stops all of it. The assistant's
figures are redrawn in letters, one hand-drawn scene per thing they do: Clipper (`asciiClipper.ts`,
at twice the text's density) and the dino (`asciiDino.ts`). These scenes are further style sheets
that only this built-in has (`FIGURE_SHEETS` in `theme.ts`), each within the limit below; a copy of
the theme starts from the main sheet and shows the figures as pixel art.

`base` is the look a theme starts from; whatever its `css` does not restyle stays as the base draws
it, so pick the base nearest to the look you want:

| base | what it draws |
|---|---|
| `terminal` | dark and plain: one hue, monospace font, square corners, no shadows. The neutral start for a look of its own. |
| `leitstand` | a control room: dark housings with bevels, signal lamps (red, amber, green, cyan), engraved labels. |
| `schreibtisch` | a desk: programs are slips of paper on a cutting mat, each a little askew and held by a strip of tape, typewriter fonts. Only for a paper look. |

## The style sheet

Every rule of a theme's `css` is nested under the root of the desktop, so it can restyle everything
inside the desktop and nothing outside. Write it like this:

```css
/* 1. variables and the desktop itself: bare declarations, they apply to the root */
--bg: #3a6ea5;
--text: #000;
--titlebar: linear-gradient(#0058ee, #003dd7);

/* 2. rules for the parts, with the classes below */
.dt-stage { background: linear-gradient(#5a9bd8, #3a7a3a); }
.dt-titlebar { background: var(--titlebar); }
.dt-close { background: #e0422c; color: #fff; }
.dt-bar-top .dt-taskbar { border-bottom: 2px solid #fff; }
```

* The root itself is reached by bare declarations, by `:root`, by `.dt-root` and by
  `.dt-theme-<key>`; all four mean the same element. A class that stands on the root
  (`.dt-bar-top`, `.dt-solo` …) at the start of a selector means the root in that state.
* A theme's rules win over the rules of its base for the same part, so `.dt-titlebar { … }` is
  enough; no `!important` is needed.
* Every `var(--name)` must be set somewhere: as a bare declaration of the theme or by the base
  (the variables below). A variable that is set nowhere makes the whole declaration void, and the
  part keeps the look of its base.
* `@keyframes` are lifted out of the nesting and work as usual.

Refused, as a whole: `@import`, `@charset`, `@namespace`, any `url()` that is not an inline
`data:image`, `image-set()`, `image()`, `cross-fade()`, `src()`, `element()`, `expression(`,
`javascript:`, `behavior`, `-moz-binding`, anything that looks like markup. The check reads the
sheet as the browser does (comments out, backslash escapes decoded), so an escape such as `\75 rl(`
counts as `url(`. An unquoted `url(…)` may not hold a quote, a `(` or `/*` (write `url("data:…")` then). The same check runs in the hub before a theme is stored and in the web build before it is
drawn (`cssProblems`). The hub also names, before a theme is used, every class the desktop does not
draw and every variable that is set nowhere (`theme_lint`).

### Images of a theme (D114)

A background or a sprite sheet is an **image of the theme**, stored by the hub, never a remote URL.
An admin adds it with `POST /api/ui/assets`
(`{"owner": {"theme": "<key>"}, "name": "…", "data": "<base64>"}`); the theme must exist first. The
hub takes PNG, WebP and GIF (an animation keeps its frames), decodes the file and encodes a new one
from its pixels alone, so no metadata comes along. The answer carries the image's reference:

```css
.dt-stage { background: url(asset:0123456789abcdef0123456789abcdef) center / cover; }
```

`url()` holds either an inline `data:image` or `asset:<id>` of one of **this** theme's images
(nothing before or after the id); the hub refuses a theme whose sheet names another one. When it
serves the theme, the hub writes the reference as its own address (`/api/ui/assets/<id>`), and the
page loads that with the person's token. An image the sheet still uses cannot be removed; removing
the theme removes its images. Limits: 8 MB per file as sent, 4096 px on each side, 240 frames, 4 MB
per file once encoded again, 32 images and 16 MB per theme.

## The variables of the base

The base and every page inside the programs draw with these variables, so setting them restyles
the pages too (a light theme sets `--bg`, `--surface` and `--text` light and dark):

| variable | what it colours |
|---|---|
| `--bg` | the background of the desktop and of the pages |
| `--surface` | panels, cards and the bars inside the pages |
| `--text`, `--muted` | the text; secondary text |
| `--border` | lines and frames |
| `--accent`, `--accent-text` | the highlight colour (focused window, active entries, buttons); text on it |
| `--track` | the track of bars and meters |
| `--ok`, `--warn`, `--bad` | a good state, a warning, an error |
| `--on-ok`, `--on-warn`, `--on-off` | text on a badge filled with `--ok`, `--warn` or the grey of "offline" (light fills want dark text) |
| `--app-chat`, `--app-research`, `--app-dev`, `--app-admin`, `--app-project` | the colour of each application: its tag in the overview, its rule, a task's badge |
| `--on-app` | text on an application colour used as a fill |
| `--radius` | the corner radius of the pages' controls |

## Tuning a theme's colours (#840)

A person tunes the theme they use in *Settings › Appearance*, under the gallery: the
controls are the ones the theme's base offers, and each change shows at once on the desktop around
it (and in the browser's navigation shell). Next to them the contrast of the text pairs is measured
where they are drawn (WCAG ratio); a pair below 4.5:1 is marked. *Back to the theme's colours*
drops what was tuned for that theme.

| base | controls |
|---|---|
| `terminal` (and every theme on it) | hue, `--bg`, `--surface`, `--text`, `--muted`, `--border`, `--accent`, `--accent-text` |
| `leitstand` | the same: the hue tints the housing, the tokens are its screens |
| `schreibtisch` | hue (the cutting mat), and on the paper of the windows `--text` (with the slip's `--ink`), `--muted`, `--border`, `--accent`, `--accent-text`; each program keeps its own paper |

A custom theme gets the controls of its base. The values are stored per person and per theme on the
hub (`colours` in `ui_prefs`, `{"<theme key>": {"hue": 20, "--text": "#eeeeee"}}`, clamped by
`hub/src/topcoat_hub/ui/prefs.py`): only these names, the hue as 0 to 359 and every colour as
`#rrggbb`, so what the web build writes from them is never more than a colour. `PUT /api/ui/prefs`
with `{"colours": {"<theme key>": null}}` resets one theme; the others stay. The web build draws
them as one small style sheet after the theme's own (`web/src/desktop/tune.ts`); its selectors carry
the weight of the theme's nesting and one class more, so a tuned colour wins over the base and over
the theme's own style sheet. The general `hue` of the preferences stays as the hue of a theme that
has none tuned.

## What a style sheet can reach

The classes of the desktop that a theme may rely on (they are the surface; everything else in a
program's body belongs to the program). A class that is not in this table is not drawn, and a rule
for it matches nothing (`proto/ui/theme-surface.json` holds the full list):

| class | what it is |
|---|---|
| `.dt-root` | the whole desktop (the root, see above); `.dt-bar-top`, `.dt-bar-bottom`, `.dt-bar-left`, `.dt-bar-right`, `.dt-bar-hidden` stand on it and say where the bar is; `.dt-engine-desktop`, `.dt-engine-single`, `.dt-engine-dashboard` say which engine draws |
| `.dt-stage` | the area that holds the windows: the desktop's background belongs here (`leitstand` and `schreibtisch` paint it, over the root's background) |
| `.dt-program` | a window; `.dt-program.dt-focused` the one in focus, `.dt-program.dt-maxi` a maximised one; with `nest`, `.dt-program.dt-scaled` one drawn scaled down and `.dt-program.dt-unframed` one outside the zoomed group |
| `.dt-titlebar` | the title bar of a window; inside it `.dt-title` (with `.dt-icon`) and `.dt-titlebar-buttons` |
| `.dt-minimise`, `.dt-maximise`, `.dt-close` | the buttons of the title bar (inside `.dt-titlebar-buttons`; plain `button` elements) |
| `.dt-program-body` | the content of a window |
| `.dt-taskbar` | the taskbar; inside it `.dt-start` (the start button, with `.dt-label`), `.dt-tasks` (the entries), `.dt-clock`, `.dt-me` (the person menu, opens `.dt-me-menu`) |
| `.dt-task` | one program's entry on the taskbar (with `.dt-icon` and `.dt-label`); `.dt-task.dt-open` its program is open, `.dt-task.dt-min` minimised, `.dt-task.dt-front` in front; `.dt-start.dt-front` the start program is in front |
| `.dt-signal-amber`, `.dt-lamp` | the taskbar's start button while something waits for the person; the lamp in a title bar |
| `.dt-palette`, `.dt-palette-backdrop`, `.dt-pal-current` | the command palette (Ctrl+K) |
| `.dt-dashboard` | the grid of the `dashboard` engine (on a root with `.dt-engine-dashboard`); `.dt-dashboard-stacked` when its regions make no grid. Each region is a `.dt-program.dt-pane` (title bar, `.dt-nav` for several views, `.dt-view`), with `.dt-pane-program` the program's name in its title and `.dt-pane-open` the ↗ that opens it |
| `.dt-single`, `.dt-single-nav`, `.dt-single-find` | the `single` engine: the navigation with the program (`.dt-single-sidebar`, `-tabs`, `-palette` on it), the bar as its navigation, the search line |

Careful: `.dt-min` and `.dt-maxi` are states (a minimised taskbar entry, a maximised window), not
buttons; the buttons are `.dt-minimise`, `.dt-maximise` and `.dt-close`.

## Limits

| | limit |
|---|---|
| style sheet | 40 000 characters (most built-in ones are 7 000 to 10 000; `ascii` nearly fills it) |
| custom themes | 50 per hub |
| images | inline `data:image/...` or `asset:<id>` of the theme in `url()`; no web fonts, no other files, no `@import` |
| layout | the six layout kinds and three engines above; no per-window positions |
| code | none |

## Where themes live

* built-in themes: in the web build;
* custom themes: in the hub (`ui_themes`), created and changed by an admin with live preview on the
  page *Settings › Themes*, and chosen per person (`ui_prefs.look` holds the key). An open page
  gets a changed theme as an event; no web build is needed. The agent may only *propose* a theme
  change; the person applies it with one click (D15).
* the gallery (*Settings › Appearance*, and *Settings › Themes* with each theme's
  actions under it): every theme as a picture. A custom theme shows its preview pictures, images of
  the theme named `preview:wide`, `preview:narrow` and `preview:overlay`; `npm run theme-previews`
  (in `web/`, with `HUB` and an admin's `TOPCOAT_TOKEN`) draws each theme with fake data in a
  browser and stores them, a new one of a kind replacing the old. A theme without previews (the
  built-in ones) is drawn as a sketch from its data: bar, layout, title bars and its colours.
* the theme workshop (*Settings › Themes › Open in the workshop*, or from a theme result of a
  project task): a conversation with the house model that changes the theme by small patches
  (`hub/src/topcoat_hub/ui/theme_patch.py`) while the desktop draws the draft; colours and motion have
  controls of their own. Saving is the person's click; opened from a task, it files the theme there as
  the task's next iteration. The browser keeps only what is not saved yet: the draft goes with the
  save, or with *Drop the draft* after the workshop brought it back.
* a theme from a prompt (a Development task about a theme, block program `theme_design`, D128): Research
  finds three inspirations (a palette, a layout idea, a motion), the model writes the theme in this
  format (the server holds the answer to `proto/ui/theme.schema.json`), the hub's check and another
  model judge it, and revisions follow. The workshop browser draws what passes (wide, narrow, the
  overlay; fake data, three programs open) into the result. The person answers with a thumb and a
  sentence for the next iteration, which keeps the version's direction and asks no new research.
  Storing or choosing the theme stays the person's click.

## What is not in it, on purpose

* No script, no custom component: nothing that runs. If layout logic beyond the six engines is
  ever needed, it belongs in a sandbox (a Web Worker for a pure `(windows, area) -> rectangles`
  function, an iframe without access to the page's storage for a fully drawn shell, both reaching
  the core through a small allow-listed bridge), as a separate decision.
* A theme does not decide what the programs *are*, what they may do or who may see them: that is
  the applications' rights (D69) and the person's profile.
