//! The wire format between the node service and this helper (D131, version 1): one JSON request
//! line, one JSON reply line. The node's side is `node/internal/deskhelper`. Everything only reads,
//! except a guide (#318), which opens a place and draws a frame but changes nothing in any app.

use std::io::{BufRead, Read, Write};

use serde::{Deserialize, Serialize};

use crate::browser::{self, Browsers, Miss, Page, Tab};
use crate::capture;
use crate::guide::{self, Control, Event, Guides, Refusal};
use crate::reaper::ReaperFiles;
use crate::registry::{self, RegKey};
use crate::rules::Rules;

pub const VERSION: u32 = 1;
/// A `guide_start` line carries a whole plan (#318): 12 steps of two 16-part paths of 200-character
/// names, as the node's JSON writes them (`\u2028` is six bytes), stay below this (about 540 KB).
const MAX_REQUEST: usize = 1 << 20;

#[derive(Debug, Deserialize)]
pub struct Request {
    pub v: u32,
    pub op: String,
    #[serde(default)]
    pub deny: Vec<String>,
    /// The window a `tree` request reads, as `windows` named it (`0x1a2b`).
    #[serde(default)]
    pub handle: String,
    /// The key of the person's hive a `registry` request reads, below HKCU (#317).
    #[serde(default)]
    pub path: String,
    /// `guide_start`: the plan (`proto/desktop/guide.schema.json`), checked here again.
    #[serde(default)]
    pub plan: Option<serde_json::Value>,
    /// `guide_status`, `guide_control`: the guide's id as `guide_start` gave it.
    #[serde(default)]
    pub guide: String,
    /// `guide_status`: the events after this counter.
    #[serde(default)]
    pub after: u64,
    /// `guide_control`: `stop` or `skip`.
    #[serde(default, rename = "do")]
    pub action: String,
    /// `browser_page`: the browser (`chrome.exe`) and its tab, as `browser_tabs` named them (#322).
    #[serde(default)]
    pub browser: String,
    #[serde(default)]
    pub tab: u64,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Bounds {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

/// The answer of the second check for private windows ([`Desktop::private_check`]).
pub const CLEAR: &str = "clear";
pub const PRIVATE: &str = "private";
pub const UNKNOWN: &str = "unknown";
/// Not decided yet: a Chromium-based window that may still be building its tree. Withheld like
/// [`UNKNOWN`]; asked again after [`Desktop::settle`].
pub const EARLY: &str = "early";

/// One top-level window by roughly the Alt+Tab rule. `class` is its window class, `app_id` its
/// AppUserModelID (Firefox gives private windows their own) and `private_check` the answer of the
/// second check for private windows: the rules read a browser's window only when it is "clear".
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Window {
    pub handle: String,
    pub title: String,
    pub process: String,
    pub pid: u32,
    pub bounds: Bounds,
    pub monitor: i32,
    pub focused: bool,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub class: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub app_id: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub private_check: String,
    /// The program of the window's owner (`GW_OWNER`, followed to the root owner) when it is
    /// owned: an extension popup or a dialog belongs to its owner (#563). Only for the guide's
    /// frame check; never sent or read.
    #[serde(skip)]
    pub owner_process: String,
    /// The window has an owner (`owner_process` is empty when that owner's program cannot be
    /// named).
    #[serde(skip)]
    pub owned: bool,
}

/// One element of the focus chain. There is no value: version 1 reads none. The top-level window
/// (the last element) carries `app_id` and `private_check` like a [`Window`]; `handle` is its
/// window, used for that check and never sent.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Element {
    pub control_type: String,
    pub name: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub automation_id: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub class: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub process: String,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub is_password: bool,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub app_id: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub private_check: String,
    #[serde(skip)]
    pub handle: String,
}

/// One element of a window's UI Automation tree (#316), in document order: `depth` 0 is the
/// window, its children 1, and so on. Like [`Element`] there is no value, and a password field
/// keeps no name. `process` is the element's own program (a window can host another program's
/// elements, as ApplicationFrameHost hosts a store app), for the rules.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct TreeNode {
    pub depth: u32,
    pub control_type: String,
    pub name: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub automation_id: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub class: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub process: String,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub is_password: bool,
}

#[derive(Debug, Default, Serialize)]
pub struct Reply {
    pub v: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub windows: Option<Vec<Window>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub focus: Option<Vec<Element>>,
    /// `tree`: the window the tree belongs to, with the facts the rules decided on, so the node
    /// can decide again.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub window: Option<Window>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tree: Option<Vec<TreeNode>>,
    /// `tree`: the caps (depth, elements) left something out.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub truncated: bool,
    /// `tree`: a Chromium-based window (Electron) gave no page on the first contact, also after a
    /// wait: it may still be building its tree, ask again in a moment.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub building: bool,
    /// `tree`: a Chromium-based window gave no page again: it shows only its frame, the page is
    /// not exposed to UI Automation (the D131 spike: Edge, also with accessibility forced on).
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub page_hidden: bool,
    /// `registry`: the key, or `missing` when it does not exist.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub key: Option<RegKey>,
    /// `reaper`: what is read of the person's REAPER folder, or `missing` when there is none.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reaper: Option<ReaperFiles>,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub missing: bool,
    #[serde(skip_serializing_if = "is_zero")]
    pub withheld: usize,
    /// How many of the withheld windows (for a focus chain: 1) belong to a listed browser whose
    /// private-window marker is not yet confirmed on a real machine (#362).
    #[serde(skip_serializing_if = "is_zero")]
    pub browsers_unverified: usize,
    /// `guide_start`: the id of the guide that runs now.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub guide: Option<String>,
    /// `guide_start`: why the plan is refused (the codes of `proto/desktop/guide-cases.json`).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub refused: Option<Refusal>,
    /// `guide_status`: the events after `after`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub events: Option<Vec<Event>>,
    /// `guide_status`: the guide is over.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub ended: bool,
    /// `guide_status`, `guide_control`: the helper does not know this guide (another id, or it
    /// restarted).
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub gone: bool,
    /// `browser_tabs`: the tabs the person allowed in the browser extension (#322).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tabs: Option<Vec<Tab>>,
    /// `browser_page`: the page of one of them.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub page: Option<Page>,
    /// `browser_tabs`, `browser_page`: no browser with the Topcoat extension is connected.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub no_browser: bool,
    /// `capture` (#323): the picture of the window (`window` names it), for a local vision model.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub image: Option<capture::Picture>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub error: String,
}

