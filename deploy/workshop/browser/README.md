# Workshop browser image

The container image behind the `browser.*` capabilities of a dev node
(brief E6-02-workshop-browser). It is built by hand, once, and named in the node's
configuration:

```json
{"tools": {"workshop": {"runner": {"type": "docker", "images": {"browser": "topcoat-workshop-browser:1"}}}}}
```

* The node starts it per session with **no network**, a read-only root file system, all capabilities
  dropped and two mounts: a copy of the worktree (read-only) and the mailbox (`/box`).
* `helper.mjs` serves the built GUI of the worktree copy with a faked hub on the container's own
  loopback, drives Chromium through Playwright, and answers one command at a time from the mailbox.
* The audit, snapshot and fake-hub modules are shared with the layout checks in `web/scripts/`
  (`web/scripts/lib/`); their pure parts have unit tests (`npm test`).

## The pictures of the handbook pages

On the page `/?handbook=<view>&language=<en|de>` (`handbook=` once per window) the helper shows no GUI. It builds the GUI
of the worktree copy with the packages of this image, has the copy's own `web/scripts/handbook-pictures.mjs` photograph
the windows, says through `browser.console` what is there and gives it out in parts through `browser.shot`
(`handbook.mjs`). The hub asks for it by itself (`hub/src/topcoat_hub/handbook_photos.py`, D107). The node needs no new
action and no new version, but **the image must be built again**, once for this and whenever `web/package-lock.json` changes.
`selftest-handbook.mjs` repeats the run, outside the image with a local Chromium or inside it (its header says how).

## Films of animations

On the page `/?film=<scene>` (D158) the helper builds the GUI of the worktree copy as for the handbook, records the
scene with the page's clock in its hands and gives the pictures out through `browser.shot` (`film.mjs`). No new node
action; **the image must be built again**.

## State

The helper has run against a real Chromium (`node deploy/workshop/browser/selftest.mjs` repeats that run:
fixture page, snapshot, act, audit, animations, refusals). The image was built on a cloud machine (2026-12-23) and both
self-tests passed in it; the node's Docker path has not been run. `mode: dev` starts the worktree's own vite from a wrapper config in `/tmp` (the worktree is
read-only) and needs `web/node_modules` in the copy. See the test plan and section 6b in
brief E6-02-workshop-browser.
