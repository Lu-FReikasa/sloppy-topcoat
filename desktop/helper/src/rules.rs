//! What is never read (D131): the fixed lists of `proto/desktop/deny.json`, compiled in, plus the
//! programs the node adds from `config.tools.desktop_deny`. The node filters again with the same
//! lists (`node/internal/deskhelper`).

use serde::Deserialize;

use crate::protocol::{Element, TreeNode, Window, CLEAR, PRIVATE};

const DENY_JSON: &str = include_str!("../../../proto/desktop/deny.json");
pub const MAX_WINDOWS: usize = 100;
pub const MAX_CHAIN: usize = 32;
pub const MAX_TEXT: usize = 300;
/// The caps of a window's tree (#316): levels below the window, and elements sent.
pub const MAX_TREE_DEPTH: u32 = 8;
pub const MAX_TREE: usize = 400;
/// The most bytes the tree takes in a reply, so the reply stays below the node's 512 KiB cap
/// even when many elements carry long names: 400 elements with three 300-character texts each
/// can pass 1 MiB in JSON.
pub const MAX_TREE_BYTES: usize = 384 << 10;

#[derive(Deserialize)]
struct DenyFile {
    processes: Vec<String>,
    own: Vec<String>,
    private_title_markers: Vec<String>,
    browsers: Vec<String>,
    browsers_verified: Vec<String>,
    browser_classes: Vec<String>,
    private_app_id_markers: Vec<String>,
    private_args: Vec<String>,
}

pub struct Rules {
    processes: Vec<String>,
    title_markers: Vec<String>,
    browsers: Vec<String>,
    browsers_verified: Vec<String>,
    browser_classes: Vec<String>,
    app_id_markers: Vec<String>,
    private_args: Vec<String>,
}

fn lower(list: &[String]) -> Vec<String> {
    list.iter().map(|m| m.to_lowercase()).collect()
}

/// The image name of a process path (`C:\…\chrome.exe` → `chrome.exe`), lower case.
fn image(p: &str) -> String {
    p.rsplit(['\\', '/'])
        .next()
        .unwrap_or(p)
        .trim()
        .to_lowercase()
}

impl Rules {
    pub fn new(extra: &[String]) -> Rules {
        let f: DenyFile =
            serde_json::from_str(DENY_JSON).expect("proto/desktop/deny.json is valid");
        let mut processes: Vec<String> = Vec::new();
        for p in f.processes.iter().chain(f.own.iter()).chain(extra.iter()) {
            let p = p.trim().to_lowercase();
            if !p.is_empty() && !processes.contains(&p) {
                processes.push(p);
            }
        }
        Rules {
            processes,
            title_markers: lower(&f.private_title_markers),
            browsers: lower(&f.browsers),
            browsers_verified: lower(&f.browsers_verified),
            browser_classes: lower(&f.browser_classes),
            app_id_markers: lower(&f.private_app_id_markers),
            private_args: lower(&f.private_args),
        }
    }

    fn denied_process(&self, p: &str) -> bool {
        self.processes.contains(&image(p))
    }

    /// Is this program (a path or an image name) one that is never read: the fixed lists, Topcoat's
    /// own programs and the person's additions? For a browser the extension reads (#322).
    pub fn program_denied(&self, p: &str) -> bool {
        self.denied_process(p)
    }

    /// Does a title (or the name of a browser's own control) mark a private window?
    pub fn private_title(&self, t: &str) -> bool {
        let t = t.to_lowercase();
        self.title_markers.iter().any(|m| t.contains(m.as_str()))
    }

    /// A browser's window (by program, or by window class for a renamed or unlisted one) is read
    /// only after the second check said "clear": a private window's title need not say so.
    pub fn needs_private_check(&self, process: &str, class: &str) -> bool {
        self.browsers.contains(&image(process))
            || (!class.is_empty() && self.browser_classes.contains(&class.to_lowercase()))
    }

    /// A listed browser whose private-window marker has not been confirmed on a real machine
    /// (#362): every window of it is withheld whole, whatever the second check says, so it is not
    /// even asked.
    pub fn unverified_browser(&self, process: &str) -> bool {
        let p = image(process);
        self.browsers.contains(&p) && !self.browsers_verified.contains(&p)
    }