fn is_zero(n: &usize) -> bool {
    *n == 0
}

/// What the helper reads from the person's desktop. Windows implements it with UI Automation
/// (`win.rs`); tests use fakes.
pub trait Desktop {
    fn windows(&self) -> Result<Vec<Window>, String>;
    fn focus(&self) -> Result<Vec<Element>, String>;
    /// The second check for private windows, beyond the title (D131, #344): [`PRIVATE`] when the
    /// window's program was started for private browsing or the window shows a private-mode
    /// control, [`CLEAR`] when it was looked at whole and shows none, [`UNKNOWN`] when it could
    /// not be looked at whole, [`EARLY`] when a Chromium-based window has to be looked at once
    /// more. Asked only for the windows the rules want it for.
    fn private_check(&self, handle: &str) -> String;
    /// The UI Automation tree of one top-level window, in document order, every element of it
    /// (the rules check them all before they cut). An error when it cannot be read whole.
    fn tree(&self, handle: &str) -> Result<Vec<TreeNode>, String>;
    /// True the first time a window is asked for its tree (it is remembered from then on): a
    /// Chromium-based program builds its tree only after the first request.
    fn first_read(&self, handle: &str) -> bool;
    /// Waits for such a tree to be built before it is read again.
    fn settle(&self);
    /// One key below HKCU, the person's own hive (#317); None when it does not exist. Asked only
    /// for paths [`registry::allowed`] lets through.
    fn registry_key(&self, path: &str) -> Result<Option<RegKey>, String>;
    /// The fixed files and folder names of the person's REAPER folder; None when there is none.
    fn reaper(&self) -> Result<Option<ReaperFiles>, String>;
    /// The guide of this session (#318), shared with the thread that draws its frame.
    fn guides(&self) -> &Guides;
    /// The browsers whose Topcoat extension is connected now (#322).
    fn browsers(&self) -> &Browsers;
    /// A picture of one top-level window, never the screen (#323): scaled to fit `max_side`
    /// pixels, as JPEG. Asked only for a window [`listed_window`] let through.
    fn capture(&self, handle: &str, max_side: u32) -> Result<capture::Image, String>;
}

/// The window class of every Chromium-based program (Chrome, Edge, Electron).
pub(crate) const CHROMIUM_CLASS: &str = "Chrome_WidgetWin_1";
const DOCUMENT: &str = "Document";

/// The second check of these windows, in their order. Those that answer [`EARLY`] are asked once
/// more after one wait for all of them.
fn private_checks(handles: &[String], desktop: &dyn Desktop) -> Vec<String> {
    let mut checks: Vec<String> = handles.iter().map(|h| desktop.private_check(h)).collect();
    if checks.iter().any(|c| c == EARLY) {
        desktop.settle();
        for (check, handle) in checks.iter_mut().zip(handles) {
            if check == EARLY {
                *check = desktop.private_check(handle);
            }
        }
    }
    checks
}

fn private_check(handle: &str, desktop: &dyn Desktop) -> String {
    private_checks(&[handle.to_string()], desktop).remove(0)
}

/// `tree`: the window must be one `windows` lists now and passes the same rules (its program,
/// title, AppUserModelID and second check); then its tree is read, checked whole and cut.
/// The window a `tree` or `capture` request names, when `windows` lists it now and the rules
/// let it be read (its program, title, AppUserModelID and second check); otherwise the reply says
/// why (`error`, or `withheld`) and there is none.
pub(crate) fn listed_window(
    handle: &str,
    rules: &Rules,
    desktop: &dyn Desktop,
    reply: &mut Reply,
) -> Option<Window> {
    let all = match desktop.windows() {
        Ok(all) => all,
        Err(e) => {
            reply.error = e;
            return None;
        }
    };
    let Some(mut w) = all
        .into_iter()
        .find(|w| !handle.is_empty() && w.handle == handle)
    else {
        reply.error = "no such window: ask for the windows again".into();
        return None;
    };
    // an unverified browser is withheld whole (#362): no need to look into it
    if rules.needs_private_check(&w.process, &w.class) && !rules.unverified_browser(&w.process) {
        w.private_check = private_check(&w.handle, desktop);
    }
    if rules.window_withheld(&w) {
        reply.withheld = 1;
        reply.browsers_unverified = usize::from(rules.unverified_browser(&w.process));
        return None;
    }
    Some(w)
}

fn answer_tree(handle: &str, rules: &Rules, desktop: &dyn Desktop, reply: &mut Reply) {
    let Some(w) = listed_window(handle, rules, desktop, reply) else {
        if reply.withheld > 0 {
            reply.tree = Some(Vec::new());
        }
        return;
    };
    let chromium = w.class.eq_ignore_ascii_case(CHROMIUM_CLASS);
    let has_page = |nodes: &[TreeNode]| nodes.iter().any(|n| n.control_type == DOCUMENT);
    let mut nodes = match desktop.tree(handle) {
        Ok(n) => n,
        Err(e) => {
            reply.error = e;
            return;
        }
    };
    // Electron answers the first request with a stub and builds the tree seconds later
    let first = chromium && !has_page(&nodes) && desktop.first_read(handle);
    if first {
        desktop.settle();
        nodes = match desktop.tree(handle) {
            Ok(n) => n,
            Err(e) => {
                reply.error = e;
                return;
            }
        };
    }
    let page = has_page(&nodes);
    match rules.filter_tree(nodes) {
        Some((kept, truncated)) => {
            // still no page: on the first contact it may still be building; asked again, the
            // program does not expose its page (a browser's frame, D131 spike a)
            if chromium && !page {
                reply.building = first;
                reply.page_hidden = !first;
            }
            reply.tree = Some(kept);
            reply.truncated = truncated;
            reply.window = Some(rules.cut_window(w));
        }
        None => {
            reply.tree = Some(Vec::new());
            reply.withheld = 1;
        }
    }
}

