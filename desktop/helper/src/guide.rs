//! Guides (D131, #318): steps the person does themselves, shown on their screen.
//!
//! A guide is a fixed plan the person confirmed on one card ("Show me"). The helper opens a place
//! (a Settings page of `proto/desktop/settings-pages.json`, or a local file in Explorer), draws a
//! click-through frame around the step's target with the step's line, and moves on when it sees
//! the expected change. It changes nothing in any app. This file is the part without Windows: the
//! plan and its checks (the same as the hub's and the node's, `proto/desktop/guide-cases.json`),
//! the command a place is opened with, and the state machine a tick drives. `guide_win.rs` reads
//! the screen for it and draws the frame.

use std::sync::{Mutex, OnceLock};
use std::time::Instant;

use serde::{Deserialize, Serialize};

use crate::protocol::{Bounds, Window, EARLY};
use crate::rules::Rules;

const PAGES_JSON: &str = include_str!("../../../proto/desktop/settings-pages.json");

pub const MAX_STEPS: usize = 12;
/// A guide ends after this long in any case.
pub const GUIDE_MS: u64 = 15 * 60 * 1000;
/// A guide nobody asks about stops: the node decides again on every window only when it reads the
/// guide's events, so after a hub restart or a lost watcher the guide must not run on alone. The
/// hub asks about once a second.
pub const UNWATCHED_MS: u64 = 10_000;
const DEFAULT_TIMEOUT_S: u32 = 120;
/// A target that cannot be found for this long is lost.
const LOST_MS: u64 = 5000;
/// A step that opens a place gives the place this long to come up before its target can be lost.
const OPEN_GRACE_MS: u64 = 10_000;
/// The height of the strip at a window's lower edge that points at an off-screen target.
const DOWN_STRIP: i32 = 48;
/// A step that opens a place counts its expected change only once the open took effect: its
/// element was missing once or is another one (another page), or after this long (a place that
/// was open already and stays as it is).
const OPEN_SETTLE_MS: u64 = 5000;
/// How deep a path may reach below its window: this many levels per part of the path, shared by
/// the parts (a deep first part leaves less for the next). Wrapper panes and groups without a
/// name do not count (spike e: VSCodium's activity bar tab is 12 levels down, 6 of them unnamed
/// panes; the document between them is named after the open file, so a plan cannot name it).
pub const DEPTH_PER_PART: usize = 8;

// ---- the plan -------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub v: u32,
    pub steps: Vec<Step>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Step {
    #[serde(default)]
    pub open: Option<Open>,
    pub target: Target,
    pub say: String,
    pub expect: Expect,
    #[serde(default)]
    pub timeout_s: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WindowRef {
    pub process: String,
    pub class: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PathPart {
    pub control_type: String,
    pub name: String,
}

/// An element by its path of (control type, name) from the window's children down, plus its
/// automation id where it has one. Never a handle or coordinates.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Target {
    pub window: WindowRef,
    pub path: Vec<PathPart>,
    #[serde(default)]
    pub automation_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Open {
    Settings { page: String },
    ExplorerSelect { path: String },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum OnOff {
    On,
    Off,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Expect {
    /// What appears is named: the step's own target is there already when the step starts.
    Appears {
        target: Target,
    },
    Gone {
        #[serde(default)]
        target: Option<Target>,
    },
    Selected {
        #[serde(default)]
        target: Option<Target>,
    },
    Expanded {
        #[serde(default)]
        target: Option<Target>,
    },
    Focused {
        #[serde(default)]
        target: Option<Target>,
    },
    Toggled {
        state: OnOff,
        #[serde(default)]
        target: Option<Target>,
    },
    Window {
        window: WindowRef,
    },
}

impl Expect {
    /// The element this change is about (`None` for a window), its step's own when left out.
    fn target<'a>(&'a self, own: &'a Target) -> Option<&'a Target> {
        match self {
            Expect::Appears { target } => Some(target),
            Expect::Gone { target }
            | Expect::Selected { target }
            | Expect::Expanded { target }
            | Expect::Focused { target }
            | Expect::Toggled { target, .. } => Some(target.as_ref().unwrap_or(own)),
            Expect::Window { .. } => None,
        }
    }
}

/// Why a plan is refused: the codes of `proto/desktop/guide-cases.json`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Refusal {
    pub code: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub step: Option<usize>,
}

fn refused(code: &'static str, step: Option<usize>) -> Refusal {
    Refusal { code, step }
}

#[derive(Debug, Clone, Deserialize)]
struct Page {
    page: String,
}

#[derive(Debug, Deserialize)]
struct PagesFile {
    pages: Vec<Page>,
}

fn pages() -> &'static [String] {
    static PAGES: OnceLock<Vec<String>> = OnceLock::new();
    PAGES.get_or_init(|| {
        let f: PagesFile =
            serde_json::from_str(PAGES_JSON).expect("proto/desktop/settings-pages.json is valid");
        f.pages.into_iter().map(|p| p.page).collect()
    })
}

fn chars_between(s: &str, min: usize, max: usize) -> bool {
    let n = s.chars().count();
    (min..=max).contains(&n)
}

fn process_ok(p: &str) -> bool {
    let n = p.chars().count();
    if !(5..=64).contains(&n) || !p.to_lowercase().ends_with(".exe") {
        return false;
    }
    let stem: String = p.chars().take(n - 4).collect();
    !stem
        .chars()
        .any(|c| (c as u32) < 0x20 || "\\/:*?\"<>|".contains(c))
}

fn window_ok(w: &WindowRef) -> bool {
    process_ok(&w.process) && chars_between(&w.class, 1, 128)
}

fn target_ok(t: &Target) -> bool {
    window_ok(&t.window)
        && (1..=16).contains(&t.path.len())
        && t.path.iter().all(|p| {
            chars_between(&p.control_type, 1, 32)
                && p.control_type.chars().all(|c| c.is_ascii_alphabetic())
                && p.name.chars().count() <= 200
        })
        && t.automation_id
            .as_deref()
            .is_none_or(|a| chars_between(a, 1, 128))
}

fn step_ok(s: &Step) -> bool {
    let open_ok = match &s.open {
        None => true,
        Some(Open::Settings { page }) => {
            chars_between(page, 1, 64)
                && page
                    .chars()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
        }
        Some(Open::ExplorerSelect { path }) => chars_between(path, 3, 260),
    };
    let expect_ok = match &s.expect {
        Expect::Window { window } => window_ok(window),
        e => e.target(&s.target).is_some_and(target_ok),
    };
    open_ok
        && target_ok(&s.target)
        && chars_between(&s.say, 1, 120)
        && !s.say.chars().any(hidden_or_control)
        && expect_ok
        && s.timeout_s.is_none_or(|t| (5..=600).contains(&t))
}

/// A control character (C0, C1), a line or paragraph separator, or a format character (Unicode
/// 15.1 category Cf: zero-width, bidirectional, soft hyphen, invisible operators, tags): a step's
/// line must read on the screen as it reads on the card. The same set as the schema's `say`
/// pattern (proto/desktop/guide.schema.json).
fn hidden_or_control(c: char) -> bool {
    const HIDDEN: &[(u32, u32)] = &[
        (0x0000, 0x001f),
        (0x007f, 0x009f),
        (0x00ad, 0x00ad),
        (0x0600, 0x0605),
        (0x061c, 0x061c),
        (0x06dd, 0x06dd),
        (0x070f, 0x070f),
        (0x0890, 0x0891),
        (0x08e2, 0x08e2),
        (0x180e, 0x180e),
        (0x200b, 0x200f),
        (0x2028, 0x202e),
        (0x2060, 0x206f),
        (0xfeff, 0xfeff),
        (0xfff9, 0xfffb),
        (0x110bd, 0x110bd),
        (0x110cd, 0x110cd),
        (0x13430, 0x1343f),
        (0x1bca0, 0x1bca3),
        (0x1d173, 0x1d17a),
        (0xe0001, 0xe0001),
        (0xe0020, 0xe007f),
    ];
    let n = c as u32;
    HIDDEN.iter().any(|&(lo, hi)| (lo..=hi).contains(&n))
}

/// A plain absolute path on a drive letter: no UNC or device path (Windows would send the
/// person's NTLM hash to a server), no stream, no wildcard, no quote or comma (they would break
/// `explorer.exe /select,"…"`), no `.`/`..` and no segment Windows would rename (a trailing dot or
/// space). That the drive is a local fixed one and the file exists is checked on the machine.
pub fn local_path_ok(path: &str) -> bool {
    let b = path.as_bytes();
    if path.chars().count() > 260
        || b.len() < 3
        || !b[0].is_ascii_alphabetic()
        || b[1] != b':'
        || b[2] != b'\\'
    {
        return false;
    }
    let rest = &path[3..];
    if rest
        .chars()
        .any(|c| (c as u32) < 0x20 || "\"*?<>|,/:".contains(c))
    {
        return false;
    }
    rest.is_empty()
        || rest.split('\\').all(|s| {
            !(s.is_empty() || s == "." || s == ".." || s.ends_with(['.', ' ']) || device_name(s))
        })
}

/// A name Windows keeps for a device in every folder (`NUL`, `COM1`), also with an extension
/// (`NUL.txt`) and spaces before it (`aux .txt`): Explorer would open the device, not a file.
fn device_name(segment: &str) -> bool {
    let stem = segment
        .split('.')
        .next()
        .unwrap_or("")
        .trim_end_matches(' ')
        .to_uppercase();
    if matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL") {
        return true;
    }
    let mut chars = stem.chars();
    let prefix: String = chars.by_ref().take(3).collect();
    let digit: Vec<char> = chars.collect();
    (prefix == "COM" || prefix == "LPT")
        && digit.len() == 1
        && matches!(digit[0], '1'..='9' | '\u{b9}' | '\u{b2}' | '\u{b3}')
}

fn windows_of(step: &Step) -> Vec<&WindowRef> {
    let mut out = vec![&step.target.window];
    match &step.expect {
        Expect::Window { window } => out.push(window),
        e => {
            if let Some(t) = e.target(&step.target) {
                out.push(&t.window);
            }
        }
    }
    out
}

/// Checks a plan with the rules the hub and the node use too.
pub fn check(value: &serde_json::Value, rules: &Rules) -> Result<Plan, Refusal> {
    let plan: Plan =
        serde_json::from_value(value.clone()).map_err(|_| refused("invalid_plan", None))?;
    if plan.v != 1
        || plan.steps.is_empty()
        || plan.steps.len() > MAX_STEPS
        || !plan.steps.iter().all(step_ok)
    {
        return Err(refused("invalid_plan", None));
    }
    for (i, step) in plan.steps.iter().enumerate() {
        match &step.open {
            Some(Open::Settings { page }) if !pages().contains(page) => {
                return Err(refused("unknown_page", Some(i)))
            }
            Some(Open::ExplorerSelect { path }) if !local_path_ok(path) => {
                return Err(refused("bad_path", Some(i)))
            }
            _ => {}
        }
        for w in windows_of(step) {
            if let Some(code) = rules.guide_refusal(&w.process) {
                return Err(refused(code, Some(i)));
            }
        }
    }
    Ok(plan)
}

/// How a place is opened. The helper builds it; the plan never carries a URI or a command line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Launch {
    /// `ShellExecuteW("open", uri)`; only ever `ms-settings:<page of the list>`.
    Uri(String),
    /// `explorer.exe /select,"<path>"`, after the machine-side checks of the path.
    ExplorerSelect(String),
}