    /// Does the chain lie in (or touch) an unverified browser?
    pub fn unverified_chain(&self, chain: &[Element]) -> bool {
        chain.iter().any(|e| self.unverified_browser(&e.process))
    }

    fn private_app_id(&self, app_id: &str) -> bool {
        let a = app_id.to_lowercase();
        !a.is_empty() && self.app_id_markers.iter().any(|m| a.contains(m.as_str()))
    }

    /// Was a program started for private browsing (`chrome.exe --incognito`, `firefox.exe
    /// -private-window`)? Every argument is compared whole, or up to a `=`.
    pub fn private_command_line(&self, line: &str) -> bool {
        line.split_whitespace()
            .map(|a| a.trim_matches('"').to_lowercase())
            .any(|a| {
                self.private_args.iter().any(|p| {
                    a == *p || (a.starts_with(p.as_str()) && a[p.len()..].starts_with('='))
                })
            })
    }

    /// Withheld whatever else it shows: a private title, AppUserModelID or second check, a browser
    /// whose second check did not come back clear, or an unverified browser.
    fn private_window(
        &self,
        title: &str,
        process: &str,
        class: &str,
        app_id: &str,
        check: &str,
    ) -> bool {
        self.unverified_browser(process)
            || self.private_title(title)
            || self.private_app_id(app_id)
            || check == PRIVATE
            || (self.needs_private_check(process, class) && check != CLEAR)
    }

    /// Drops withheld windows (a window without a process name cannot be checked and is
    /// withheld), caps the list and its texts; returns what is kept, how many were withheld and
    /// how many of those because their browser is unverified.
    pub fn filter_windows(&self, all: Vec<Window>) -> (Vec<Window>, usize, usize) {
        let mut kept = Vec::new();
        let mut withheld = 0;
        let mut unverified = 0;
        for mut w in all {
            if self.unverified_browser(&w.process) {
                unverified += 1;
            }
            if w.process.is_empty()
                || self.denied_process(&w.process)
                || self.private_window(&w.title, &w.process, &w.class, &w.app_id, &w.private_check)
            {
                withheld += 1;
                continue;
            }
            if kept.len() == MAX_WINDOWS {
                continue;
            }
            w.title = cut(&w.title);
            w.process = cut(&w.process);
            w.class = cut(&w.class);
            kept.push(w);
        }
        (kept, withheld, unverified)
    }

    /// The chain, or None when any element of it belongs to a withheld program or window, or to
    /// a program that cannot be named (it cannot be checked; an elevated one is never named). A
    /// chain inside a browser is read only when its top-level window (the last element) passed
    /// the second check, and never when it touches an unverified browser. A password field keeps
    /// no name. All elements are checked before the chain is cut.
    pub fn filter_focus(&self, chain: Vec<Element>) -> Option<Vec<Element>> {
        if self.unverified_chain(&chain) {
            return None;
        }
        let top_check = chain.last().map(|e| e.private_check.as_str()).unwrap_or("");
        for e in &chain {
            if e.process.is_empty() || self.denied_process(&e.process) {
                return None;
            }
            if (e.control_type == "Window" || e.control_type == "Pane")
                && self.private_title(&e.name)
            {
                return None;
            }
            if self.private_app_id(&e.app_id)
                || e.private_check == PRIVATE
                || (self.needs_private_check(&e.process, &e.class) && top_check != CLEAR)
            {
                return None;
            }
        }
        Some(
            chain
                .into_iter()
                .take(MAX_CHAIN)
                .map(|mut e| {
                    if e.is_password {
                        e.name.clear();
                    }
                    e.control_type = cut(&e.control_type);
                    e.name = cut(&e.name);
                    e.automation_id = cut(&e.automation_id);
                    e.class = cut(&e.class);
                    e.process = cut(&e.process);
                    e
                })
                .collect(),
        )
    }
}

fn cut(s: &str) -> String {
    if s.chars().count() <= MAX_TEXT {
        return s.to_string();
    }
    let mut out: String = s.chars().take(MAX_TEXT).collect();
    out.push('…');
    out
}