/// Answers one request line. The rules are the fixed ones plus what the request's `deny` adds.
pub fn answer(line: &[u8], desktop: &dyn Desktop) -> Reply {
    let mut reply = Reply {
        v: VERSION,
        ..Reply::default()
    };
    let req: Request = match serde_json::from_slice(line) {
        Ok(r) => r,
        Err(_) => {
            reply.error = "the request is not understood".into();
            return reply;
        }
    };
    if req.v != VERSION {
        reply.error = format!("this helper speaks version {VERSION}, not {}", req.v);
        return reply;
    }
    let rules = Rules::new(&req.deny);
    match req.op.as_str() {
        "windows" => match desktop.windows() {
            Ok(mut all) => {
                // an unverified browser is withheld whole: no need to look into it
                let mut asked: Vec<&mut Window> = all
                    .iter_mut()
                    .filter(|w| {
                        rules.needs_private_check(&w.process, &w.class)
                            && !rules.unverified_browser(&w.process)
                    })
                    .collect();
                let handles: Vec<String> = asked.iter().map(|w| w.handle.clone()).collect();
                for (w, check) in asked.iter_mut().zip(private_checks(&handles, desktop)) {
                    w.private_check = check;
                }
                let (kept, withheld, unverified) = rules.filter_windows(all);
                reply.windows = Some(kept);
                reply.withheld = withheld;
                reply.browsers_unverified = unverified;
            }
            Err(e) => reply.error = e,
        },
        "focus" => match desktop.focus() {
            Ok(mut chain) => {
                let unverified = rules.unverified_chain(&chain);
                // the top-level window answers for the whole chain (a field deep in a page of a
                // private window): it is checked when any element of the chain wants it
                if !unverified
                    && chain
                        .iter()
                        .any(|e| rules.needs_private_check(&e.process, &e.class))
                {
                    if let Some(top) = chain.last_mut() {
                        top.private_check = private_check(&top.handle, desktop);
                    }
                }
                match rules.filter_focus(chain) {
                    Some(kept) => reply.focus = Some(kept),
                    None => {
                        reply.focus = Some(Vec::new());
                        reply.withheld = 1;
                        reply.browsers_unverified = usize::from(unverified);
                    }
                }
            }
            Err(e) => reply.error = e,
        },
        "tree" => answer_tree(&req.handle, &rules, desktop, &mut reply),
        "registry" if !registry::allowed(&req.path) => {
            reply.error = "this key is not on the list of what may be read".into();
        }
        "registry" => match desktop.registry_key(&req.path) {
            Ok(Some(k)) => reply.key = Some(registry::cap(k)),
            Ok(None) => reply.missing = true,
            Err(e) => reply.error = e,
        },
        "reaper" => match desktop.reaper() {
            Ok(Some(r)) => reply.reaper = Some(r),
            Ok(None) => reply.missing = true,
            Err(e) => reply.error = e,
        },
        "guide_start" => {
            let Some(plan) = req.plan.as_ref() else {
                reply.error = "guide_start needs a plan".into();
                return reply;
            };
            match guide::check(plan, &rules) {
                Err(r) => reply.refused = Some(r),
                Ok(plan) => match desktop.guides().start(plan, rules) {
                    Ok(id) => reply.guide = Some(id),
                    Err(e) => reply.error = e,
                },
            }
        }
        "guide_status" => match desktop.guides().status(&req.guide, req.after) {
            Some((events, ended)) => {
                reply.events = Some(events);
                reply.ended = ended;
            }
            None => reply.gone = true,
        },
        "guide_control" => {
            let what = match req.action.as_str() {
                "stop" => Control::Stop,
                "skip" => Control::Skip,
                _ => {
                    reply.error = "guide_control does stop or skip".into();
                    return reply;
                }
            };
            reply.gone = !desktop.guides().control(&req.guide, what);
        }
        "browser_tabs" => match desktop.browsers().tabs(&rules, browser::WAIT) {
            Ok((tabs, withheld)) => {
                reply.tabs = Some(tabs);
                reply.withheld = withheld;
            }
            Err(Miss::NoBrowser) => {
                reply.tabs = Some(Vec::new());
                reply.no_browser = true;
            }
            Err(Miss::Withheld) => reply.tabs = Some(Vec::new()),
            Err(Miss::Error(e)) => reply.error = e,
        },
        "browser_page" => {
            match desktop
                .browsers()
                .page(&req.browser, req.tab, &rules, browser::WAIT)
            {
                Ok(p) => reply.page = Some(p),
                Err(Miss::NoBrowser) => reply.no_browser = true,
                Err(Miss::Withheld) => reply.withheld = 1,
                Err(Miss::Error(e)) => reply.error = e,
            }
        }
        "capture" => capture::answer(&req.handle, &rules, desktop, &mut reply),
        _ => reply.error = "unknown request".into(),
    }
    reply
}

/// Serves one connection until it ends: a line in, a line out. A request longer than the cap ends
/// the connection, so a peer cannot make the helper buffer without bound.
/// Marks the running guide as held up by a pipe request until dropped (also on a panic).
struct Serving<'a>(&'a Guides);

impl<'a> Serving<'a> {
    fn new(guides: &'a Guides) -> Self {
        guides.serving(true);
        Serving(guides)
    }
}

impl Drop for Serving<'_> {
    fn drop(&mut self) {
        self.0.serving(false);
    }
}

