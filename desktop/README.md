# Topcoat desktop client (spike)

A thin native shell (Tauri 2, WebView2 on Windows) around the hub's own web GUI:

- every program in its **own window**, placed freely; positions are kept per machine (window-state plugin);
- a **global key** (default `Ctrl+Alt+Space`, `key` in `client.json`) opens the **program selector** above everything;
- a **tray icon** (choose a program, quit); closing the last window keeps the client running.

The tiled desktop with its taskbar belongs to the browser; the client has no window for it. A program window loads
`https://<hub>/?solo=<key>#/w/<key>`: the web desktop shows that one program without the taskbar and without its own
window buttons (the system frame has them) and keeps its state in the window, so windows do not overwrite each other's
desktop (`web/src/desktop/state.ts`, `soloOf`, `soloStep`).

When a page opens another program (a handover, a link), the solo window goes to `?solo=<other>&view=<view>`. The client
watches every navigation of its windows (`src/nav.rs`): another program opens in its own window (or an open one comes
forward on that view), a page outside the hub opens in the system browser, other schemes go nowhere. The page itself never
calls the client. One exception for the hub's OIDC sign-in (D130): when a page goes to the hub's `/api/auth/login`, the
origin the hub sends it to within 30 seconds is taken as the issuer and its pages load inside the window (sign-in and
sign-out), shared by every window like the cookie store. The client needs no setting for it. UNVERIFIED on Windows
(WebView2) until the maintainer runs it.

Windows are built only in `async` commands or spawned tasks: a web view built on the main thread (a synchronous command,
a navigation callback) waits for that same thread on Windows and stays white.

## Overlay (spike, default mode)

With `"mode": "overlay"` (the default once a hub is set) the global key lays an **overlay** instead of the selector
(`src/overlay.rs`): a borderless, see-through, always-on-top window with a blur effect, so the desktop behind looks dark
and blurred. Since client 0.2 **each screen has a window of its own**, built for that screen's place, size and DPI:

- the overlay key (`key`, default `Ctrl+Alt+Space`) opens it on the screen of the mouse;
- the key for every screen (`all_key`, default `ctrl+alt+KeyF` = AltGr+F on a German keyboard) opens it on all screens;
- each window shows the hub's whole web desktop with its own taskbar (`https://<hub>/?overlay=1&screen=<id>`). The
  primary screen shows the person's desktop from the hub (like the browser); every other screen keeps a desktop of its
  own in its web view (`&own=1`). Window places and tiles are kept per screen.
- a program does not move between screens by dragging (it cannot leave its web view): ⇄ in its title bar closes it here
  and the client opens it on the next screen's page (`?client=send&module=…`).

The windows are built once and only shown or hidden. A window is built anew when its screen changed, when Windows gave it
another DPI (a screen went away while the displays slept: it is hidden then), and after the client's settings changed.
The same key, Esc, or a click into another program (Alt+Tab) hides it; Esc is a global key only while the overlay is up.
A screenshot tool is the exception (Snipping Tool, Win+Shift+S, ShareX, Greenshot, Lightshot, Flameshot): the overlay
stays up while it is in front, Esc belongs to the tool meanwhile, and the overlay takes the focus back when it leaves.
So does a click into a program on a screen where no overlay window is shown (the overlay on the main screen, a program
on the second one): that program keeps the focus and Esc, and the overlay goes when a program on a covered screen takes
the focus (client 0.2.2).
A file dialog the page opened belongs to the overlay (client 0.3.2): the overlay stays behind it, Esc cancels the
dialog only, and a click into another program hides the overlay as usual.
`"mode": "windows"` brings back the selector and a native window per program; the tray has both.

Until 0.1 the overlay was one window over the rectangle around all screens (`?screens=…`, still understood by the page):
with screens of different DPI and offset it had corners no one sees and stood off the screen after the displays slept.

Known limits: a game in exclusive full screen stays above the overlay; a key the page uses for itself (Esc closing the
palette) is taken by the overlay while it is up; the hidden desktop pages keep running (memory, the hub's stream: one per
screen that was shown). UNVERIFIED on real hardware: the screen of the mouse, the rebuild after sleep, ⇄.

## Push to talk (D127)

The chat's microphone key (hold it, or hold `Ctrl+Space` while the chat window is in front) works in the client's
windows as in a browser: the page records with Web Audio and talks to the hub over its own TLS connection
(`/api/voice/ws`); the client itself adds nothing and opens no port. The first press asks for the microphone with
WebView2's own prompt for the hub's address; the answer is kept in the client's web view profile. `Ctrl+Space` is not
the overlay key (`Ctrl+Alt+Space`). UNVERIFIED on real hardware: the WebView2 prompt in the overlay and in program
windows, recording while the overlay is hidden. If WebView2 refuses without asking, the next step is a
`PermissionRequested` handler that allows only the microphone, only for the hub's origin.

## Updates from the hub (0.3 on)

Settings › Desktop client shows the version and, when the hub has a newer release, a button that installs it and restarts.
The client takes only a release signed with a key built into it (D50): the page hands it the signed manifest
(`?client=update&…`), then downloads the program; the client checks signature, version, size and SHA-256
(`src/update.rs`), writes the checked program next to itself, renames itself to `<name>.old.exe`, puts the new one
in its place and starts it; when that fails, the old one goes back. Shortcuts keep working, and the overlay opens again by itself (a start by hand or by the autostart stays in the tray). To go back, rename the `.old.exe`. Install it once into a fixed folder
(`%LOCALAPPDATA%\Programs\Topcoat\topcoat-desktop.exe`) and point the Start menu and autostart shortcuts there.