pub fn launch(open: &Open) -> Launch {
    match open {
        Open::Settings { page } => Launch::Uri(format!("ms-settings:{page}")),
        Open::ExplorerSelect { path } => Launch::ExplorerSelect(path.clone()),
    }
}

/// The command line Explorer is started with (its program path is the system's, not a search).
pub fn explorer_args(path: &str) -> String {
    format!("explorer.exe /select,\"{path}\"")
}

// ---- the state machine ----------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Active,
    Done,
    Timeout,
    Lost,
    Skipped,
    Stopped,
}

/// The facts of a target's window that the node decides on again.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct WindowFacts {
    pub process: String,
    pub class: String,
    pub title: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub app_id: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub private_check: String,
}

impl From<&Window> for WindowFacts {
    fn from(w: &Window) -> Self {
        WindowFacts {
            process: w.process.clone(),
            class: w.class.clone(),
            title: w.title.chars().take(300).collect(),
            app_id: w.app_id.clone(),
            private_check: w.private_check.clone(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Event {
    pub n: u64,
    pub step: usize,
    pub state: State,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<&'static str>,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub offscreen: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub window: Option<WindowFacts>,
}

/// What the helper sees of an element now.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Seen {
    pub bounds: Bounds,
    /// its window is shown on this desktop (not minimised, not cloaked)
    pub visible: bool,
    /// scrolled out of view (`IsOffscreen`)
    pub offscreen: bool,
    pub toggled: Option<bool>,
    pub selected: bool,
    pub expanded: bool,
    pub focused: bool,
    /// which element this is (UI Automation's runtime id): a page that replaced the one shown
    /// has new elements even where they carry the same name; empty when unknown
    pub key: String,
}

/// A window whose second check is not decided yet: neither there nor gone, the guide waits for it.
fn undecided(w: &Option<Window>) -> bool {
    w.as_ref().is_some_and(|w| w.private_check == EARLY)
}

/// The screen as a guide needs it. `guide_win.rs` reads it through UI Automation; tests fake it.
pub trait Screen {
    /// The top-level window of this program and class (the first in z-order) as `windows` lists
    /// it, with the second check for private windows filled in where the rules want it.
    fn window(&self, w: &WindowRef) -> Option<Window>;
    /// The element in that window now. `rules` are the guide's own (the helper's plus the
    /// request's deny list): an element of a program they withhold is not found.
    fn find(&self, window: &Window, t: &Target, rules: &Rules) -> Option<Seen>;
    /// The top-level windows on screen whose bounds meet `area`, as `windows` lists them (in
    /// z-order, the front one first), with the second check for private windows filled in where
    /// the rules want it.
    fn windows_over(&self, area: &Bounds) -> Vec<Window>;
    /// The window in front; `None` when it cannot be named (elevated, the secure desktop).
    fn foreground(&self) -> Option<Window>;
    /// Does another window cover this point of the window?
    fn covered(&self, window: &Window, x: i32, y: i32) -> bool;
}

/// What the frame shows after a tick.
#[derive(Debug, Clone, PartialEq)]
pub enum Draw {
    Hidden,
    /// A frame around `bounds` with the step's line; `down`: the target is below the window's
    /// visible part, the frame is a strip at its lower edge that points down.
    Frame {
        bounds: Bounds,
        say: String,
        down: bool,
    },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Tick {
    pub draw: Draw,
    pub launch: Option<Launch>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Control {
    Stop,
    Skip,
}

pub struct Guide {
    pub id: String,
    plan: Plan,
    rules: Rules,
    step: usize,
    started: u64,
    step_started: u64,
    opened: bool,
    /// the step's open took effect (always for a step without one)
    settled: bool,
    /// the key of the expected element as it was when the step's place was opened
    before_open: Option<String>,
    missing_since: Option<u64>,
    window_seen: bool,
    gone_ticks: u32,
    offscreen: bool,
    events: Vec<Event>,
    ended: bool,
    /// when its events were last asked for (`guide_status`)
    asked: u64,
    /// a pipe request is being answered: the pipe serves one at a time, so a watcher's
    /// `guide_status` waits behind it and the guide is not unwatched meanwhile
    serving: bool,
}

impl Guide {
    pub fn new(id: String, plan: Plan, rules: Rules, now: u64) -> Guide {
        let mut g = Guide {
            id,
            plan,
            rules,
            step: 0,
            started: now,
            step_started: now,
            opened: false,
            settled: false,
            before_open: None,
            missing_since: None,
            window_seen: false,
            gone_ticks: 0,
            offscreen: false,
            events: Vec::new(),
            ended: false,
            asked: now,
            serving: false,
        };
        g.push(State::Active, None, None);
        g
    }

    pub fn ended(&self) -> bool {
        self.ended
    }

    /// The events after counter `after` (events are numbered from 1).
    pub fn events_after(&self, after: u64) -> Vec<Event> {
        self.events
            .iter()
            .filter(|e| e.n > after)
            .cloned()
            .collect()
    }

    fn push(&mut self, state: State, reason: Option<&'static str>, window: Option<&Window>) {
        let n = self.events.len() as u64 + 1;
        self.events.push(Event {
            n,
            step: self.step,
            state,
            reason,
            offscreen: state == State::Active && self.offscreen,
            window: window.map(WindowFacts::from),
        });
    }

    fn end(&mut self, state: State, reason: Option<&'static str>, window: Option<&Window>) {
        if !self.ended {
            self.push(state, reason, window);
            self.ended = true;
        }
    }

    fn advance(&mut self, now: u64) {
        self.step += 1;
        if self.step >= self.plan.steps.len() {
            self.step = self.plan.steps.len() - 1;
            self.ended = true;
            return;
        }
        self.step_started = now;
        self.opened = false;
        self.settled = false;
        self.before_open = None;
        self.missing_since = None;
        self.window_seen = false;
        self.gone_ticks = 0;
        self.offscreen = false;
        self.push(State::Active, None, None);
    }

    pub fn control(&mut self, what: Control, now: u64) {
        if self.ended {
            return;
        }
        match what {
            Control::Stop => self.end(State::Stopped, Some("stopped"), None),
            Control::Skip => {
                self.push(State::Skipped, None, None);
                self.advance(now);
            }
        }
    }

    /// The person pressed the stop key.
    pub fn stop_key(&mut self) {
        self.end(State::Stopped, Some("stop_key"), None);
    }

    /// Opening the step's place failed (Settings did not start, a path that is not a local file).
    pub fn open_failed(&mut self) {
        self.end(State::Lost, Some("open_failed"), None);
    }

    /// Has the step's open taken effect, now that its expected element is `key` (`None`: not
    /// there)? `launching`: the place is opened after this tick, so what is seen now is the
    /// screen before it (spike e: `ms-settings:` reuses the open Settings window, which showed
    /// the old page with the expected text for a moment).
    fn settle(&mut self, key: Option<String>, launching: bool, now: u64) -> bool {
        if self.settled || self.plan.steps[self.step].open.is_none() {
            self.settled = true;
        } else if launching {
            self.before_open = key;
        } else if key.is_none()
            || key.is_some_and(|k| !k.is_empty() && Some(&k) != self.before_open.as_ref())
            || now.saturating_sub(self.step_started) >= OPEN_SETTLE_MS
        {
            self.settled = true;
        }
        self.settled
    }

    /// Is the step's expected change there?
    fn met(&mut self, screen: &dyn Screen, launching: bool, now: u64) -> bool {
        let step = &self.plan.steps[self.step];
        if let Expect::Window { window } = &step.expect {
            let found = screen.window(window);
            if undecided(&found) {
                return false;
            }
            let found = found.filter(|w| !self.rules.window_withheld(w));
            let key = found.as_ref().map(|w| w.handle.clone());
            return self.settle(key, launching, now) && found.is_some();
        }
        let Some(t) = step.expect.target(&step.target).cloned() else {
            return false;
        };
        let window = screen.window(&t.window);
        if undecided(&window) {
            self.gone_ticks = 0; // it is there: the empty reads before it do not count
            return false;
        }
        let seen = window
            .filter(|w| !self.rules.window_withheld(w))
            .and_then(|w| screen.find(&w, &t, &self.rules));
        if !self.settle(seen.as_ref().map(|s| s.key.clone()), launching, now) {
            return false;
        }
        let step = &self.plan.steps[self.step];
        match (&step.expect, seen) {
            (Expect::Gone { .. }, None) => {
                // two reads in a row: one empty read is not yet a change
                self.gone_ticks += 1;
                self.gone_ticks >= 2
            }
            (Expect::Gone { .. }, Some(_)) => {
                self.gone_ticks = 0;
                false
            }
            (_, None) => false,
            (Expect::Appears { .. }, Some(_)) => true,
            (Expect::Selected { .. }, Some(s)) => s.selected,
            (Expect::Expanded { .. }, Some(s)) => s.expanded,
            (Expect::Focused { .. }, Some(s)) => s.focused,
            (Expect::Toggled { state, .. }, Some(s)) => s.toggled == Some(*state == OnOff::On),
            (Expect::Window { .. }, Some(_)) => false,
        }
    }

    pub fn tick(&mut self, now: u64, screen: &dyn Screen) -> Tick {
        let mut tick = self.tick_inner(now, screen);
        if self.ended {
            // a guide that ended in this tick (its window withheld, a timeout) opens nothing more
            tick.launch = None;
        }
        tick
    }

    /// A pipe request starts (`on`) or ends: a long one (a tree read waiting on a slow program)
    /// holds up the watcher's next `guide_status`, so its time does not count as unwatched.
    pub fn serving(&mut self, on: bool, now: u64) {
        self.serving = on;
        self.asked = self.asked.max(now);
    }

    fn tick_inner(&mut self, now: u64, screen: &dyn Screen) -> Tick {
        let hidden = |launch| Tick {
            draw: Draw::Hidden,
            launch,
        };
        if self.ended {
            return hidden(None);
        }
        if now.saturating_sub(self.started) >= GUIDE_MS {
            self.end(State::Stopped, Some("expired"), None);
            return hidden(None);
        }
        if !self.serving && now.saturating_sub(self.asked) >= UNWATCHED_MS {
            self.end(State::Stopped, Some("unwatched"), None);
            return hidden(None);
        }
        let mut launch = None;
        if !self.opened {
            self.opened = true;
            launch = self.plan.steps[self.step].open.as_ref().map(self::launch);
        }
        let step = self.plan.steps[self.step].clone();
        let window = screen.window(&step.target.window);
        if undecided(&window) {
            return hidden(launch);
        }
        if let Some(w) = &window {
            if self.rules.window_withheld(w) {
                self.end(State::Lost, Some("withheld"), Some(w));
                return hidden(launch);
            }
            if !self.window_seen {
                // the step's first sight of its window: the node decides on it again (its rules,
                // its deny list) while the frame is up, not only when the step ends
                self.window_seen = true;
                self.push(State::Active, None, Some(w));
            }
        }
        let seen = window
            .as_ref()
            .and_then(|w| screen.find(w, &step.target, &self.rules));
        if self.met(screen, launch.is_some(), now) {
            self.push(State::Done, None, window.as_ref());
            self.advance(now);
            return hidden(launch);
        }
        let timeout = u64::from(step.timeout_s.unwrap_or(DEFAULT_TIMEOUT_S)) * 1000;
        if now.saturating_sub(self.step_started) >= timeout {
            self.end(State::Timeout, None, window.as_ref());
            return hidden(launch);
        }
        let (Some(w), Some(s)) = (window, seen) else {
            let since = *self.missing_since.get_or_insert(now);
            let grace = if step.open.is_some() {
                OPEN_GRACE_MS
            } else {
                LOST_MS
            };
            if now.saturating_sub(since) >= LOST_MS
                && now.saturating_sub(self.step_started) >= grace
            {
                let reason = if self.window_seen && screen.window(&step.target.window).is_none() {
                    "window_closed"
                } else {
                    "not_found"
                };
                self.end(State::Lost, Some(reason), None);
            }
            return hidden(launch);
        };
        self.missing_since = None;
        if s.offscreen != self.offscreen {
            self.offscreen = s.offscreen;
            self.push(State::Active, None, Some(&w));
        }
        let front = screen.foreground();
        if !s.visible || !front.is_some_and(|f| self.rules.frame_allowed_over(&f)) {
            return hidden(launch);
        }
        let frame = if s.offscreen {
            let b = &w.bounds;
            Bounds {
                x: b.x,
                y: b.y + b.h - DOWN_STRIP,
                w: b.w,
                h: DOWN_STRIP,
            }
        } else {
            s.bounds.clone()
        };
        // the frame and its line are drawn over whatever is there: never over a window the rules
        // withhold (an elevated one counts: its program is unknown) where it can be seen
        if over_withheld(
            &w,
            &reach(&frame),
            &screen.windows_over(&reach(&frame)),
            &self.rules,
        ) {
            return hidden(launch);
        }
        let draw = if s.offscreen {
            let b = &w.bounds;
            Draw::Frame {
                bounds: Bounds {
                    x: b.x,
                    y: b.y + b.h - DOWN_STRIP,
                    w: b.w,
                    h: DOWN_STRIP,
                },
                say: step.say.clone(),
                down: true,
            }
        } else if screen.covered(&w, s.bounds.x + s.bounds.w / 2, s.bounds.y + s.bounds.h / 2) {
            Draw::Hidden
        } else {
            Draw::Frame {
                bounds: s.bounds.clone(),
                say: step.say.clone(),
                down: false,
            }
        };
        Tick { draw, launch }
    }
}

/// Where the frame may draw for a target at `b`: its border, and its line under or over it at any
/// screen scale (the line is at most 640 px at 96 dpi, so up to 1600 px at 250 %, and about 40 px
/// high at 100 %). Generous on purpose: a frame hidden too often is a nuisance, one drawn over a
/// withheld window shows its place.
pub fn reach(b: &Bounds) -> Bounds {
    const SIDE: i32 = 32;
    const LINE_H: i32 = 128;
    const LINE_W: i32 = 1664;
    Bounds {
        x: b.x - SIDE,
        y: b.y - SIDE - LINE_H,
        w: (b.w + 2 * SIDE).max(LINE_W),
        h: b.h + 2 * (SIDE + LINE_H),
    }
}

/// Do two rectangles share any pixel?
pub fn meets(a: &Bounds, b: &Bounds) -> bool {
    a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
}

/// Is `inner` wholly inside `outer`?
fn inside(inner: &Bounds, outer: &Bounds) -> bool {
    inner.x >= outer.x
        && inner.y >= outer.y
        && inner.x + inner.w <= outer.x + outer.w
        && inner.y + inner.h <= outer.y + outer.h
}

/// The pixels two rectangles share (only meaningful where they `meet`).
fn overlap(a: &Bounds, b: &Bounds) -> Bounds {
    let (x, y) = (a.x.max(b.x), a.y.max(b.y));
    Bounds {
        x,
        y,
        w: (a.x + a.w).min(b.x + b.w) - x,
        h: (a.y + a.h).min(b.y + b.h) - y,
    }
}

/// Would a frame reaching `area` around an element of `target` be drawn over a window the frame
/// must not cover ([`Rules::frame_withheld`], the same rule as for the window in front) where
/// that window can be seen? `over` are the windows meeting `area`, the front one first. A
/// withheld window above the target counts wherever it meets the area; one behind it only where
/// the area leaves the target window (spike e: a maximised browser behind everything kept almost
/// every frame hidden). When the target is not in the list, every window counts as above it.
pub fn over_withheld(target: &Window, area: &Bounds, over: &[Window], rules: &Rules) -> bool {
    let at = over.iter().position(|o| o.handle == target.handle);
    over.iter().enumerate().any(|(i, o)| {
        if Some(i) == at || !rules.frame_withheld(o) {
            return false;
        }
        let behind = at.is_some_and(|t| i > t);
        !behind || !inside(&overlap(&o.bounds, area), &target.bounds)
    })
}

/// Walks a path of `parts` parts from `root`: `next(element, part, depth_left)` finds the next
/// part below the previous one and says how deep it was. The parts share
/// `DEPTH_PER_PART * parts` levels.
pub fn walk_path<N>(
    root: N,
    parts: usize,
    mut next: impl FnMut(&N, usize, usize) -> Option<(N, usize)>,
) -> Option<N> {
    let mut current = root;
    let mut left = DEPTH_PER_PART * parts;
    for part in 0..parts {
        let (found, used) = next(&current, part, left)?;
        current = found;
        left = left.saturating_sub(used);
    }
    Some(current)
}

/// The breadth-first search for the next part of a path below `top`, the nearest match first:
/// `children` lists an element's children, `cost` is 0 for a level that does not count toward
/// `depth` (a wrapper without a name) and 1 otherwise, `matches` names the part, `by_id` the
/// fallback (the first match by automation id, for a path's last part). At most `max_seen`
/// elements are looked at. Returns the element and the depth it was found at.
pub fn search_below<N: Clone>(
    top: &N,
    depth: usize,
    max_seen: usize,
    children: impl Fn(&N) -> Vec<N>,
    cost: impl Fn(&N) -> usize,
    matches: impl Fn(&N) -> bool,
    by_id: impl Fn(&N) -> bool,
) -> Option<(N, usize)> {
    let mut queue = std::collections::VecDeque::from([(top.clone(), 0usize)]);
    let mut seen = 0usize;
    let mut fallback = None;
    while let Some((e, d)) = queue.pop_front() {
        if d >= depth {
            continue;
        }
        for c in children(&e) {
            seen += 1;
            if seen > max_seen {
                return fallback;
            }
            let cd = d + cost(&c);
            if matches(&c) {
                return Some((c, cd));
            }
            if fallback.is_none() && by_id(&c) {
                fallback = Some((c.clone(), cd));
            }
            queue.push_back((c, cd));
        }
    }
    fallback
}

// ---- the guides of this session -------------------------------------------------------------

/// The guide of this session (one at a time), shared by the pipe and the thread that draws. The
/// last guide stays after it ended, so its final events can still be read.
pub struct Guides {
    epoch: Instant,
    prefix: String,
    slot: Mutex<Slot>,
    /// how long the drawing thread's ticks take (count, total ms, longest ms), for the spike
    ticks: Mutex<(u64, u64, u64)>,
}

#[derive(Default)]
struct Slot {
    count: u64,
    current: Option<Guide>,
}

/// What `guide_status` answers: the events after `after`, and whether the guide is over.
pub type Status = (Vec<Event>, bool);

impl Guides {
    /// `prefix` keeps ids apart across restarts of the helper (its start time).
    pub fn new(prefix: String) -> Guides {
        Guides {
            epoch: Instant::now(),
            prefix,
            slot: Mutex::new(Slot::default()),
            ticks: Mutex::new((0, 0, 0)),
        }
    }

    /// Notes how long one tick took (reading the screen, deciding, drawing).
    pub fn record_tick(&self, ms: u64) {
        let mut t = self.ticks.lock().unwrap_or_else(|e| e.into_inner());
        *t = (t.0 + 1, t.1 + ms, t.2.max(ms));
    }

    /// (ticks, mean ms, longest ms) so far.
    pub fn tick_stats(&self) -> (u64, u64, u64) {
        let t = *self.ticks.lock().unwrap_or_else(|e| e.into_inner());
        (t.0, t.1.checked_div(t.0).unwrap_or(0), t.2)
    }

    pub fn now(&self) -> u64 {
        self.epoch.elapsed().as_millis() as u64
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Slot> {
        self.slot.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Starts a checked plan; refused while another guide runs.
    pub fn start(&self, plan: Plan, rules: Rules) -> Result<String, String> {
        let now = self.now();
        let mut slot = self.lock();
        if slot.current.as_ref().is_some_and(|g| !g.ended()) {
            return Err("a guide is running; stop it first".into());
        }
        slot.count += 1;
        let id = format!("{}-{}", self.prefix, slot.count);
        slot.current = Some(Guide::new(id.clone(), plan, rules, now));
        Ok(id)
    }

    /// `None`: no such guide (another id, or the helper restarted).
    /// Asking keeps the guide alive ([`UNWATCHED_MS`]).
    pub fn status(&self, id: &str, after: u64) -> Option<Status> {
        let now = self.now();
        let mut slot = self.lock();
        let g = slot.current.as_mut().filter(|g| g.id == id)?;
        g.asked = now;
        Some((g.events_after(after), g.ended()))
    }

    /// Around every pipe request ([`Guide::serving`]).
    pub fn serving(&self, on: bool) {
        let now = self.now();
        if let Some(g) = self.lock().current.as_mut() {
            g.serving(on, now);
        }
    }

    pub fn control(&self, id: &str, what: Control) -> bool {
        let now = self.now();
        let mut slot = self.lock();
        match slot.current.as_mut().filter(|g| g.id == id) {
            Some(g) => {
                g.control(what, now);
                true
            }
            None => false,
        }
    }

    /// Runs `f` on the running guide, if there is one (the drawing thread's tick).
    pub fn with_running<T>(&self, f: impl FnOnce(&mut Guide) -> T) -> Option<T> {
        let mut slot = self.lock();
        slot.current.as_mut().filter(|g| !g.ended()).map(f)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::CLEAR;
    use std::cell::RefCell;
    use std::collections::HashMap;

    #[derive(Deserialize)]
    struct Cases {
        plans: Vec<PlanCase>,
        paths: Vec<PathCase>,
    }

    #[derive(Deserialize)]
    struct PlanCase {
        why: String,
        plan: serde_json::Value,
        error: Option<String>,
        #[serde(default)]
        step: Option<usize>,
        #[serde(default)]
        deny: Vec<String>,
    }

    #[derive(Deserialize)]
    struct PathCase {
        why: String,
        path: String,
        ok: bool,
    }

    fn cases() -> Cases {
        serde_json::from_str(include_str!("../../../proto/desktop/guide-cases.json")).unwrap()
    }

    #[test]
    fn the_shared_plan_cases() {
        for c in cases().plans {
            let got = check(&c.plan, &Rules::new(&c.deny));
            match (&c.error, got) {
                (None, Ok(_)) => {}
                (Some(code), Err(r)) => {
                    assert_eq!((r.code, r.step), (code.as_str(), c.step), "{}", c.why)
                }
                (want, got) => panic!("{}: want {want:?}, got {got:?}", c.why),
            }
        }
    }

    #[test]
    fn the_spike_plans_pass_the_check() {
        for (name, raw) in [
            ("settings-de", include_str!("../spike/settings-de.json")),
            ("settings-en", include_str!("../spike/settings-en.json")),
            ("explorer", include_str!("../spike/explorer.json")),
            ("vscode", include_str!("../spike/vscode.json")),
        ] {
            let v: serde_json::Value = serde_json::from_str(raw).unwrap();
            assert!(check(&v, &Rules::new(&[])).is_ok(), "{name}");
        }
    }

    #[test]
    fn the_shared_path_cases() {
        for c in cases().paths {
            assert_eq!(local_path_ok(&c.path), c.ok, "{}", c.why);
        }
    }

    #[test]
    fn a_place_is_opened_by_a_command_the_helper_builds() {
        let settings = Open::Settings {
            page: "display".into(),
        };
        assert_eq!(launch(&settings), Launch::Uri("ms-settings:display".into()));
        assert_eq!(
            explorer_args("C:\\Users\\Public\\a b.txt"),
            "explorer.exe /select,\"C:\\Users\\Public\\a b.txt\""
        );
    }

    // ---- the state machine, on a fake screen ----

    const SETTINGS: &str = "SystemSettings.exe";

    fn target(name: &str) -> Target {
        Target {
            window: WindowRef {
                process: SETTINGS.into(),
                class: "ApplicationFrameWindow".into(),
            },
            path: vec![PathPart {
                control_type: "ListItem".into(),
                name: name.into(),
            }],
            automation_id: None,
        }
    }

    fn step(name: &str, expect: Expect) -> Step {
        Step {
            open: None,
            target: target(name),
            say: format!("Click {name}"),
            expect,
            timeout_s: None,
        }
    }

    fn settings_window() -> Window {
        Window {
            handle: "0x10".into(),
            title: "Settings".into(),
            process: SETTINGS.into(),
            class: "ApplicationFrameWindow".into(),
            bounds: Bounds {
                x: 0,
                y: 0,
                w: 1000,
                h: 800,
            },
            ..Window::default()
        }
    }

    #[derive(Default)]
    struct Fake {
        windows: RefCell<Vec<Window>>,
        elements: RefCell<HashMap<String, Seen>>,
        /// the program an element belongs to where it is not the window's own
        hosts: RefCell<HashMap<String, String>>,
        front: RefCell<Option<Window>>,
        covered: RefCell<bool>,
    }

    impl Fake {
        fn settings() -> Fake {
            let f = Fake::default();
            f.windows.borrow_mut().push(settings_window());
            *f.front.borrow_mut() = Some(settings_window());
            f
        }
        fn show(&self, name: &str, seen: Seen) {
            self.elements.borrow_mut().insert(name.into(), seen);
        }
        fn hide(&self, name: &str) {
            self.elements.borrow_mut().remove(name);
        }
    }

    fn at(x: i32) -> Seen {
        Seen {
            bounds: Bounds {
                x,
                y: 100,
                w: 200,
                h: 40,
            },
            visible: true,
            ..Seen::default()
        }
    }

    impl Screen for Fake {
        fn window(&self, w: &WindowRef) -> Option<Window> {
            self.windows
                .borrow()
                .iter()
                .find(|x| x.process.eq_ignore_ascii_case(&w.process) && x.class == w.class)
                .cloned()
        }
        fn find(&self, w: &Window, t: &Target, rules: &Rules) -> Option<Seen> {
            // like the real one: an element of a program the guide's rules withhold is not found
            let program = self
                .hosts
                .borrow()
                .get(&t.path.last().unwrap().name)
                .cloned();
            if rules
                .guide_refusal(program.as_deref().unwrap_or(&w.process))
                .is_some()
            {
                return None;
            }
            self.elements
                .borrow()
                .get(&t.path.last().unwrap().name)
                .cloned()
        }
        fn windows_over(&self, area: &Bounds) -> Vec<Window> {
            self.windows
                .borrow()
                .iter()
                .filter(|w| meets(&w.bounds, area))
                .cloned()
                .collect()
        }
        fn foreground(&self) -> Option<Window> {
            self.front.borrow().clone()
        }
        fn covered(&self, _: &Window, _: i32, _: i32) -> bool {
            *self.covered.borrow()
        }
    }

    fn guide(steps: Vec<Step>) -> Guide {
        Guide::new("g-1".into(), Plan { v: 1, steps }, Rules::new(&[]), 0)
    }

    fn states(g: &Guide) -> Vec<(usize, State, Option<&'static str>)> {
        g.events_after(0)
            .into_iter()
            .map(|e| (e.step, e.state, e.reason))
            .collect()
    }

    #[test]
    fn a_step_is_framed_and_done_when_the_expected_element_appears() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step(
            "Display",
            Expect::Appears {
                target: target("Scale"),
            },
        )]);
        let t = g.tick(100, &screen);
        assert_eq!(
            t.draw,
            Draw::Frame {
                bounds: at(10).bounds,
                say: "Click Display".into(),
                down: false
            }
        );
        screen.show("Scale", at(300));
        assert_eq!(g.tick(300, &screen).draw, Draw::Hidden);
        assert!(g.ended());
        assert_eq!(
            states(&g),
            vec![
                (0, State::Active, None),
                (0, State::Active, None),
                (0, State::Done, None)
            ]
        );
        // the first sight of the window and the done event carry the window's facts, so the node
        // can decide again while the frame is up and at the end
        let events = g.events_after(1);
        assert_eq!(events[0].window.as_ref().unwrap().process, SETTINGS);
        assert_eq!(events[1].window.as_ref().unwrap().process, SETTINGS);
        assert!(g.events_after(0)[0].window.is_none());
    }

    #[test]
    fn steps_follow_each_other_and_a_toggle_waits_for_its_state() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        screen.show("Night light", at(10));
        let mut g = guide(vec![
            step("Display", Expect::Selected { target: None }),
            step(
                "Night light",
                Expect::Toggled {
                    state: OnOff::On,
                    target: None,
                },
            ),
        ]);
        g.tick(0, &screen);
        screen.show(
            "Display",
            Seen {
                selected: true,
                ..at(10)
            },
        );
        g.tick(200, &screen);
        screen.show(
            "Night light",
            Seen {
                toggled: Some(false),
                ..at(10)
            },
        );
        g.tick(400, &screen);
        assert!(!g.ended());
        screen.show(
            "Night light",
            Seen {
                toggled: Some(true),
                ..at(10)
            },
        );
        g.tick(600, &screen);
        assert_eq!(
            states(&g),
            vec![
                (0, State::Active, None),
                (0, State::Active, None),
                (0, State::Done, None),
                (1, State::Active, None),
                (1, State::Active, None),
                (1, State::Done, None)
            ]
        );
    }

    #[test]
    fn gone_needs_two_empty_reads() {
        let screen = Fake::settings();
        screen.show("OK", at(10));
        let mut g = guide(vec![step("OK", Expect::Gone { target: None })]);
        g.tick(0, &screen);
        screen.hide("OK");
        g.tick(200, &screen);
        assert!(!g.ended());
        g.tick(400, &screen);
        assert_eq!(states(&g)[2], (0, State::Done, None));
    }

    #[test]
    fn a_target_not_found_for_five_seconds_is_lost_and_a_slow_step_times_out() {
        let screen = Fake::settings();
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        g.tick(0, &screen);
        g.tick(4900, &screen);
        assert!(!g.ended());
        g.tick(5000, &screen);
        assert_eq!(states(&g)[2], (0, State::Lost, Some("not_found")));

        screen.show("Display", at(10));
        let mut slow = guide(vec![Step {
            timeout_s: Some(5),
            ..step("Display", Expect::Focused { target: None })
        }]);
        slow.tick(0, &screen);
        slow.tick(5000, &screen);
        assert_eq!(states(&slow)[2].1, State::Timeout);
    }

    #[test]
    fn a_closed_window_ends_the_guide_as_window_closed() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        g.tick(0, &screen);
        screen.windows.borrow_mut().clear();
        g.tick(100, &screen);
        g.tick(5200, &screen);
        assert_eq!(states(&g)[2], (0, State::Lost, Some("window_closed")));
    }

    #[test]
    fn a_step_that_opens_a_place_launches_it_once_and_waits_longer_for_it() {
        let screen = Fake::default();
        let mut g = guide(vec![Step {
            open: Some(Open::Settings {
                page: "display".into(),
            }),
            ..step("Display", Expect::Focused { target: None })
        }]);
        assert_eq!(
            g.tick(0, &screen).launch,
            Some(Launch::Uri("ms-settings:display".into()))
        );
        assert_eq!(g.tick(200, &screen).launch, None);
        g.tick(6000, &screen);
        assert!(!g.ended(), "a place that opens gets 10 s");
        g.asked = 9_000; // the hub keeps asking
        g.tick(10_000, &screen);
        assert!(g.ended());
        let last = g.events_after(0).pop().unwrap();
        assert_eq!(last.reason, Some("not_found"));
    }

    #[test]
    fn an_offscreen_target_points_down_at_the_windows_edge_and_says_so_once() {
        let screen = Fake::settings();
        screen.show(
            "Bluetooth",
            Seen {
                offscreen: true,
                ..at(10)
            },
        );
        let mut g = guide(vec![step("Bluetooth", Expect::Focused { target: None })]);
        let t = g.tick(0, &screen);
        assert_eq!(
            t.draw,
            Draw::Frame {
                bounds: Bounds {
                    x: 0,
                    y: 800 - DOWN_STRIP,
                    w: 1000,
                    h: DOWN_STRIP
                },
                say: "Click Bluetooth".into(),
                down: true
            }
        );
        g.tick(200, &screen);
        let events = g.events_after(0);
        assert_eq!(
            events.len(),
            3,
            "start, first sight of the window, offscreen"
        );
        assert!(events[2].offscreen && events[2].state == State::Active);
    }

    fn keepass(x: i32, y: i32) -> Window {
        Window {
            handle: "0x20".into(),
            process: "KeePassXC.exe".into(),
            title: "Passwords".into(),
            bounds: Bounds {
                x,
                y,
                w: 400,
                h: 300,
            },
            ..Window::default()
        }
    }

    #[test]
    fn the_frame_hides_when_a_withheld_window_above_the_target_meets_it() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        assert!(matches!(g.tick(100, &screen).draw, Draw::Frame { .. }));
        // a password manager in front of the Settings window, where the frame's line goes
        screen.windows.borrow_mut().insert(0, keepass(300, 120));
        assert_eq!(g.tick(200, &screen).draw, Draw::Hidden);
        // an elevated window (its program cannot be named) counts as withheld too
        screen.windows.borrow_mut()[0].process = String::new();
        assert_eq!(g.tick(300, &screen).draw, Draw::Hidden);
        // an untitled dialog of the password manager (owned, a tool window) counts by its program
        screen.windows.borrow_mut()[0] = Window {
            title: String::new(),
            class: "#32770".into(),
            ..keepass(300, 120)
        };
        assert_eq!(g.tick(350, &screen).draw, Draw::Hidden);
        // far away it does not matter
        screen.windows.borrow_mut()[0] = keepass(5000, 3000);
        assert!(matches!(g.tick(400, &screen).draw, Draw::Frame { .. }));
        assert!(!g.ended(), "hiding is not losing");
    }

    #[test]
    fn a_guide_waits_for_a_window_whose_second_check_is_not_decided() {
        let code = |check: &str| Window {
            handle: "0x20".into(),
            process: "Code.exe".into(),
            class: "Chrome_WidgetWin_1".into(),
            private_check: check.into(),
            ..settings_window()
        };
        let window = WindowRef {
            process: "Code.exe".into(),
            class: "Chrome_WidgetWin_1".into(),
        };
        let dialog = Target {
            window: window.clone(),
            ..target("Dialog")
        };

        // the step's own window: no frame and no end, then the guide goes on
        let screen = Fake::default();
        *screen.windows.borrow_mut() = vec![code(EARLY)];
        *screen.front.borrow_mut() = Some(code(CLEAR));
        screen.show("Dialog", at(10));
        let mut first = step("Dialog", Expect::Gone { target: None });
        first.target = dialog.clone();
        let mut g = guide(vec![first]);
        for now in [100, 300, 500, 2900] {
            assert_eq!(g.tick(now, &screen).draw, Draw::Hidden);
        }
        assert!(!g.ended(), "{:?}", states(&g));
        *screen.windows.borrow_mut() = vec![code(CLEAR)];
        assert!(matches!(g.tick(3100, &screen).draw, Draw::Frame { .. }));

        let other = dialog.clone();
        // the window a step waits for: neither come nor gone
        let gone = Expect::Gone {
            target: Some(dialog),
        };
        for expect in [gone, Expect::Window { window }] {
            let screen = Fake::settings();
            screen.show("Display", at(10));
            screen.windows.borrow_mut().push(Window {
                bounds: Bounds::default(),
                ..code(EARLY)
            });
            let mut g = guide(vec![step("Display", expect)]);
            for now in [100, 300, 500] {
                assert!(matches!(g.tick(now, &screen).draw, Draw::Frame { .. }));
            }
            assert!(!g.ended());
        }

        // one empty read, the window again, one empty read: not two in a row
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let gone = Expect::Gone {
            target: Some(other),
        };
        let mut g = guide(vec![step("Display", gone)]);
        g.tick(100, &screen);
        screen.windows.borrow_mut().push(code(EARLY));
        g.tick(300, &screen);
        screen.windows.borrow_mut().pop();
        g.tick(500, &screen);
        assert!(!g.ended());
        g.tick(700, &screen);
        assert!(g.ended(), "{:?}", states(&g));
    }

    #[test]
    fn a_window_owned_by_a_browser_hides_the_frame_whatever_its_own_program() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        assert!(matches!(g.tick(100, &screen).draw, Draw::Frame { .. }));
        // an untitled popup of a helper program that a verified browser owns (an extension's
        // popup, a native host's dialog), in front of the target where the frame's line goes
        let popup = Window {
            handle: "0x40".into(),
            process: "nativehost.exe".into(),
            class: "Chrome_WidgetWin_1".into(),
            owned: true,
            owner_process: "msedge.exe".into(),
            private_check: CLEAR.into(),
            bounds: Bounds {
                x: 300,
                y: 120,
                w: 200,
                h: 200,
            },
            ..Window::default()
        };
        screen.windows.borrow_mut().insert(0, popup.clone());
        assert_eq!(g.tick(200, &screen).draw, Draw::Hidden);
        // owned by a program that cannot be named: hidden too
        screen.windows.borrow_mut()[0].owner_process = String::new();
        assert_eq!(g.tick(300, &screen).draw, Draw::Hidden);
        // owned by an ordinary program, it is that program's dialog: the frame may cover it
        screen.windows.borrow_mut()[0] = Window {
            process: "notepad.exe".into(),
            class: "#32770".into(),
            owner_process: "notepad.exe".into(),
            private_check: String::new(),
            ..popup
        };
        assert!(matches!(g.tick(400, &screen).draw, Draw::Frame { .. }));
    }

    #[test]
    fn a_window_in_the_reach_follows_the_same_rule_as_the_window_in_front() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        // a browser-class window of an unlisted program, its private check clear, that shows
        // Topcoat: `windows` would list it, but the frame may not be drawn over it in front, so
        // not over it in the frame's reach either
        let edge = Window {
            handle: "0x50".into(),
            process: "webshell.exe".into(),
            class: "Chrome_WidgetWin_1".into(),
            title: "Topcoat - Inbox".into(),
            private_check: CLEAR.into(),
            bounds: Bounds {
                x: 300,
                y: 120,
                w: 400,
                h: 300,
            },
            ..Window::default()
        };
        let rules = Rules::new(&[]);
        assert!(!rules.window_withheld(&edge) && !rules.frame_allowed_over(&edge));
        screen.windows.borrow_mut().insert(0, edge);
        assert_eq!(g.tick(100, &screen).draw, Draw::Hidden);
    }

