# Spike (e): guides on a real Windows PC (#318)

The guide code (`src/guide.rs`, `src/guide_win.rs`) was written without Windows. This spike checks it on a real PC
before the helper part of #318 merges. About an hour. Nothing is sent anywhere: `--try-guide` runs one guide on
your desktop, without the node and without the hub, and writes a log next to the plan.

## Build

```powershell
cd desktop\helper
cargo build --release
```

## Run

```powershell
.\target\release\topcoat-desktop-helper.exe --try-guide spike\settings-de.json
```

It runs until the guide ends (all steps done, a step lost or timed out, 15 minutes, or `Ctrl+Alt+Esc`). The log is
`spike\settings-de.json.log.jsonl` (one event per line with its time, and the timing of the 200 ms ticks every 5 s);
a plan that is refused or cannot start writes `spike\settings-de.json.error.txt`.

The element names in the plans are **guesses** (German and English Windows 11). When a step ends as
`lost` / `not_found`, read the real names (ask the chat for `desktop.tree` of the Settings window, or use
Accessibility Insights / inspect.exe), fix the plan and run it again. Please send back the fixed plans too.

## What to look at

1. **The frame** (`settings-*.json`): does an orange frame with a dark line "Topcoat › …" sit exactly around
   the target, at 100 %, 150 % and 175 %, and when Settings is moved to the other screen (it should follow within a
   fraction of a second)? Can you click through it? Does it stay off the taskbar and Alt+Tab? Does it hide when
   another window covers the target, when Settings is minimised, and when a Topcoat window or a password manager
   is in front?
2. **Settings** (`settings-*.json`): step 1 and 2 wait for the night-light toggle (on, then off); step 3 opens
   "About" and waits until you navigated to Display. How long after your click does the log show `done` (the
   `t_ms` difference to what you saw)? Does `ms-settings:` reuse an open Settings window or open a second one?
3. **An Electron app** (`vscode.json`, VS Code open): is the target found at all (Electron builds its tree late),
   and is `selected` seen when you open the Extensions view?
4. **Screenshots**: take one with Win+Shift+S and one with the Snipping Tool while the frame shows: the frame
   should **not** be in them (`WDA_EXCLUDEFROMCAPTURE`).
5. **The stop key**: does `Ctrl+Alt+Esc` end the guide (`stopped`, `stop_key`), also while another app has focus?
6. **Explorer** (`explorer.json`): does Explorer open with `C:\Windows\win.ini` selected (one window, no
   prompt)? The guide itself ends after 30 s.

## What to send back (through the notes)

The `.log.jsonl` files, the fixed plans, and a line per point above (works / does not, with what you saw). No
screenshots of your desktop needed; a description is enough.