pub fn serve<R: BufRead, W: Write>(
    reader: &mut R,
    writer: &mut W,
    desktop: &dyn Desktop,
) -> std::io::Result<()> {
    loop {
        let mut line = Vec::new();
        let n = (&mut *reader)
            .take(MAX_REQUEST as u64 + 1)
            .read_until(b'\n', &mut line)?;
        if n == 0 {
            return Ok(());
        }
        if line.last() != Some(&b'\n') {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                "request too long",
            ));
        }
        line.pop();
        // the pipe serves one request at a time: a watcher's guide_status waits behind this one
        let reply = {
            let _held = Serving::new(desktop.guides());
            answer(&line, desktop)
        };
        let mut out = serde_json::to_vec(&reply).map_err(std::io::Error::other)?;
        out.push(b'\n');
        writer.write_all(&out)?;
        writer.flush()?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Fake {
        windows: Vec<Window>,
        focus: Vec<Element>,
        /// the second check's answer per window handle; the handles asked are kept
        checks: Vec<(&'static str, &'static str)>,
        /// the windows whose second check is early until the helper has waited
        early: Vec<&'static str>,
        asked: std::cell::RefCell<Vec<String>>,
        /// the trees a window gives, one per read (the last one again when they run out)
        trees: std::cell::RefCell<Vec<Vec<TreeNode>>>,
        reads: std::cell::Cell<usize>,
        seen: std::cell::RefCell<Vec<String>>,
        settled: std::cell::Cell<usize>,
        guides: Guides,
        browsers: Browsers,
        captures: std::cell::RefCell<Vec<(String, u32)>>,
    }

    impl Desktop for Fake {
        fn windows(&self) -> Result<Vec<Window>, String> {
            Ok(self.windows.clone())
        }
        fn focus(&self) -> Result<Vec<Element>, String> {
            Ok(self.focus.clone())
        }
        fn private_check(&self, handle: &str) -> String {
            self.asked.borrow_mut().push(handle.to_string());
            if self.settled.get() == 0 && self.early.contains(&handle) {
                return EARLY.into();
            }
            self.checks
                .iter()
                .find(|(h, _)| *h == handle)
                .map(|(_, c)| c.to_string())
                .unwrap_or_else(|| UNKNOWN.to_string())
        }
        fn tree(&self, _handle: &str) -> Result<Vec<TreeNode>, String> {
            self.reads.set(self.reads.get() + 1);
            let mut trees = self.trees.borrow_mut();
            if trees.len() > 1 {
                Ok(trees.remove(0))
            } else {
                trees.first().cloned().ok_or_else(|| "no tree".to_string())
            }
        }
        fn first_read(&self, handle: &str) -> bool {
            let mut seen = self.seen.borrow_mut();
            if seen.iter().any(|h| h == handle) {
                return false;
            }
            seen.push(handle.to_string());
            true
        }
        fn settle(&self) {
            self.settled.set(self.settled.get() + 1);
        }
        fn registry_key(&self, path: &str) -> Result<Option<RegKey>, String> {
            self.asked.borrow_mut().push(path.to_string());
            if path.ends_with("RunOnce") {
                return Ok(None);
            }
            Ok(Some(RegKey {
                values: vec![registry::RegValue {
                    name: "OneDrive".into(),
                    kind: "string".into(),
                    data: serde_json::json!("onedrive.exe /background"),
                }],
                subkeys: vec![],
            }))
        }
        fn reaper(&self) -> Result<Option<ReaperFiles>, String> {
            Ok(Some(ReaperFiles {
                themes: vec!["a.ReaperTheme".into()],
                ..ReaperFiles::default()
            }))
        }
        fn guides(&self) -> &Guides {
            &self.guides
        }
        fn browsers(&self) -> &Browsers {
            &self.browsers
        }

        fn capture(&self, handle: &str, max_side: u32) -> Result<capture::Image, String> {
            self.captures
                .borrow_mut()
                .push((handle.to_string(), max_side));
            // a JPEG that shrinks with the side asked for: 1 byte per 4 pixels of the side
            let n = (max_side as usize) * (max_side as usize) / 4;
            let mut jpeg = vec![0xFF, 0xD8, 0xFF];
            jpeg.resize(n.max(3), 7);
            Ok(capture::Image {
                width: max_side,
                height: max_side / 2,
                jpeg,
            })
        }
    }

    fn win(title: &str, process: &str) -> Window {
        Window {
            title: title.into(),
            process: process.into(),
            ..Window::default()
        }
    }

    fn fake() -> Fake {
        Fake {
            windows: vec![
                win("Settings", "SystemSettings.exe"),
                win("vault - KeePassXC", "KeePassXC.exe"),
                win("Topcoat", "topcoat-desktop.exe"),
                win("Diary", "notes.exe"),
            ],
            focus: vec![
                Element {
                    control_type: "Edit".into(),
                    name: "Password".into(),
                    is_password: true,
                    process: "app.exe".into(),
                    ..Element::default()
                },
                Element {
                    control_type: "Window".into(),
                    name: "Sign in".into(),
                    process: "app.exe".into(),
                    ..Element::default()
                },
            ],
            checks: Vec::new(),
            early: Vec::new(),
            asked: std::cell::RefCell::new(Vec::new()),
            trees: std::cell::RefCell::new(Vec::new()),
            reads: std::cell::Cell::new(0),
            seen: std::cell::RefCell::new(Vec::new()),
            settled: std::cell::Cell::new(0),
            guides: Guides::new("test".into()),
            browsers: Browsers::default(),
            captures: std::cell::RefCell::new(Vec::new()),
        }
    }

    fn ask(desktop: &dyn Desktop, input: &str) -> Vec<serde_json::Value> {
        let mut out = Vec::new();
        serve(&mut input.as_bytes(), &mut out, desktop).unwrap();
        out.split(|b| *b == b'\n')
            .filter(|l| !l.is_empty())
            .map(|l| serde_json::from_slice(l).unwrap())
            .collect()
    }

    #[test]
    fn windows_are_filtered_by_the_fixed_list_and_the_requests_deny() {
        let got = ask(
            &fake(),
            "{\"v\":1,\"op\":\"windows\",\"deny\":[\"Notes.exe\"]}\n",
        );
        let titles: Vec<&str> = got[0]["windows"]
            .as_array()
            .unwrap()
            .iter()
            .map(|w| w["title"].as_str().unwrap())
            .collect();
        assert_eq!(titles, vec!["Settings"]);
        assert_eq!(got[0]["withheld"], 3);
        assert_eq!(got[0]["v"], 1);
    }

    #[test]
    fn the_focus_never_carries_a_password_fields_name_or_any_value() {
        let got = ask(&fake(), "{\"v\":1,\"op\":\"focus\"}\n");
        let chain = got[0]["focus"].as_array().unwrap();
        assert_eq!(chain[0]["name"], "");
        assert_eq!(chain[0]["is_password"], true);
        assert_eq!(chain[1]["name"], "Sign in");
        assert!(chain.iter().all(|e| e.get("value").is_none()));
    }

    #[test]
    fn a_focus_in_a_denied_program_is_withheld_whole() {
        let mut f = fake();
        f.focus[1].process = "1Password.exe".into();
        let got = ask(&f, "{\"v\":1,\"op\":\"focus\"}\n");
        assert_eq!(got[0]["focus"].as_array().unwrap().len(), 0);
        assert_eq!(got[0]["withheld"], 1);
    }

    /// A Chromium build that is not in `browsers` (known by its window class): it still gets the
    /// second check, where a listed but unverified browser is withheld whole (#362).
    fn browser(handle: &str, title: &str) -> Window {
        Window {
            handle: handle.into(),
            title: title.into(),
            process: "portable-browser.exe".into(),
            class: "Chrome_WidgetWin_1".into(),
            ..Window::default()
        }
    }

    #[test]
    fn a_browser_window_is_listed_only_after_a_clear_second_check() {
        let mut f = fake();
        f.windows = vec![
            browser("0x1", "News - Google Chrome"),
            browser("0x2", "Bank - Google Chrome"),
            browser("0x3", "Mail - Google Chrome"),
            win("Settings", "SystemSettings.exe"),
        ];
        f.checks = vec![("0x1", CLEAR), ("0x2", PRIVATE)]; // 0x3 cannot be decided
        let got = ask(&f, "{\"v\":1,\"op\":\"windows\"}\n");
        let titles: Vec<&str> = got[0]["windows"]
            .as_array()
            .unwrap()
            .iter()
            .map(|w| w["title"].as_str().unwrap())
            .collect();
        assert_eq!(titles, vec!["News - Google Chrome", "Settings"]);
        assert_eq!(got[0]["withheld"], 2);
        // the check is asked only for the browser's windows, and its answer goes to the node
        assert_eq!(*f.asked.borrow(), vec!["0x1", "0x2", "0x3"]);
        assert_eq!(got[0]["windows"][0]["private_check"], CLEAR);
        assert!(got[0]["windows"][1].get("private_check").is_none());
    }

    #[test]
    fn windows_that_may_still_build_their_tree_are_looked_at_again_after_one_wait() {
        let mut f = fake();
        f.windows = vec![
            browser("0x1", "main.rs - Code"),
            browser("0x2", "Bank - Browser"),
            browser("0x3", "News - Browser"),
        ];
        f.checks = vec![("0x1", CLEAR), ("0x2", PRIVATE), ("0x3", CLEAR)];
        f.early = vec!["0x1", "0x2"];
        let got = ask(&f, "{\"v\":1,\"op\":\"windows\"}\n");
        let kept = got[0]["windows"].as_array().unwrap();
        assert_eq!(kept.len(), 2);
        assert_eq!(kept[0]["title"], "main.rs - Code");
        assert_eq!(got[0]["withheld"], 1);
        assert_eq!(f.settled.get(), 1, "one wait for all of them");
        assert_eq!(*f.asked.borrow(), vec!["0x1", "0x2", "0x3", "0x1", "0x2"]);

        // a tree waits the same way
        f.settled.set(0);
        f.trees = std::cell::RefCell::new(vec![vec![node(0, DOCUMENT, "Bank", "app.exe")]]);
        let got = ask(&f, &tree_request("0x2"));
        assert_eq!((&got[0]["withheld"], f.reads.get()), (&1.into(), 0));
        assert_eq!(f.settled.get(), 1);
    }

    #[test]
    fn a_focus_inside_a_browser_is_checked_on_its_top_level_window() {
        let mut f = fake();
        f.focus = vec![
            Element {
                control_type: "Edit".into(),
                name: "Search".into(),
                process: "portable-browser.exe".into(),
                ..Element::default()
            },
            Element {
                control_type: "Window".into(),
                name: "Bank - Browser".into(),
                process: "portable-browser.exe".into(),
                class: "Chrome_WidgetWin_1".into(),
                handle: "0x9".into(),
                ..Element::default()
            },
        ];
        f.checks = vec![("0x9", PRIVATE)];
        let got = ask(&f, "{\"v\":1,\"op\":\"focus\"}\n");
        assert_eq!(got[0]["focus"].as_array().unwrap().len(), 0);
        assert_eq!(got[0]["withheld"], 1);
        assert_eq!(*f.asked.borrow(), vec!["0x9"]);

        f.checks = vec![("0x9", CLEAR)];
        let got = ask(&f, "{\"v\":1,\"op\":\"focus\"}\n");
        let chain = got[0]["focus"].as_array().unwrap();
        assert_eq!(chain.len(), 2);
        assert_eq!(chain[1]["private_check"], CLEAR);
        assert!(chain[1].get("handle").is_none(), "the handle is never sent");
    }

    #[test]
    fn an_unverified_browser_is_withheld_whole_without_a_second_check() {
        let mut f = fake();
        let mut chrome = browser("0x1", "News - Google Chrome");
        chrome.process = r"C:\Program Files\Google\Chrome\Application\chrome.exe".into();
        f.windows = vec![chrome, win("Settings", "SystemSettings.exe")];
        f.checks = vec![("0x1", CLEAR)];
        let got = ask(&f, "{\"v\":1,\"op\":\"windows\"}\n");
        assert_eq!(got[0]["windows"].as_array().unwrap().len(), 1);
        assert_eq!(got[0]["withheld"], 1);
        assert_eq!(got[0]["browsers_unverified"], 1);
        assert!(
            f.asked.borrow().is_empty(),
            "an unverified browser is not looked into"
        );

        f.focus = vec![
            Element {
                control_type: "Edit".into(),
                name: "Search".into(),
                process: "firefox.exe".into(),
                ..Element::default()
            },
            Element {
                control_type: "Window".into(),
                name: "News - Mozilla Firefox".into(),
                process: "firefox.exe".into(),
                class: "MozillaWindowClass".into(),
                handle: "0x9".into(),
                ..Element::default()
            },
        ];
        f.checks = vec![("0x9", CLEAR)];
        let got = ask(&f, "{\"v\":1,\"op\":\"focus\"}\n");
        assert_eq!(got[0]["focus"].as_array().unwrap().len(), 0);
        assert_eq!(got[0]["withheld"], 1);
        assert_eq!(got[0]["browsers_unverified"], 1);
        assert!(f.asked.borrow().is_empty());
    }

    #[test]
    fn a_reply_without_unverified_browsers_does_not_name_them() {
        let got = ask(&fake(), "{\"v\":1,\"op\":\"windows\"}\n");
        assert!(got[0].get("browsers_unverified").is_none());
    }

    #[test]
    fn a_focus_outside_a_browser_asks_no_second_check() {
        let f = fake();
        ask(&f, "{\"v\":1,\"op\":\"focus\"}\n");
        assert!(f.asked.borrow().is_empty());
    }

    #[test]
    fn other_versions_unknown_ops_and_garbage_get_an_error_line() {
        let got = ask(
            &fake(),
            "{\"v\":2,\"op\":\"windows\"}\n{\"v\":1,\"op\":\"click\"}\nnot json\n",
        );
        assert_eq!(got.len(), 3);
        assert!(got[0]["error"].as_str().unwrap().contains("version"));
        assert_eq!(got[1]["error"], "unknown request");
        assert_eq!(got[2]["error"], "the request is not understood");
    }

    #[test]
    fn an_endless_request_ends_the_connection() {
        let long = "x".repeat(MAX_REQUEST + 10);
        let mut out = Vec::new();
        assert!(serve(&mut long.as_bytes(), &mut out, &fake()).is_err());
        assert!(out.is_empty());
    }

    fn node(depth: u32, control_type: &str, name: &str, process: &str) -> TreeNode {
        TreeNode {
            depth,
            control_type: control_type.into(),
            name: name.into(),
            process: process.into(),
            ..TreeNode::default()
        }
    }

    fn settings_tree() -> Vec<TreeNode> {
        vec![
            node(0, "Window", "Settings", "SystemSettings.exe"),
            node(1, "Text", "Display", "SystemSettings.exe"),
            TreeNode {
                is_password: true,
                ..node(1, "Edit", "PIN 1234", "SystemSettings.exe")
            },
        ]
    }

    fn tree_request(handle: &str) -> String {
        format!("{{\"v\":1,\"op\":\"tree\",\"handle\":\"{handle}\"}}\n")
    }

    #[test]
    fn a_tree_is_read_from_a_window_that_windows_lists_now() {
        let mut f = fake();
        f.windows[0].handle = "0x10".into();
        f.trees = std::cell::RefCell::new(vec![settings_tree()]);
        let got = ask(&f, &tree_request("0x10"));
        let tree = got[0]["tree"].as_array().unwrap();
        assert_eq!(tree.len(), 3);
        assert_eq!(tree[1]["name"], "Display");
        assert_eq!(tree[2]["name"], "", "a password field keeps no name");
        assert!(tree.iter().all(|n| n.get("value").is_none()));
        assert_eq!(got[0]["window"]["title"], "Settings");
        assert!(got[0].get("withheld").is_none() && got[0].get("building").is_none());

        // a handle windows does not list (any more), or none: not read
        for h in ["0x99", ""] {
            let got = ask(&f, &tree_request(h));
            assert!(got[0]["error"].as_str().unwrap().contains("no such window"));
        }
        assert_eq!(f.reads.get(), 1);
    }

    #[test]
    fn a_withheld_window_gives_no_tree_and_is_not_read() {
        let mut f = fake();
        f.windows[1].handle = "0x2".into(); // KeePassXC
        f.trees = std::cell::RefCell::new(vec![settings_tree()]);
        let got = ask(&f, &tree_request("0x2"));
        assert_eq!(got[0]["tree"].as_array().unwrap().len(), 0);
        assert_eq!(got[0]["withheld"], 1);
        assert!(got[0].get("window").is_none());

        // a browser's window only after a clear second check; a listed, unverified one never
        f.windows = vec![
            browser("0x3", "Mail - Browser"),
            browser("0x4", "News - Browser"),
            Window {
                process: "chrome.exe".into(),
                ..browser("0x5", "News - Google Chrome")
            },
        ];
        f.checks = vec![("0x4", CLEAR), ("0x5", CLEAR)];
        let got = ask(&f, &tree_request("0x3"));
        assert_eq!(got[0]["withheld"], 1);
        let got = ask(&f, &tree_request("0x5"));
        assert_eq!(got[0]["withheld"], 1);
        assert_eq!(got[0]["browsers_unverified"], 1);
        assert_eq!(f.reads.get(), 0, "no withheld window was read");
        assert_eq!(*f.asked.borrow(), vec!["0x3"]);
        let got = ask(&f, &tree_request("0x4"));
        assert_eq!(got[0]["window"]["private_check"], CLEAR);
        assert_eq!(
            f.reads.get(),
            2,
            "a Chromium frame without a page is read twice"
        );
    }

    #[test]
    fn a_tree_that_touches_a_withheld_program_is_withheld_whole() {
        let mut f = fake();
        f.windows = vec![Window {
            handle: "0x7".into(),
            ..win("Windows Security", "ApplicationFrameHost.exe")
        }];
        f.trees = std::cell::RefCell::new(vec![vec![
            node(0, "Window", "Windows Security", "ApplicationFrameHost.exe"),
            node(1, "Window", "Windows Security", "SecHealthUI.exe"),
            node(2, "Text", "Virus & threat protection", "SecHealthUI.exe"),
        ]]);
        let got = ask(&f, &tree_request("0x7"));
        assert_eq!(got[0]["tree"].as_array().unwrap().len(), 0);
        assert_eq!(got[0]["withheld"], 1);
    }

    #[test]
    fn electron_is_read_again_after_a_wait_on_the_first_contact() {
        let mut f = fake();
        let electron = Window {
            handle: "0x8".into(),
            class: CHROMIUM_CLASS.into(),
            ..win("main.rs - Code", "Code.exe")
        };
        f.windows = vec![electron];
        f.checks = vec![("0x8", CLEAR)];
        let stub = vec![node(0, "Window", "main.rs - Code", "Code.exe")];
        let mut built = stub.clone();
        built.push(node(1, DOCUMENT, "main.rs", "Code.exe"));
        f.trees = std::cell::RefCell::new(vec![stub.clone(), built]);
        let got = ask(&f, &tree_request("0x8"));
        assert_eq!(f.settled.get(), 1);
        assert_eq!(got[0]["tree"].as_array().unwrap().len(), 2);
        assert!(got[0].get("building").is_none() && got[0].get("page_hidden").is_none());

        // built once: no more waiting, a page is there
        ask(&f, &tree_request("0x8"));
        assert_eq!(f.settled.get(), 1);
    }

    #[test]
    fn a_page_that_does_not_come_is_building_first_then_hidden() {
        let mut f = fake();
        f.windows = vec![browser("0x9", "News - Browser")];
        f.checks = vec![("0x9", CLEAR)];
        f.trees = std::cell::RefCell::new(vec![vec![node(
            0,
            "Window",
            "News - Browser",
            "portable-browser.exe",
        )]]);
        let got = ask(&f, &tree_request("0x9"));
        assert_eq!(got[0]["building"], true);
        assert!(got[0].get("page_hidden").is_none());
        let got = ask(&f, &tree_request("0x9"));
        assert_eq!(got[0]["page_hidden"], true);
        assert!(got[0].get("building").is_none());
        assert_eq!(f.settled.get(), 1, "only the first contact waits");
    }

    #[test]
    fn reaper_is_answered_from_its_folder() {
        let got = answer(br#"{"v":1,"op":"reaper"}"#, &fake());
        assert_eq!(got.reaper.unwrap().themes, ["a.ReaperTheme"]);
        assert!(got.error.is_empty() && !got.missing);
    }

    #[test]
    fn a_registry_key_is_read_only_from_the_list() {
        let f = fake();
        let got = ask(
            &f,
            concat!(
                r#"{"v":1,"op":"registry","path":"Software\\Microsoft\\Windows\\CurrentVersion\\Run"}"#,
                "\n",
                r#"{"v":1,"op":"registry","path":"Software\\Microsoft\\Windows\\CurrentVersion\\RunOnce"}"#,
                "\n",
                r#"{"v":1,"op":"registry","path":"Software\\Microsoft\\Protect"}"#,
                "\n",
                r#"{"v":1,"op":"registry"}"#,
                "\n",
            ),
        );
        assert_eq!(got[0]["key"]["values"][0]["name"], "OneDrive");
        assert_eq!(got[0]["key"]["values"][0]["type"], "string");
        assert_eq!(got[1]["missing"], true);
        assert!(got[2]["error"]
            .as_str()
            .unwrap()
            .contains("not on the list"));
        assert!(got[3]["error"]
            .as_str()
            .unwrap()
            .contains("not on the list"));
        assert_eq!(f.asked.borrow().len(), 2, "a refused path is never read");
    }

    fn ask1(desktop: &dyn Desktop, line: &str) -> Vec<serde_json::Value> {
        ask(desktop, &format!("{line}\n"))
    }

    fn plan_line(op_extra: &str) -> String {
        let cases: serde_json::Value =
            serde_json::from_str(include_str!("../../../proto/desktop/guide-cases.json")).unwrap();
        let plan = &cases["plans"][0]["plan"];
        format!(r#"{{"v":1,"op":"guide_start","plan":{plan}{op_extra}}}"#)
    }

    #[test]
    fn a_guide_starts_reports_its_steps_and_stops() {
        let f = fake();
        let got = ask1(&f, &plan_line(""));
        let id = got[0]["guide"].as_str().unwrap().to_string();
        let busy = ask1(&f, &plan_line(""));
        assert!(busy[0]["error"].as_str().unwrap().contains("running"));
        let status = ask1(
            &f,
            &format!(r#"{{"v":1,"op":"guide_status","guide":"{id}","after":0}}"#),
        );
        assert_eq!(status[0]["events"][0]["state"], "active");
        assert!(status[0].get("ended").is_none());
        let stop = ask1(
            &f,
            &format!(r#"{{"v":1,"op":"guide_control","guide":"{id}","do":"stop"}}"#),
        );
        assert!(stop[0].get("gone").is_none());
        let status = ask1(
            &f,
            &format!(r#"{{"v":1,"op":"guide_status","guide":"{id}","after":1}}"#),
        );
        assert_eq!(status[0]["events"][0]["state"], "stopped");
        assert_eq!(status[0]["ended"], true);
        let other = ask1(&f, r#"{"v":1,"op":"guide_status","guide":"x-1","after":0}"#);
        assert_eq!(other[0]["gone"], true);
        let bad = ask1(
            &f,
            &format!(r#"{{"v":1,"op":"guide_control","guide":"{id}","do":"click"}}"#),
        );
        assert!(bad[0]["error"].is_string());
    }

    #[test]
    fn a_plan_is_checked_again_with_the_requests_deny_list() {
        let f = fake();
        let got = ask1(&f, &plan_line(r#","deny":["systemsettings.exe"]"#));
        assert_eq!(got[0]["refused"]["code"], "denied_target");
        assert_eq!(got[0]["refused"]["step"], 0);
        let none = ask1(&f, r#"{"v":1,"op":"guide_start"}"#);
        assert!(none[0]["error"].is_string());
    }

    #[test]
    fn the_largest_plan_the_check_lets_through_fits_in_a_request_line() {
        // every text at its longest, in a character JSON writers escape to six bytes (Go escapes
        // U+2028); window classes and automation ids too
        let wide = |n: usize| "\u{2028}".repeat(n);
        let target = serde_json::json!({
            "window": {"process": format!("{}.exe", "p".repeat(60)), "class": wide(128)},
            "path": (0..16)
                .map(|_| serde_json::json!({"control_type": "x".repeat(32), "name": wide(200)}))
                .collect::<Vec<_>>(),
            "automation_id": wide(128),
        });
        let step = serde_json::json!({
            "open": {"kind": "explorer_select", "path": format!("C:\\{}", "a".repeat(257))},
            "target": target,
            // a line refuses U+2028; Go escapes `<` to six bytes too
            "say": "<".repeat(120),
            "expect": {"kind": "toggled", "state": "on", "target": target},
            "timeout_s": 600,
        });
        let plan = serde_json::json!({"v": 1, "steps": vec![step; 12]});
        let f = fake();
        assert!(guide::check(&plan, &Rules::new(&[])).is_ok());
        let line = format!("{{\"v\":1,\"op\":\"guide_start\",\"plan\":{plan}}}\n")
            .replace('\u{2028}', "\\u2028")
            .replace('<', "\\u003c");
        assert!(line.len() < MAX_REQUEST, "{}", line.len());
        let got = ask(&f, &line);
        assert!(got[0]["guide"].is_string(), "{got:?}");
    }

    #[test]
    fn a_full_plan_fits_in_a_request_line() {
        let f = fake();
        let cases: serde_json::Value =
            serde_json::from_str(include_str!("../../../proto/desktop/guide-cases.json")).unwrap();
        let mut plan = cases["plans"][0]["plan"].clone();
        let mut big = plan["steps"][0].clone();
        big["target"]["path"] = serde_json::Value::Array(
            (0..16)
                .map(|_| serde_json::json!({"control_type": "Group", "name": "x".repeat(200)}))
                .collect(),
        );
        big["expect"] = serde_json::json!({"kind": "appears", "target": big["target"].clone()});
        plan["steps"] = serde_json::Value::Array(vec![big; 12]);
        let line = format!("{{\"v\":1,\"op\":\"guide_start\",\"plan\":{plan}}}\n");
        assert!(line.len() < MAX_REQUEST, "{}", line.len());
        let got = ask(&f, &line);
        assert!(got[0]["guide"].is_string(), "{got:?}");
    }

    #[test]
    fn the_browser_ops_say_when_no_browser_is_connected_and_relay_one_that_is() {
        use std::io::{BufReader, Write as _};
        let f = fake();
        let r = ask(
            &f,
            r#"{"v":1,"op":"browser_tabs"}
"#,
        );
        assert_eq!(r[0]["no_browser"], true);
        assert_eq!(r[0]["tabs"], serde_json::json!([]));
        let r = ask(
            &f,
            r#"{"v":1,"op":"browser_page","browser":"chrome.exe","tab":7}
"#,
        );
        assert_eq!(r[0]["no_browser"], true);
        assert!(r[0].get("page").is_none());

        // a fake extension: lists one tab and gives its page
        let (from_helper, to_ext) = std::io::pipe().unwrap();
        let (from_ext, mut to_helper) = std::io::pipe().unwrap();
        std::thread::spawn(move || {
            let mut lines = BufReader::new(from_helper).lines();
            while let Some(Ok(line)) = lines.next() {
                let req: serde_json::Value = serde_json::from_str(&line).unwrap();
                let mut a = if req["op"] == "tabs" {
                    serde_json::json!({"tabs": [{"tab": 7, "url": "https://example.org/", "title": "Example"}]})
                } else {
                    serde_json::json!({"page": {"tab": 7, "url": "https://example.org/", "title": "Example", "text": "# Hello"}})
                };
                a["id"] = req["id"].clone();
                writeln!(to_helper, "{a}").unwrap();
            }
        });
        f.browsers.add(browser::Conn::start(
            "chrome.exe",
            BufReader::new(from_ext),
            Box::new(to_ext),
        ));
        let r = ask(
            &f,
            r#"{"v":1,"op":"browser_tabs"}
"#,
        );
        assert_eq!(r[0]["tabs"][0]["browser"], "chrome.exe");
        assert!(r[0].get("no_browser").is_none());
        let r = ask(
            &f,
            r#"{"v":1,"op":"browser_page","browser":"chrome.exe","tab":7}
"#,
        );
        assert_eq!(r[0]["page"]["text"], "# Hello");
        // the person's deny list reaches the browser too
        let r = ask(
            &f,
            r#"{"v":1,"op":"browser_page","browser":"chrome.exe","tab":7,"deny":["chrome.exe"]}
"#,
        );
        assert_eq!(r[0]["withheld"], 1);
    }

    #[test]
    fn a_capture_is_of_one_listed_window_that_the_rules_let_through() {
        let mut f = fake();
        for (i, w) in f.windows.iter_mut().enumerate() {
            w.handle = format!("0x{i}");
        }
        let first = f.windows[3].handle.clone(); // "Diary", notes.exe
        f.trees = std::cell::RefCell::new(vec![vec![
            node(0, "Window", "Diary", "notes.exe"),
            node(1, "Pane", "", "notes.exe"),
        ]]);
        let r = ask(
            &f,
            &format!("{{\"v\":1,\"op\":\"capture\",\"handle\":\"{first}\"}}\n"),
        );
        assert_eq!(r[0]["image"]["content_type"], "image/jpeg");
        assert_eq!(r[0]["window"]["process"], "notes.exe");
        assert!(r[0]["image"]["data"].as_str().unwrap().starts_with("/9j/"));
        // a big picture is taken again smaller until it fits
        let sides: Vec<u32> = f.captures.borrow().iter().map(|(_, s)| *s).collect();
        assert_eq!(sides, [1280, 960]);
        // a password manager and Topcoat itself are never taken; nor a window not listed
        for h in [f.windows[1].handle.clone(), f.windows[2].handle.clone()] {
            let r = ask(
                &f,
                &format!("{{\"v\":1,\"op\":\"capture\",\"handle\":\"{h}\"}}\n"),
            );
            assert_eq!(r[0]["withheld"], 1, "{h}");
            assert!(r[0].get("image").is_none());
        }
        let r = ask(&f, "{\"v\":1,\"op\":\"capture\",\"handle\":\"0xdead\"}\n");
        assert!(r[0]["error"].as_str().unwrap().contains("no such window"));
        // the person's own deny list too
        let r = ask(
            &f,
            &format!(
                "{{\"v\":1,\"op\":\"capture\",\"handle\":\"{first}\",\"deny\":[\"notes.exe\"]}}\n"
            ),
        );
        assert_eq!(r[0]["withheld"], 1);
        assert_eq!(
            f.captures.borrow().len(),
            2,
            "nothing withheld was captured"
        );
    }

    #[test]
    fn a_capture_is_withheld_when_the_window_hosts_a_withheld_program() {
        // the picture shows a hosted child window too: the same element check as `tree`
        for hosted in [
            node(1, "Pane", "Vault", "keepassxc.exe"),
            node(1, "Pane", "", ""),
            node(1, "Window", "InPrivate", "notes.exe"),
        ] {
            let mut f = fake();
            for (i, w) in f.windows.iter_mut().enumerate() {
                w.handle = format!("0x{i}");
            }
            let h = f.windows[3].handle.clone();
            f.trees = std::cell::RefCell::new(vec![vec![
                node(0, "Window", "Diary", "notes.exe"),
                hosted.clone(),
            ]]);
            let r = ask(
                &f,
                &format!("{{\"v\":1,\"op\":\"capture\",\"handle\":\"{h}\"}}\n"),
            );
            assert_eq!(r[0]["withheld"], 1, "{hosted:?}");
            assert!(r[0].get("image").is_none());
            assert!(f.captures.borrow().is_empty(), "{hosted:?}");
        }
        // no tree to check: no picture either
        let mut f = fake();
        for (i, w) in f.windows.iter_mut().enumerate() {
            w.handle = format!("0x{i}");
        }
        let h = f.windows[3].handle.clone();
        let r = ask(
            &f,
            &format!("{{\"v\":1,\"op\":\"capture\",\"handle\":\"{h}\"}}\n"),
        );
        assert!(r[0]["error"].is_string() && r[0].get("image").is_none());
        assert!(f.captures.borrow().is_empty());
    }
}
