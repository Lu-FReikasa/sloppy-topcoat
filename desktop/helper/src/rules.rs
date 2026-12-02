//! What is never read (D131): the fixed lists of `proto/desktop/deny.json`, compiled in, plus the
//! programs the node adds from `config.tools.desktop_deny`. The node filters again with the same
//! lists (`node/internal/deskhelper`).

use serde::Deserialize;

use crate::protocol::{Element, Window, CLEAR, PRIVATE};

const DENY_JSON: &str = include_str!("../../../proto/desktop/deny.json");
pub const MAX_WINDOWS: usize = 100;
pub const MAX_CHAIN: usize = 32;
pub const MAX_TEXT: usize = 300;

#[derive(Deserialize)]
struct DenyFile {
    processes: Vec<String>,
    own: Vec<String>,
    private_title_markers: Vec<String>,
    browsers: Vec<String>,
    browser_classes: Vec<String>,
    private_app_id_markers: Vec<String>,
    private_args: Vec<String>,
}

pub struct Rules {
    processes: Vec<String>,
    title_markers: Vec<String>,
    browsers: Vec<String>,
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
            browser_classes: lower(&f.browser_classes),
            app_id_markers: lower(&f.private_app_id_markers),
            private_args: lower(&f.private_args),
        }
    }

    fn denied_process(&self, p: &str) -> bool {
        self.processes.contains(&image(p))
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

    /// Withheld whatever else it shows: a private title, AppUserModelID or second check, or a
    /// browser whose second check did not come back clear.
    fn private_window(
        &self,
        title: &str,
        process: &str,
        class: &str,
        app_id: &str,
        check: &str,
    ) -> bool {
        self.private_title(title)
            || self.private_app_id(app_id)
            || check == PRIVATE
            || (self.needs_private_check(process, class) && check != CLEAR)
    }

    /// Drops withheld windows (a window without a process name cannot be checked and is
    /// withheld), caps the list and its texts; returns what is kept and how many were withheld.
    pub fn filter_windows(&self, all: Vec<Window>) -> (Vec<Window>, usize) {
        let mut kept = Vec::new();
        let mut withheld = 0;
        for mut w in all {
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
        (kept, withheld)
    }

    /// The chain, or None when any element of it belongs to a withheld program or window, or to
    /// a program that cannot be named (it cannot be checked; an elevated one is never named). A
    /// chain inside a browser is read only when its top-level window (the last element) passed
    /// the second check. A password field keeps no name. All elements are checked before the
    /// chain is cut.
    pub fn filter_focus(&self, chain: Vec<Element>) -> Option<Vec<Element>> {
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
        let r = Rules::new(&[]);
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
        window: Window,
        withheld: bool,
    }
    #[derive(Deserialize)]
    struct FocusCase {
        why: String,
        chain: Vec<Element>,
        withheld: bool,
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
        let r = Rules::new(&[]);
        for c in cases.windows {
            let (_, withheld) = r.filter_windows(vec![c.window]);
            assert_eq!(withheld == 1, c.withheld, "{}", c.why);
        }
        for c in cases.focus {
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
        let (kept, _) = Rules::new(&[]).filter_windows(vec![w]);
        assert_eq!(kept[0].title.chars().count(), MAX_TEXT + 1);
    }
}