/// The rules for guides (#318).
impl Rules {
    /// Why a program may never be a guide's target or awaited window: `denied_target` (the deny
    /// list, Topcoat's own programs, the request's `deny`) or `browser_target` (a listed browser:
    /// its page is not readable, and Topcoat's web GUI may be in it).
    pub fn guide_refusal(&self, process: &str) -> Option<&'static str> {
        let p = image(process);
        if self.processes.contains(&p) {
            Some("denied_target")
        } else if self.browsers.contains(&p) {
            Some("browser_target")
        } else {
            None
        }
    }

    /// May the frame be drawn while this window is in front? Never over a window the frame
    /// must not cover ([`Rules::frame_withheld`]).
    pub fn frame_allowed_over(&self, w: &Window) -> bool {
        !self.frame_withheld(w)
    }

    /// The one rule for every window the frame and its line could be drawn over, the window in
    /// front as well as those meeting the frame's reach: a withheld window (the deny list,
    /// Topcoat's own programs, a private or unverified browser window, a program that cannot be
    /// named), any window of a listed browser (Topcoat's web GUI may be in it), a browser-class
    /// window that names Topcoat, and a window owned by a listed browser, a denied program or a
    /// program that cannot be named (an extension popup, a password manager's dialog), whatever
    /// its own program.
    pub fn frame_withheld(&self, w: &Window) -> bool {
        self.window_withheld(w)
            || self.browsers.contains(&image(&w.process))
            || (self.needs_private_check(&w.process, &w.class)
                && w.title.to_lowercase().contains("topcoat"))
            || (w.owned
                && (w.owner_process.is_empty()
                    || self.browsers.contains(&image(&w.owner_process))
                    || self.denied_process(&w.owner_process)))
    }
}

/// The rules for one window's tree (#316).
impl Rules {
    /// Would `windows` withhold this window? (The same rules, for one window.)
    pub fn window_withheld(&self, w: &Window) -> bool {
        w.process.is_empty()
            || self.denied_process(&w.process)
            || self.private_window(&w.title, &w.process, &w.class, &w.app_id, &w.private_check)
    }

    /// A window as `windows` passes it on: its texts cut.
    pub fn cut_window(&self, mut w: Window) -> Window {
        w.title = cut(&w.title);
        w.process = cut(&w.process);
        w.class = cut(&w.class);
        w
    }

