# Hardware checks: the ledger of `UNVERIFIED on real hardware`

Code that could not be run on real hardware carries the mark `UNVERIFIED on real hardware` (see "Hardware" in
`CLAUDE.md` and `docs/DEVELOPMENT.md`). This page lists every file that carries it, grouped by the live session
that can check it, with what is unverified and what the check is. Machines are named by role, never by host.

**Ticking a line off.** When a live check passes, the PR that says so removes the mark from the file (or narrows
it to what is still unchecked) and drops or narrows the line here. When a check fails, the PR fixes the code and
keeps the line until a check passes.

**Kept in step by a test:** `hub/tests/test_hardware_ledger.py` fails when a file gains the mark without a line here,
or keeps a line here after its last mark is gone. Not listed: `docs/decisions/` (decisions record what was unverified
when they were taken), the rule texts in `CLAUDE.md`, `docs/DEVELOPMENT.md` and `node/README.md`, and the image
generation runner (`node/internal/providers/runner/sdserver.go`), which is the maintainer's area.

## 1. Linux compute node with an NVIDIA GPU

| File | Unverified | Live check |
|---|---|---|
| `node/internal/providers/gpu/nvml_linux.go` | NVML reads of memory and utilisation | `system.info` on the node; compare with `nvidia-smi` |
| `node/internal/providers/gpu/nvidiasmi.go` | the `nvidia-smi` fallback parser | same check with NVML unavailable |
| `node/internal/providers/runner/llamaserver.go` | process start, health and stop of the pinned llama-server; `--fit` and the fill sizing against real VRAM; the memory estimate; the vision projector (D125); the embedding model on the pinned build; `--n-cpu-moe` expert offload; the expert cache made smaller beside another model (`--moe-cache-mib`); the pooled memory of several cards (a machine with two, also NVIDIA with AMD on Vulkan); `--cache-type-k/v` (a quantized V cache needs flash attention); the proxy target | load and unload a chat, a vision and an embedding model; a fill load with `nvidia-smi` beside it; an expert-offload load of a MoE model; the same model with `moe_cache_mib` loaded a second time beside another one (the log says "expert cache made smaller", and a first long request does not run out of memory); a load with `kv_cache_type: q8_0` (the log shows the q8_0 K and V buffers, the KV size about half of f16); one chat through the gateway |
| `node/internal/providers/runner/repack.go` | the buffer names and the "model buffer size" line of a CPU load; that a `CPU_REPACK` load needs about the file, not the file plus the repack (#795) | one CPU load of an MXFP4 MoE; compare the read sizes with the llama-server log and with the process's private memory and working set |
| `node/internal/bench/bench.go` | `llama-bench -fitt` without `-ngl` | a benchmark from the GUI |
| `node/internal/protocol/config.go` | `no_host`, `n_cpu_moe` and `kv_cache_type` model options | `n_cpu_moe`: covered by the llama-server loads above; `no_host` is an iGPU experiment: one load with it on the iGPU node of section 2 |
| `node/internal/agent/pressure.go` | the reload question to the hub in hub mode (D129) | free memory on the node and watch the resident come back |
| `hub/tests/test_gateway_leases.py` | run leases on a node with real slots (fakes only) | two runs on a two-slot node |
| `hub/tests/test_gateway_load_races.py` | two loads that meet on one node: its limits hold (fakes only) | two large models asked for at once on a node with `max_loaded` 1 |
| `hub/tests/test_resident_keeper.py` | a pinned run waiting for room, `auto_reload` (fakes only) | a pinned run while the resident holds the GPU |
| `hub/src/topcoat_hub/agent_service.py` | places per node from the reported slots instead of a lock per model | two agent runs on a one-slot and a two-slot node |

## 2. Linux node with an AMD GPU or an iGPU

| File | Unverified | Live check |
|---|---|---|
| `node/internal/providers/gpu/amd_sysfs_linux.go` | sysfs and fdinfo reads (tested with fixtures) | `system.info` during a load; compare with `amdgpu_top` or `radeontop` |
| `node/internal/providers/sysinfo/topology_linux.go` | hybrid core layouts (tested with fixtures) | `system.info` on a hybrid CPU |
| `node/internal/providers/activity/activity_linux.go` | the `loginctl` output of the distribution in use | log in and out at the console; watch the node's activity |
| `node/internal/providers/power/inhibit_linux.go` | logind's inhibitor locks through `busctl`, `systemd-inhibit` for a workshop run | on an energy-policy node: a workshop test longer than the idle time runs through, the machine sleeps afterwards (`node_events` `sleeping`) |
| `node/internal/providers/power/power_linux.go` | `systemctl suspend` from the service | sleep from the GUI, wake on LAN |
| `node/internal/service/service_linux.go` | install, restart and program replacement of the systemd unit | install, update and uninstall a node |
| `deploy/readshell/setup-readshell.sh` | the read-shell units on systemd 249+; that `ss`, `ip` and `journalctl` answer without Unix sockets | run the script, then `shell.read` with `ss -tln`, `ip addr` and `journalctl -n 5`; `systemctl status` says that it cannot connect; `audit` says "none" under "local sockets" |
| `deploy/build-service/topcoat-build.service` | the build service as its own user with rootless Docker | `build.node_release` on the build node |
| `node/internal/buildsvc/exec.go` | the real git, docker and bash steps | same build |
| `node/internal/buildsvc/buildsvc.go` | the build arguments of the CPU node image | `build.node_container_image` |

## 3. Windows node (service account)

| File | Unverified | Live check |
|---|---|---|
| `node/internal/service/service_windows.go` | everything: install, update, the input helper task | install, update and uninstall a node |
| `node/internal/service/firewall.go` | the `netsh` rules and their quoting | install with the firewall option; list the rules |
| `node/internal/store/store.go` | the restricted ACL of the program data folder | `icacls` on the folder after install |
| `node/internal/update/apply.go` | the update host (real implementation in `internal/service`) | an update through the hub |
| `node/internal/providers/sysinfo/sysinfo_windows.go` | memory and CPU calls | `system.info` |
| `node/internal/providers/sysinfo/topology_windows.go` | core topology | `system.info` on a hybrid CPU |
| `node/internal/providers/activity/activity_windows.go` | everything: console session and input idle from the service account | use the PC, then leave it; watch the node's activity |
| `node/internal/providers/activity/cpu_windows.go` | which counters the service account may read | same check |
| `node/internal/providers/gpu/dxgi_windows.go` | DXGI adapter memory | `system.info` during a load |
| `node/internal/providers/netinfo/platform_windows.go` | adapters joined with the driver's wake settings | `system.info` network part; compare with the adapter's settings |
| `node/internal/providers/power/power_windows.go` | `SetSuspendState` from the service | sleep from the GUI, wake on LAN |
| `node/internal/providers/watcher/procs_windows.go` | the process list as the service account | start a game; watch the node yield |
| `node/internal/winproc/winproc_windows.go` | the service account asking about a user's process | same check |
| `node/internal/proc/proc_windows.go` | job objects, memory counters, suspend and resume | load a model, then start a game (the runner is suspended and resumed) |
| `node/internal/winreg/local_windows.go` | everything (written without a Windows machine) | `windows.programs` and `windows.startup` |
| `node/internal/diskfree/diskfree_windows.go` | free space of the path's drive | a model download near a full disk |
| `node/internal/transfer/transfer.go` | routing between real nodes and the Windows firewall | a direct model transfer between two nodes |
| `node/internal/tools/cap_winread.go` | the PowerShell of the `windows.*` capabilities; the event providers and ids of the presets; the `windows.events` answer object with `window` and `missing` (#753); a zoned `since`/`until` handed to Get-WinEvent as local time (#777); `contains` on the source name and the `events_without_contains` list (at most 20) when it matches none (U12) | each `windows.*` capability once, `windows.events` with each preset, and once with `contains` that matches nothing (the note says "0 of N" and `events_without_contains` lists the window); `preset system_crash` with `contains: Kernel-Power` finds the Kernel-Power 41 event; on a machine off UTC, `windows.events` with `since`/`until` in another zone (e.g. `Z`) around a known event finds it, and the event just outside the window stays out |
| `node/internal/tools/cap_wincrash.go` | provider names, event ids and the dump list of a crash | after a real bugcheck: `windows.system` with the crash preset |
| `node/internal/tools/cap_files.go` | junctions, short names, case, alternate streams | `files.list` and `files.read` on such paths |
| `node/internal/tools/release_windows.go` | fixed-drive check, Windows folder, profiles folder from ProfileList, link count of a released file; the refusal of a junction or mounted volume in a release path (`release.go`) | a folder release (D137) on a Windows node: read a game log folder, then try a path through a junction (`C:\Documents and Settings`), a hard-linked file, the profiles folder, a USB drive and a volume mounted into a folder |
| `node/internal/tools/files_path.go` | the same path rules | same check |
| `node/internal/tools/files_path_test.go` | the same rules, tests written without Windows | the Windows CI job plus the check above |
| `node/internal/tools/cap_files_windows_test.go` | the same rules, tests written without Windows | same |
| `node/internal/tools/connectors_windows.go` | the secret file check (regular file, not a link) | a connector with its secret file, then with a link |
| `node/internal/inputhelper/inputhelper.go` | the Windows input helper | the input helper's log after a console login |
| `node/internal/inputhelper/pipe_windows.go` | everything: the scheduled task, the pipe and its server check | same check |
| `node/internal/deskhelper/client_windows.go` | the pipe dial and the server check of the desktop helper | a desktop read from the hub |
| `docs/INSTALL-NODE.md` | the Windows read setup (minidump ACL, groups), host file reading, the Unraid snapshot, the dev workshop, the firewall rule, the service restart after moving the hub | follow each marked section once on a real machine |

## 4. Windows desktop client and helper

| File | Unverified | Live check |
|---|---|---|
| `desktop/src-tauri/src/overlay.rs` | one window per screen with different DPI, the screen of the mouse, the rebuild after sleep, staying up for a screenshot tool and taking the focus back (#843), staying up while a program on a screen without overlay has the focus (`wm_win::foreground_centre`), the empty frame before the window is hidden (`hide_unseen`) | two screens with different scaling; sleep and wake; overlay up, Win+Shift+S, capture, overlay still there, then Alt+Tab hides it; choose a file in the overlay (Development, Releases): the overlay stays behind the dialog, Esc cancels only the dialog, after choosing or cancelling Esc hides the overlay again; with the dialog open, Alt+Tab to another program hides the overlay; overlay on the main screen only, click a program on the second screen: overlay stays, the program keeps the keys (Esc too), a click back into the overlay works, then a click on a program on the main screen hides it; with the ASCII theme, hide the overlay by the key, by Esc, by Alt+Tab and by a link that opens the browser, on one screen and on both: it comes back without a flash of the old desktop |
| `desktop/src-tauri/src/wm_win.rs` | everything (type-checked without Windows) | move, tile and focus program windows |
| `desktop/src-tauri/src/arrange_win.rs` | everything (type-checked without Windows) | the arranger with several windows |
| `desktop/src-tauri/src/devtools.rs` | WebView2 reading its extra browser arguments | open the dev tools in a debug build |
| `desktop/src-tauri/src/lib.rs` | the sign-in redirect inside WebView2 | sign in through the identity provider |
| `desktop/src-tauri/src/update.rs` | the download inside WebView2 (its name, a hidden window, no question of its own), renaming the running program, the restart; that other downloads of the overlay (an exported chat) are still shown, since the client now hears of every download | publish a client on Development › Releases and update to it from Settings: it restarts as the new version from the same shortcut, the overlay opens again on the same screen with its windows and takes the keyboard, `<name>.old.exe` is there, no SmartScreen question at the next start; then export a chat from the overlay and find the file |
| `desktop/README.md` | the overlay key, the WebView2 prompts, the arranger, the window fixes | the steps of the README once |
| `desktop/helper/src/win.rs` | everything (type-checked without Windows); that a browser's extension popups are owned windows the frame check sees with their owner (#563); that the walk over a window's controls ends each list with success and no element, so a whole window is answered "clear"; that an element of a read-ahead tree without children answers with success and no list, so an ordinary window's tree is whole; that a Chromium-based program has built its tree 3 seconds after the first look | a desktop read through the helper, also of a Chromium-based program that is not on the browser list (VS Code): its window is listed, not withheld (the first request after its start takes about 3 seconds longer); the tree and a picture of an ordinary window (Settings) and of VS Code; the focus while typing in Settings, in Notepad and in VS Code; one guide step with an extension popup open over the target |
| `desktop/helper/src/capture_win.rs` | everything (type-checked without Windows): `Windows.Graphics.Capture` of one window, the staging copy, the JPEG encoder (#323) | `desktop.capture` of a game or a custom-drawn window with a vision model loaded; a minimised window gives the "no picture" error |
| `desktop/helper/src/guide_win.rs` | everything (type-checked without Windows) | one guide ("show me") from start to end |
| `desktop/helper/src/browser_win.rs` | everything (type-checked without Windows): the browser pipe and its ACL, the client and server program checks, the overlapped reads and writes, naming the browser from `--parent-window` or the programs above the host (#322) | allow a tab in Chrome and in Edge, then `desktop.browser_tabs` and `desktop.browser_page` from the hub |
| `desktop/browser-extension/agent.js` | the extension in a real browser (fake browser API only): the native port keeping the service worker alive, `activeTab` until the tab navigates, the host registration (#322) | same check; then navigate the tab to another site and see the allowance end |
| `web/scripts/overlay-capture.mjs` | attaching to the client's WebView2, the shot of a see-through window | `npm run overlay-capture` |

## 5. Tool node with home lab services

| File | Unverified | Live check |
|---|---|---|
| `node/internal/tools/cap_media.go` | `media.probe` beyond one Unraid host | `media.probe` on files of another host |
| `node/internal/tools/cap_tracks.go` | MKVToolNix on a real media folder (tested with generated files only) | `tracks.list`, one `tracks.edit` and one `tracks.remux` on a copy of a large file; check the time, the quarantine and the file owner |
| `node/internal/jail/jail_linux.go` | the mount namespace on Unraid (shfs folders, initramfs root); tested on a generic Linux only | the checks of `deploy/unraid-plugin/README.md` |
| `deploy/unraid-plugin/README.md` | the plugin as a whole: install, events at array stop, settings page, Docker read proxy through `setpriv` | its "Checks on the first run" |
| `node/internal/tools/cap_mediahistory.go` | the table and column names of the media servers; the read of a running server's WAL database through a read-only folder mount that is no read root (#755) | `media.history` against Plex and Jellyfin, with the Databases folder mounted `:ro` and not in `read_roots`; `files.list` on that folder is refused |
| `node/internal/tools/cap_keycloak.go` | the admin API of a real Keycloak | `keycloak.snapshot`, `keycloak.user` |
| `node/internal/tools/cap_kuma.go` | a running Uptime Kuma | `kuma.monitors` |
| `node/internal/tools/cap_unraid.go` | the columns of Unraid's `var.ini`, `disks.ini` and `diskload.ini` on a real array (parity check, mover, spun-down disks) | `unraid.array` on tools-server |
| `node/internal/tools/cap_omada.go` | the Omada firmware's logs and events | `omada.events`, `omada.alerts`, `omada.audit_logs` |
| `node/internal/tools/cap_omada_topology.go` | the node reading it (the four paths and their shapes were read by hand from a 5.15 controller on 2026-12-22) | `omada.topology` |
| `node/internal/tools/cap_digest_test.go` | the Plex, Jellyfin, Docker and journal line formats of `logs.digest` (placeholder fixtures, D133 §9) | `logs.digest` on a node with each source; live case U7 |
| `node/internal/workshop/docker.go` | reading a watched run's log (needs a readable log driver) | `repo.test` with an idle timeout on the dev node |
| `node/internal/workshop/browser.go` | starting the browser session container | a `browser.audit` run |
| `deploy/workshop/browser/helper.mjs` | the Playwright side of the browser helper; the mockup page (B4) inside the image (run outside the container with a local Chromium: policy, no script, language switch, shot) | same run; then a run of `issue_mockup` on an issue (four pictures in its result) |
| `deploy/workshop/browser/handbook.mjs` | building the GUI and taking the handbook pictures on the dev node (on a cloud machine the image was built and `selftest-handbook.mjs` passed in it with the node's limits: 2 GB, 2 CPUs, 1 GB of `/tmp`, no network, an unprivileged uid; about 1 GB used) | build the image, run `selftest-handbook.mjs` in it as its header says |
| `hub/src/topcoat_hub/handbook_photos.py` | the hub fetching the pictures from a real node while it is idle (fakes only) | with the new image on the dev node, wait 15 idle minutes: the hub's log says "handbook pictures: N stored", and a page of the Handbook shows them |
| `deploy/unraid/topcoat-snapshot.sh` | the cleaned snapshot on a real Unraid host | the first snapshot run |
| `deploy/node-tools/README.md` | the node tools container on its first run | the steps of the README once |
| `deploy/unraid/README.md` | the stack of one node with its parts, its ids and volumes, the move from the two-node layout (#845) | the install, the move and the live checks of the README |
| `deploy/unraid/docker-compose.yml` | the stack file under the Compose Manager plug-in | same as the README |
| `deploy/unraid/docker-compose.restart.yml` | the restart part (#392) as an override under the Compose Manager plug-in, the node's group `2103` | the README's "The restart part" and live check 5 |
| `node/internal/modelrunner/server.go` | llama-server in the model-runner part's container (#845): start through the socket, the relay, suspend and stop | load and unload the embedding model on the Unraid stack; one embedding through the gateway |
| `node/internal/modelrunner/memory.go` | the cgroup v2 memory figures of the part's container | `docker stats` of the part next to the node's memory guard during a load |
| `hub/src/topcoat_hub/message_check.py` | how the workshop reports a Development result | one Development run to its result |
| `scripts/dev/research_ab.py` | node use read from the run's steps | one A/B run with both variants |
| `hub/src/topcoat_hub/blocks/builtin.py` | `FORM_MIN_TPS`, the speed a worker must reach before the form check goes to it (a guess) | one `research_team_workers` run with a CPU worker in the pool; compare its measured tokens per second |

## 6. Voice (resting until the node build with the faster-whisper worker)

| File | Unverified | Live check |
|---|---|---|
| `node/cmd/topcoat-node/main.go` | voice model downloads from the model hub | first start of a voice node |
| `node/internal/voice/dialogue.go` | the warm worker on a GPU; the worker through a node | a live talk on the voice node |
| `node/internal/voice/cli.go` | speak and transcribe through a node | `voice.speak`, `voice.transcribe` |
| `node/internal/voice/reference.go` | how close the clone of a Piper recording sounds | listen to both |
| `node/internal/agent/capability_output_test.go` | real Piper audio through a node | `voice.speak` with Piper |
| `hub/src/topcoat_hub/voice_dialogue.py` | real audio (tests drive a fake) | a live talk |
| `hub/tests/test_voice_frames.py` | real audio from a choppy player (fakes only) | same |
| `hub/tests/test_voice_hold.py` | holding the person's utterance with real audio | same |
| `web/src/voice/audio.ts` | the browser's microphone and the Web Audio parts | a live talk in the browser and in the client |
| `web/src/voice/level.ts` | the speech level threshold with a room microphone | a live talk with a room microphone |

## 7. Reference pages

| File | Unverified | Live check |
|---|---|---|
| `docs/PROTOCOL.md` | `no_host`, `n_cpu_moe` and `kv_cache_type`, the voice reference and warm worker, the input helper log, sleep and wake | the checks of sections 1, 3 and 6 |