A release: bump `version` in `Cargo.toml` and `tauri.conf.json`, build with the public update keys
(`TOPCOAT_UPDATE_KEYS`, the value of the hub's `TOPCOAT_UPDATE_PUBKEYS`; a build without it cannot update
itself), then publish the `.exe` on Development › Releases with the key file.
UNVERIFIED on real hardware: the download inside WebView2, the swap and the restart.

## Security

- The client opens **no port** and keeps **no token**: the sign-in is in the web view's cookie store, as in a browser.
- Only the local selector window may call the client's commands (`capabilities/default.json`); the hub's pages get no IPC.
- A failed command answers with a stable code (`src-tauri/src/errors.rs`); the selector shows its English or German
  text for it from `ui/selector.js`, and a test checks both languages have a text for every code (#517).
- The hub address must be `https://` (D11). The web view trusts what Windows trusts: the hub's own CA must be in the
  Windows certificate store (as for Edge/Chrome).

## Configuration

`%APPDATA%\lan.example.topcoat.desktop\client.json` (written by the selector on first start):

```json
{ "hub": "https://hub.example.lan:8443", "key": "ctrl+alt+space", "all_key": "ctrl+alt+KeyF", "mode": "overlay" }
```

`TOPCOAT_HUB_URL` overrides the address.

## Focus across windows (#320, D131)

**Alt+Shift+arrow** moves the focus to the neighbouring window in that direction,
Topcoat's own or any other program's, by the same rule as the web desktop's Ctrl+arrow keys
(`web/src/desktop/spatial.ts`; both run `proto/ui/spatial-cases.json`). It is a global key, so it is not Ctrl+arrow
alone, which would take the word jump from every text field. **Trade-off:** while the client runs, Alt+Shift+arrow
belongs to it in every program, so editors lose what they bind there (VS Code "copy line up/down" on
Alt+Shift+Up/Down, Word's "move paragraph", a JetBrains IDE's "move line"). `"focus_keys": false` gives the keys back.
If Windows refuses the keys (another program holds them) or the focus change, the tray icon's tooltip says so. The client follows the windows with
`SetWinEventHook` (`src/wm.rs`, `src/wm_win.rs`), with their real bounds (`DWMWA_EXTENDED_FRAME_BOUNDS`, per-monitor
DPI aware v2) and without cloaked ones. Windows of an elevated program, of another virtual desktop, and a program in
full screen in front (a game) are left alone: the tray icon's tooltip says why for ten seconds. `"focus_keys": false`
in `client.json` leaves the four keys to other programs.

## Arrange my windows (#321, D131)

**Ctrl+Alt+N** (`"arrange_key"` in `client.json`; empty turns the key off) or the tray item "Fenster anordnen" opens
the arranger over the screen of the window in front: the windows of that screen split the work area in halves, each
tile with the window's title and its live picture (a DWM thumbnail, no screenshot). Arrows choose a tile, Enter zooms
into a group (on a single window it places it there and brings it forward), Backspace zooms out, Esc places every window
at its tile and closes the arranger. Windows the focus keys leave alone (elevated, another desktop, full screen) are
left out. A covered Chromium window (Chrome, Edge, Electron apps) would show a blank page in its thumbnail, so its
tile says it is covered instead (spike c). While the arrangement holds, Topcoat puts back a window another tool moves;
after three put-backs it lets that window be and says so in the tray. A window you drag or size yourself leaves the
arrangement at once. Titles are read only while the arranger is open
and are shown only on this screen. Layout logic in `src/arrange.rs` (tested), Windows side in `src/arrange_win.rs`
and the page in `ui/arrange.*`; the Windows side is UNVERIFIED on real hardware.

## Build (on the Linux test host, for Windows)

```bash
. ~/.cargo/env
cd desktop/src-tauri
export TOPCOAT_UPDATE_KEYS='<base64 public key>'    # without it the client cannot update itself
XWIN_ACCEPT_LICENSE=1 cargo tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc
```

The portable `topcoat-desktop.exe` lands in `target/x86_64-pc-windows-msvc/release/`. The NSIS installer step fails on a
Linux host without `libayatana-appindicator3-dev` (the CLI checks it even for a Windows target).

UNVERIFIED on real hardware: the async window fix, the navigation guard (another program, outside pages) and the window
title from the page were built and the routing rules tested (`nav.rs`), not yet run on Windows. Seen on Windows
(2026-11-11, before the fix): sign-in, the tray, the selector.

## Developer switch for GUI checks

`TOPCOAT_DEVTOOLS_PORT=<port>` (1024-65535) in the client's environment starts WebView2 with the DevTools protocol on
`127.0.0.1:<port>` (`src/devtools.rs`), so `web/scripts/overlay-capture.mjs` can take screenshots of the real overlay
(docs/DEVELOPMENT.md, "GUI checks in the desktop overlay"). Off unless the variable is set; there is no setting for it
in `client.json` or the GUI, because whoever reaches the port controls the pages and the session in them.