    #[test]
    fn a_withheld_window_behind_the_target_hides_the_frame_only_where_it_shows() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        // spike (e): a maximised browser behind the target window, covered where the frame goes
        let browser = Window {
            handle: "0x30".into(),
            process: "firefox.exe".into(),
            class: "MozillaWindowClass".into(),
            title: "Mozilla Firefox".into(),
            bounds: settings_window().bounds,
            ..Window::default()
        };
        screen.windows.borrow_mut().push(browser.clone());
        assert!(matches!(g.tick(100, &screen).draw, Draw::Frame { .. }));
        // a smaller one, wholly behind the target window
        screen.windows.borrow_mut()[1] = keepass(300, 120);
        assert!(matches!(g.tick(200, &screen).draw, Draw::Frame { .. }));
        // one that sticks out beside the target window, where the frame's line reaches
        screen.windows.borrow_mut()[1] = keepass(-200, 0);
        assert_eq!(g.tick(300, &screen).draw, Draw::Hidden);
        // and one wholly beside it, out of the frame's reach, does not matter
        screen.windows.borrow_mut()[1] = keepass(3000, 0);
        assert!(matches!(g.tick(400, &screen).draw, Draw::Frame { .. }));
    }

    #[test]
    fn a_target_window_missing_from_the_list_counts_every_window_as_above_it() {
        let rules = Rules::new(&[]);
        let area = Bounds {
            x: 100,
            y: 100,
            w: 50,
            h: 50,
        };
        // the list could not be read: the one unnamed window stands for anything
        assert!(over_withheld(
            &settings_window(),
            &area,
            &[Window::default()],
            &rules
        ));
        assert!(over_withheld(
            &settings_window(),
            &area,
            &[keepass(0, 0)],
            &rules
        ));
        assert!(!over_withheld(
            &settings_window(),
            &area,
            &[settings_window(), keepass(0, 0)],
            &rules
        ));
    }

    fn open_about(expect: Expect) -> Guide {
        guide(vec![Step {
            open: Some(Open::Settings {
                page: "about".into(),
            }),
            ..step("Skalierung", expect)
        }])
    }

    fn keyed(key: &str) -> Seen {
        Seen {
            key: key.into(),
            ..at(10)
        }
    }

    #[test]
    fn an_expected_element_counts_only_once_the_open_took_effect() {
        let appears = || Expect::Appears {
            target: target("Skalierung"),
        };
        // spike (e): Settings was open on the Display page, which has the expected text too
        let screen = Fake::settings();
        screen.show("Skalierung", keyed("42.1"));
        let mut g = open_about(appears());
        assert!(g.tick(0, &screen).launch.is_some());
        g.tick(200, &screen);
        g.tick(400, &screen);
        assert_eq!(g.events_after(0).last().unwrap().state, State::Active);
        // the About page replaced it: a new element of the same name
        screen.show("Skalierung", keyed("42.7"));
        g.tick(600, &screen);
        assert!(states(&g).contains(&(0, State::Done, None)));

        // a page change seen while the element was gone for a tick
        let mut g = open_about(appears());
        screen.show("Skalierung", keyed("42.1"));
        g.tick(0, &screen);
        screen.hide("Skalierung");
        g.tick(200, &screen);
        screen.show("Skalierung", keyed("42.1"));
        g.tick(400, &screen);
        assert!(states(&g).contains(&(0, State::Done, None)));

        // a place that stays as it was (or an element without a runtime id) counts after a while
        let mut g = open_about(appears());
        screen.show("Skalierung", keyed(""));
        g.tick(0, &screen);
        g.tick(OPEN_SETTLE_MS - 1, &screen);
        assert!(!states(&g).contains(&(0, State::Done, None)));
        g.tick(OPEN_SETTLE_MS, &screen);
        assert!(states(&g).contains(&(0, State::Done, None)));

        // a step without an open is done at once, as before
        let mut g = guide(vec![step("Skalierung", appears())]);
        g.tick(0, &screen);
        assert!(states(&g).contains(&(0, State::Done, None)));
    }

    #[test]
    fn a_toggle_already_on_before_the_open_waits_for_the_new_page_too() {
        let screen = Fake::settings();
        screen.show(
            "Skalierung",
            Seen {
                toggled: Some(true),
                ..keyed("7")
            },
        );
        let mut g = open_about(Expect::Toggled {
            state: OnOff::On,
            target: None,
        });
        g.tick(0, &screen);
        g.tick(200, &screen);
        assert!(!states(&g).contains(&(0, State::Done, None)));
        screen.show(
            "Skalierung",
            Seen {
                toggled: Some(true),
                ..keyed("8")
            },
        );
        g.tick(400, &screen);
        assert!(states(&g).contains(&(0, State::Done, None)));
    }

    /// A UI Automation tree for the search: (control type, name, children).
    #[derive(Clone)]
    struct Node(&'static str, &'static str, Vec<Node>);

    fn chain(levels: &[(&'static str, &'static str)], leaf: Node) -> Node {
        levels
            .iter()
            .rev()
            .fold(leaf, |inner, (c, n)| Node(c, n, vec![inner]))
    }

    fn find_path(root: &Node, path: &[(&str, &str)]) -> Option<&'static str> {
        walk_path(root.clone(), path.len(), |e, part, left| {
            search_below(
                e,
                left,
                2000,
                |n| n.2.clone(),
                |n| usize::from(!(matches!(n.0, "Pane" | "Group") && n.1.is_empty())),
                |n| n.0 == path[part].0 && n.1 == path[part].1,
                |_| false,
            )
        })
        .map(|n| n.1)
    }

    #[test]
    fn a_path_reaches_vscodiums_activity_bar_twelve_levels_down() {
        // spike (e): Pane > 6 unnamed Panes > Document "<file> - <folder> - VSCodium" > Group >
        // Pane > Tab "Active View Switcher" > TabItem
        let tab = chain(
            &[
                ("Pane", ""),
                ("Pane", ""),
                ("Pane", ""),
                ("Pane", ""),
                ("Pane", ""),
                ("Pane", ""),
                ("Document", "main.rs - topcoat - VSCodium"),
                ("Group", ""),
                ("Pane", ""),
                ("Tab", "Active View Switcher"),
            ],
            Node("TabItem", "Extensions (Ctrl+Shift+X)", vec![]),
        );
        let window = Node("Pane", "main.rs - topcoat - VSCodium", vec![tab]);
        assert_eq!(
            find_path(&window, &[("TabItem", "Extensions (Ctrl+Shift+X)")]),
            Some("Extensions (Ctrl+Shift+X)")
        );
        assert_eq!(
            find_path(
                &window,
                &[
                    ("Tab", "Active View Switcher"),
                    ("TabItem", "Extensions (Ctrl+Shift+X)")
                ]
            ),
            Some("Extensions (Ctrl+Shift+X)")
        );
    }

    #[test]
    fn named_levels_count_and_the_parts_of_a_path_share_their_depth() {
        const L: (&str, &str) = ("Custom", "level");
        // the target 9 named levels down: too deep for one part, found by a path of two parts
        let deep = chain(
            &[L, L, L, L, L, L, L, L, ("Group", "Panel")],
            Node("Button", "Go", vec![]),
        );
        assert_eq!(find_path(&deep, &[("Button", "Go")]), None);
        assert_eq!(
            find_path(&deep, &[("Group", "Panel"), ("Button", "Go")]),
            Some("Go")
        );
        // a first part found 15 levels down (of 16) leaves one level for the second
        let level = |inner: Node| chain(&[L; 15], Node("Group", "Panel", vec![inner]));
        let near = level(Node("Button", "Go", vec![]));
        assert_eq!(
            find_path(&near, &[("Group", "Panel"), ("Button", "Go")]),
            Some("Go")
        );
        let far = level(Node("Custom", "level", vec![Node("Button", "Go", vec![])]));
        assert_eq!(
            find_path(&far, &[("Group", "Panel"), ("Button", "Go")]),
            None
        );
    }

    #[test]
    fn the_guides_own_deny_list_reaches_the_search_for_its_target() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        // the element lives in another program, which the request's deny list names
        screen
            .hosts
            .borrow_mut()
            .insert("Display".into(), "corp-vault.exe".into());
        let plan = Plan {
            v: 1,
            steps: vec![step("Display", Expect::Focused { target: None })],
        };
        let mut open = Guide::new("g-1".into(), plan.clone(), Rules::new(&[]), 0);
        assert!(matches!(open.tick(100, &screen).draw, Draw::Frame { .. }));
        let mut denied = Guide::new(
            "g-2".into(),
            plan,
            Rules::new(&["corp-vault.exe".to_string()]),
            0,
        );
        assert_eq!(denied.tick(100, &screen).draw, Draw::Hidden);
        denied.tick(LOST_MS + 200, &screen);
        let last = denied.events_after(0).pop().unwrap();
        assert_eq!((last.state, last.reason), (State::Lost, Some("not_found")));
    }

    #[test]
    fn a_guide_nobody_asks_about_stops_after_ten_seconds() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        g.tick(UNWATCHED_MS - 1, &screen);
        assert!(!g.ended());
        g.asked = UNWATCHED_MS - 1; // the hub asked
        g.tick(2 * UNWATCHED_MS - 2, &screen);
        assert!(!g.ended(), "asking keeps it running");
        assert_eq!(g.tick(2 * UNWATCHED_MS - 1, &screen).draw, Draw::Hidden);
        assert!(g.ended());
        let last = g.events_after(0).pop().unwrap();
        assert_eq!(
            (last.state, last.reason),
            (State::Stopped, Some("unwatched"))
        );
    }

    #[test]
    fn a_watcher_held_up_behind_a_long_request_does_not_stop_the_guide() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        g.serving(true, 1000); // a tree read that takes 20 s
        g.tick(15_000, &screen);
        assert!(!g.ended(), "the watcher's guide_status waits behind it");
        g.serving(false, 21_000);
        g.tick(30_000, &screen);
        assert!(!g.ended(), "the watcher gets its turn after the request");
        g.tick(31_000, &screen);
        assert!(g.ended());
        let last = g.events_after(0).pop().unwrap();
        assert_eq!(last.reason, Some("unwatched"));
    }

    #[test]
    fn the_frame_hides_over_protected_windows_and_when_covered() {
        let screen = Fake::settings();
        screen.show("Display", at(10));
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        for front in [
            Some(Window {
                process: "KeePassXC.exe".into(),
                title: "Passwords".into(),
                ..Window::default()
            }),
            Some(Window {
                process: "Topcoat.exe".into(),
                title: "Topcoat".into(),
                ..Window::default()
            }),
            Some(Window {
                process: "msedge.exe".into(),
                class: "Chrome_WidgetWin_1".into(),
                title: "Hub".into(),
                private_check: "clear".into(),
                ..Window::default()
            }),
            Some(Window {
                process: "unlisted.exe".into(),
                class: "Chrome_WidgetWin_1".into(),
                title: "Topcoat - Chat".into(),
                private_check: "clear".into(),
                ..Window::default()
            }),
            None, // elevated or the secure desktop
        ] {
            *screen.front.borrow_mut() = front.clone();
            assert_eq!(g.tick(100, &screen).draw, Draw::Hidden, "{front:?}");
        }
        *screen.front.borrow_mut() = Some(settings_window());
        *screen.covered.borrow_mut() = true;
        assert_eq!(g.tick(100, &screen).draw, Draw::Hidden);
        assert!(!g.ended(), "hiding is not losing");
    }

    #[test]
    fn a_target_window_the_rules_withhold_ends_the_guide() {
        let screen = Fake::default();
        screen.windows.borrow_mut().push(Window {
            title: "Settings - InPrivate".into(),
            ..settings_window()
        });
        let mut g = guide(vec![step("Display", Expect::Focused { target: None })]);
        g.tick(0, &screen);
        assert_eq!(states(&g)[1], (0, State::Lost, Some("withheld")));
    }

    #[test]
    fn a_guide_that_ends_in_a_tick_opens_no_place() {
        let screen = Fake::default();
        screen.windows.borrow_mut().push(Window {
            title: "Settings - InPrivate".into(),
            ..settings_window()
        });
        let mut g = guide(vec![Step {
            open: Some(Open::Settings {
                page: "display".into(),
            }),
            ..step("Display", Expect::Focused { target: None })
        }]);
        assert_eq!(g.tick(0, &screen).launch, None);
        assert!(g.ended());
    }

    #[test]
    fn skip_moves_on_stop_and_the_stop_key_end_and_a_guide_expires() {
        let screen = Fake::settings();
        screen.show("A", at(10));
        let mut g = guide(vec![
            step("A", Expect::Focused { target: None }),
            step("B", Expect::Focused { target: None }),
        ]);
        g.control(Control::Skip, 10);
        g.control(Control::Stop, 20);
        g.control(Control::Skip, 30); // after the end: nothing
        assert_eq!(
            states(&g),
            vec![
                (0, State::Active, None),
                (0, State::Skipped, None),
                (1, State::Active, None),
                (1, State::Stopped, Some("stopped"))
            ]
        );
        let mut k = guide(vec![step("A", Expect::Focused { target: None })]);
        k.stop_key();
        assert_eq!(states(&k)[1].2, Some("stop_key"));
        let mut e = guide(vec![Step {
            timeout_s: Some(600),
            ..step("A", Expect::Focused { target: None })
        }]);
        e.tick(GUIDE_MS, &screen);
        assert_eq!(states(&e)[1], (0, State::Stopped, Some("expired")));
    }

    #[test]
    fn one_guide_at_a_time_and_ids_differ_across_restarts() {
        let plan = Plan {
            v: 1,
            steps: vec![step("A", Expect::Focused { target: None })],
        };
        let guides = Guides::new("t1".into());
        let id = guides.start(plan.clone(), Rules::new(&[])).unwrap();
        assert!(guides.start(plan.clone(), Rules::new(&[])).is_err());
        assert!(guides.control(&id, Control::Stop));
        let (events, ended) = guides.status(&id, 0).unwrap();
        assert!(ended && events.len() == 2);
        assert_eq!(guides.status(&id, 2).unwrap().0, vec![]);
        let next = guides.start(plan, Rules::new(&[])).unwrap();
        assert_ne!(next, id);
        assert!(guides.status(&id, 0).is_none(), "the old id is gone");
        assert!(Guides::new("t2".into()).status(&next, 0).is_none());
    }
}
