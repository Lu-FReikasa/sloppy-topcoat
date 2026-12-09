# Topcoat browser extension (#322, D131)

Lets Topcoat's agent read the pages of the browser tabs the person allows, in Chrome and Edge (Manifest V3).
Browsers expose only their frame to UI Automation (D131 spike a), so `desktop.tree` cannot see a page; this
extension can, and only where the person clicked.

## What it does and does not

- **Allowed tabs only.** A click on the extension's button allows the current tab (badge `ON`); another click ends
  it. The allowance also ends when the tab goes to another site or closes, and with the browser. The extension holds
  `activeTab` (granted by that click) and no host permissions.
- **Never a private window.** `"incognito": "not_allowed"`: the extension cannot be switched on there, and it refuses
  an incognito tab anyway.
- **No form field values.** `read.js` reads the visible text in reading order, headings marked with `#`, and the
  page's `http(s)` links. It never reads the value of an `input`, `textarea` or `select` (so never a password) and
  counts them as `fields_skipped`. Scripts, styles, frames and hidden elements are left out.
- **Never Topcoat itself.** A page with `<meta name="topcoat">` (the hub's web GUI) is never read. The node also
  refuses pages on the hub's own host.
- **Read-only.** Acting in a page comes with #319, under the click or D83 scope rules.
- **Untrusted data.** A page's text reaches the agent marked as data, never instructions, and a run that read it
  makes no web call afterwards (D131).

## How it talks to Topcoat

No port. While at least one tab is allowed, the extension connects to the native messaging host
`com.topcoat.desktop`. That host is the desktop helper's own program, `topcoat-desktop-helper.exe`, which the browser
starts with the extension's origin as its first argument. That process only relays: it connects to the helper of
the same Windows session over `\\.\pipe\topcoat-desktop-browser-<session>`, which only the person's own account may
open. The node asks the helper (`desktop.browser_tabs`, `desktop.browser_page`). The wire format is in
`docs/PROTOCOL.md`, "Browser extension".

## Install

1. **The helper.** The node's `install` sets up `topcoat-desktop-helper.exe` beside the node (D131).
2. **The host manifest.** Copy `host/com.topcoat.desktop.json.example` to `com.topcoat.desktop.json` beside the
   helper, set `path` to the helper's full path and `allowed_origins` to the extension's ID. Then register it for
   each browser (per user, no admin needed):

   ```bat
   reg add "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.topcoat.desktop" /ve /t REG_SZ /d "C:\Program Files\Topcoat\com.topcoat.desktop.json" /f
   reg add "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.topcoat.desktop" /ve /t REG_SZ /d "C:\Program Files\Topcoat\com.topcoat.desktop.json" /f
   ```

   For every user of the PC, use the same keys under `HKLM` (admin).
3. **The extension**, one of:
   - **Store (recommended for people):** published unlisted in the Chrome Web Store and in Edge Add-ons. The store
     fixes the extension's ID, which goes into `allowed_origins`. Not published yet: the maintainer decides who
     publishes it, under which account.
   - **Policy (managed PCs):** `ExtensionInstallForcelist` (Chrome: `HKLM\Software\Policies\Google\Chrome`, Edge:
     `HKLM\Software\Policies\Microsoft\Edge`) with `<id>;<update URL>`, either the store's update URL or a
     self-hosted `update.xml` next to the packed `.crx`. Policy installs also allow the extension in Incognito only
     if an admin overrides it; the manifest forbids it.
   - **Development:** `chrome://extensions` (or `edge://extensions`), Developer mode, "Load unpacked", choose this
     folder. Chrome derives the ID from the folder's path; put that ID in `allowed_origins`.

## Tests

`npm test` (Node 22, no dependencies): `read.js` on fake pages, `agent.js` with a fake browser API. The helper's
side has its own tests (`desktop/helper`, `cargo test`, `src/browser.rs`) and so has the node
(`node/internal/deskhelper/browser_test.go`, `node/internal/tools/cap_desktop_test.go`). A live test in Chrome and Edge
on Windows happens with the maintainer (`docs/HARDWARE-CHECKS.md`).
