//! What is never read (D131): the fixed lists of `proto/desktop/deny.json`, compiled in, plus the
//! programs the node adds from `config.tools.desktop_deny`. The node filters again with the same
//! lists (`node/internal/deskhelper`).

use serde::Deserialize;

use crate::protocol::{Element, Window};

const DENY_JSON: &str = include_str!("../../../proto/desktop/deny.json");
pub const MAX_WINDOWS: usize = 100;
pub const MAX_CHAIN: usize = 32;
pub const MAX_TEXT: usize = 300;

#[derive(Deserialize)]
struct DenyFile {
    processes: Vec<String>,
    own: Vec<String>,
    private_title_markers: Vec<String>,
}

pub struct Rules {
    processes: Vec<String>,
    title_markers: Vec<String>,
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
        let title_markers = f
            .private_title_markers
            .iter()
            .map(|m| m.to_lowercase())
            .collect();
        Rules {
            processes,
            title_markers,
        }
    }

    fn denied_process(&self, p: &str) -> bool {
        let name = p
            .rsplit(['\\', '/'])
            .next()
            .unwrap_or(p)
            .trim()
            .to_lowercase();
        self.processes.contains(&name)
    }

    fn private_title(&self, t: &str) -> bool {
        let t = t.to_lowercase();
        self.title_markers.iter().any(|m| t.contains(m.as_str()))
    }

    /// Drops withheld windows (a window without a process name cannot be checked and is
    /// withheld), caps the list and its texts; returns what is kept and how many were withheld.
    pub fn filter_windows(&self, all: Vec<Window>) -> (Vec<Window>, usize) {
        let mut kept = Vec::new();
        let mut withheld = 0;
        for mut w in all {
            if w.process.is_empty()
                || self.denied_process(&w.process)
                || self.private_title(&w.title)
            {
                withheld += 1;
                continue;
            }
            if kept.len() == MAX_WINDOWS {
                continue;
            }
            w.title = cut(&w.title);
            w.process = cut(&w.process);
            kept.push(w);
        }
        (kept, withheld)
    }

    /// The chain, or None when any element of it belongs to a withheld program or window, or to
    /// a program that cannot be named (it cannot be checked; an elevated one is never named). A
    /// password field keeps no name. All elements are checked before the chain is cut.
    pub fn filter_focus(&self, chain: Vec<Element>) -> Option<Vec<Element>> {
        for e in &chain {
            if e.process.is_empty() || self.denied_process(&e.process) {
                return None;
            }
            if (e.control_type == "Window" || e.control_type == "Pane")
                && self.private_title(&e.name)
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
        chain.push(el(
            "Window",
            "Bank - InPrivate - Microsoft Edge",
            "msedge.exe",
        ));
        assert!(r.filter_focus(chain.clone()).is_none());
        chain.pop();
        assert_eq!(r.filter_focus(chain).unwrap().len(), MAX_CHAIN);
    }

    #[test]
    fn an_element_of_an_unnamed_program_withholds_the_chain() {
        let r = Rules::new(&[]);
        let chain = vec![el("Edit", "Search", ""), el("Window", "Admin", "app.exe")];
        assert!(r.filter_focus(chain).is_none());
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