    /// The tree, or None when any element of it belongs to a withheld program, to a program that
    /// cannot be named, or is a window or pane named like a private one: a window can host
    /// another program's elements, so every element is checked, all of them before the tree is
    /// cut to [`MAX_TREE_DEPTH`] levels and [`MAX_TREE`] elements. A password field keeps no
    /// name. The bool says the caps left something out.
    pub fn filter_tree(&self, nodes: Vec<TreeNode>) -> Option<(Vec<TreeNode>, bool)> {
        for n in &nodes {
            if n.process.is_empty() || self.denied_process(&n.process) {
                return None;
            }
            if (n.control_type == "Window" || n.control_type == "Pane")
                && self.private_title(&n.name)
            {
                return None;
            }
        }
        let total = nodes.len();
        let mut bytes = 0;
        let mut kept: Vec<TreeNode> = Vec::new();
        for mut n in nodes.into_iter().filter(|n| n.depth <= MAX_TREE_DEPTH) {
            if kept.len() == MAX_TREE {
                break;
            }
            if n.is_password {
                n.name.clear();
            }
            n.control_type = cut(&n.control_type);
            n.name = cut(&n.name);
            n.automation_id = cut(&n.automation_id);
            n.class = cut(&n.class);
            n.process = cut(&n.process);
            // the element's own size in the reply, plus its separator
            bytes += serde_json::to_vec(&n).map_or(usize::MAX / 2, |b| b.len() + 1);
            if bytes > MAX_TREE_BYTES {
                break;
            }
            kept.push(n);
        }
        let truncated = kept.len() < total;
        Some((kept, truncated))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_fixed_lists_hold_password_managers_prompts_and_topcoat_itself() {
        let r = Rules::new(&[]);
        for p in [
            "KeePass.exe",
            r"C:\Program Files\Bitwarden\Bitwarden.exe",
            "consent.exe",
            "CredentialUIBroker.exe",
            "topcoat-desktop.exe",
            "topcoat-desktop-helper.exe",
        ] {
            assert!(r.denied_process(p), "{p} is not withheld");
        }
        assert!(!r.denied_process("notepad.exe"));
        assert!(r.private_title("New InPrivate tab - Microsoft Edge"));
    }

    #[test]
    fn no_browser_counts_as_verified_before_a_real_machine_confirmed_it() {
        let r = Rules::new(&[]);
        let f: DenyFile = serde_json::from_str(DENY_JSON).unwrap();
        for b in &f.browsers {
            assert_eq!(
                r.unverified_browser(b),
                !f.browsers_verified.contains(b),
                "{b}"
            );
        }
        for v in &f.browsers_verified {
            assert!(
                f.browsers.contains(v),
                "{v} is verified but no listed browser"
            );
        }
        assert!(!r.unverified_browser("code.exe"), "only listed browsers");
    }

    #[test]
    fn a_person_can_only_lengthen_the_list() {
        let r = Rules::new(&[" Notes.EXE ".to_string()]);
        assert!(r.denied_process("notes.exe") && r.denied_process("keepass.exe"));
    }

    fn el(control_type: &str, name: &str, process: &str) -> Element {
        Element {
            control_type: control_type.into(),
            name: name.into(),
            process: process.into(),
            ..Element::default()
        }
    }

    #[test]
    fn a_focus_chain_is_checked_whole_before_it_is_cut() {
        let mut r = Rules::new(&[]);
        r.browsers_verified = vec!["msedge.exe".into()];
        // a field deep inside a page of a private window: the window is beyond MAX_CHAIN
        let mut chain: Vec<Element> = (0..MAX_CHAIN + 5)
            .map(|i| el("Group", &format!("g{i}"), "msedge.exe"))
            .collect();
        // even a top-level window whose second check came back clear: the title still counts
        let mut top = el("Window", "Bank - InPrivate - Microsoft Edge", "msedge.exe");
        top.private_check = CLEAR.into();
        chain.push(top.clone());
        assert!(r.filter_focus(chain.clone()).is_none());
        top.name = "Bank - Microsoft Edge".into();
        *chain.last_mut().unwrap() = top;
        assert_eq!(r.filter_focus(chain).unwrap().len(), MAX_CHAIN);
    }

    #[test]
    fn an_element_of_an_unnamed_program_withholds_the_chain() {
        let r = Rules::new(&[]);
        let chain = vec![el("Edit", "Search", ""), el("Window", "Admin", "app.exe")];
        assert!(r.filter_focus(chain).is_none());
    }

    #[derive(Deserialize)]
    struct Cases {
        windows: Vec<WindowCase>,
        focus: Vec<FocusCase>,
        command_lines: Vec<LineCase>,
    }
    #[derive(Deserialize)]
    struct WindowCase {
        why: String,
        #[serde(default)]
        verified: Vec<String>,
        window: Window,
        withheld: bool,
        #[serde(default)]
        unverified: bool,
    }
    #[derive(Deserialize)]
    struct FocusCase {
        why: String,
        #[serde(default)]
        verified: Vec<String>,
        chain: Vec<Element>,
        withheld: bool,
        #[serde(default)]
        unverified: bool,
    }
    #[derive(Deserialize)]
    struct LineCase {
        line: String,
        private: bool,
    }

    /// The cases the node's tests run too (node/internal/deskhelper): both sides decide alike.
    #[test]
    fn the_shared_private_window_cases() {
        let cases: Cases =
            serde_json::from_str(include_str!("../../../proto/desktop/private-cases.json"))
                .unwrap();
        let mut r = Rules::new(&[]);
        for c in cases.windows {
            r.browsers_verified = lower(&c.verified);
            let (_, withheld, unverified) = r.filter_windows(vec![c.window]);
            assert_eq!(withheld == 1, c.withheld, "{}", c.why);
            assert_eq!(unverified == 1, c.unverified, "{}", c.why);
        }
        for c in cases.focus {
            r.browsers_verified = lower(&c.verified);
            assert_eq!(r.unverified_chain(&c.chain), c.unverified, "{}", c.why);
            assert_eq!(r.filter_focus(c.chain).is_none(), c.withheld, "{}", c.why);
        }
        for c in cases.command_lines {
            assert_eq!(r.private_command_line(&c.line), c.private, "{}", c.line);
        }
    }

    #[test]
    fn texts_are_cut_by_characters() {
        let w = Window {
            title: "ä".repeat(MAX_TEXT + 3),
            process: "x.exe".into(),
            ..Window::default()
        };
        let (kept, _, _) = Rules::new(&[]).filter_windows(vec![w]);
        assert_eq!(kept[0].title.chars().count(), MAX_TEXT + 1);
    }

    fn tn(depth: u32, name: &str, process: &str) -> TreeNode {
        TreeNode {
            depth,
            control_type: "Group".into(),
            name: name.into(),
            process: process.into(),
            ..TreeNode::default()
        }
    }

    #[test]
    fn a_tree_is_checked_whole_before_it_is_cut() {
        let r = Rules::new(&[]);
        // deeper than the cap and past the element cap: a password manager's element still counts
        let mut nodes: Vec<TreeNode> = (0..MAX_TREE as u32 + 50)
            .map(|i| tn(i.min(MAX_TREE_DEPTH + 3), &format!("n{i}"), "app.exe"))
            .collect();
        nodes.push(tn(MAX_TREE_DEPTH + 3, "vault", "KeePassXC.exe"));
        assert!(r.filter_tree(nodes.clone()).is_none());
        nodes.pop();
        nodes.push(tn(1, "", ""));
        assert!(r.filter_tree(nodes.clone()).is_none(), "an unnamed program");
        nodes.pop();
        let mut private = tn(1, "New Incognito tab", "app.exe");
        private.control_type = "Pane".into();
        nodes.push(private);
        assert!(
            r.filter_tree(nodes.clone()).is_none(),
            "a private window inside"
        );
        nodes.pop();

        let (kept, truncated) = r.filter_tree(nodes).unwrap();
        assert!(truncated);
        assert!(kept.iter().all(|n| n.depth <= MAX_TREE_DEPTH));
        assert_eq!(kept.len(), MAX_TREE_DEPTH as usize + 1);
    }

    #[test]
    fn a_tree_is_cut_at_its_element_cap_and_its_texts() {
        let r = Rules::new(&[]);
        let mut nodes: Vec<TreeNode> = (0..MAX_TREE + 1)
            .map(|i| tn(1, &format!("n{i}"), "app.exe"))
            .collect();
        nodes[0].name = "x".repeat(MAX_TEXT + 9);
        nodes[1].is_password = true;
        let (kept, truncated) = r.filter_tree(nodes.clone()).unwrap();
        assert!(truncated);
        assert_eq!(kept.len(), MAX_TREE);
        assert_eq!(kept[0].name.chars().count(), MAX_TEXT + 1);
        assert_eq!(kept[1].name, "");
        nodes.truncate(MAX_TREE);
        assert!(!r.filter_tree(nodes).unwrap().1);
    }

    #[test]
    fn a_tree_of_long_names_stays_below_the_reply_cap() {
        let r = Rules::new(&[]);
        // 400 elements with three long texts in a script of three-byte characters
        let long = "\u{65e5}".repeat(MAX_TEXT + 50);
        let nodes: Vec<TreeNode> = (0..MAX_TREE)
            .map(|_| TreeNode {
                automation_id: long.clone(),
                class: long.clone(),
                ..tn(1, &long, "app.exe")
            })
            .collect();
        let (kept, truncated) = r.filter_tree(nodes).unwrap();
        assert!(truncated);
        assert!(!kept.is_empty());
        assert!(serde_json::to_vec(&kept).unwrap().len() <= MAX_TREE_BYTES);
    }

    #[test]
    fn one_window_is_withheld_by_the_same_rules_as_the_list() {
        let r = Rules::new(&[]);
        let w = |title: &str, process: &str| Window {
            title: title.into(),
            process: process.into(),
            ..Window::default()
        };
        for (window, withheld) in [
            (w("Settings", "SystemSettings.exe"), false),
            (w("vault", "KeePassXC.exe"), true),
            (w("Admin", ""), true),
            (w("Bank - InPrivate", "app.exe"), true),
            (w("News - Google Chrome", "chrome.exe"), true),
        ] {
            assert_eq!(r.window_withheld(&window), withheld, "{}", window.title);
            assert_eq!(r.filter_windows(vec![window]).1 == 1, withheld);
        }
    }
}
