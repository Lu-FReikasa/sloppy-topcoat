//! The wire format between the node service and this helper (D131, version 1): one JSON request
//! line, one JSON reply line. The node's side is `node/internal/deskhelper`; both only read.

use std::io::{BufRead, Read, Write};

use serde::{Deserialize, Serialize};

use crate::rules::Rules;

pub const VERSION: u32 = 1;
const MAX_REQUEST: usize = 4 << 10;

#[derive(Debug, Deserialize)]
pub struct Request {
    pub v: u32,
    pub op: String,
    #[serde(default)]
    pub deny: Vec<String>,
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

#[derive(Debug, Default, Serialize)]
pub struct Reply {
    pub v: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub windows: Option<Vec<Window>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub focus: Option<Vec<Element>>,
    #[serde(skip_serializing_if = "is_zero")]
    pub withheld: usize,
    /// How many of the withheld windows (for a focus chain: 1) belong to a listed browser whose
    /// private-window marker is not yet confirmed on a real machine (#362).
    #[serde(skip_serializing_if = "is_zero")]
    pub browsers_unverified: usize,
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
    /// not be looked at whole. Asked only for the windows the rules want it for.
    fn private_check(&self, handle: &str) -> String;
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
                for w in all.iter_mut() {
                    // an unverified browser is withheld whole: no need to look into it
                    if rules.needs_private_check(&w.process, &w.class)
                        && !rules.unverified_browser(&w.process)
                    {
                        w.private_check = desktop.private_check(&w.handle);
                    }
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
                        top.private_check = desktop.private_check(&top.handle);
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
        _ => reply.error = "unknown request".into(),
    }
    reply
}

/// Serves one connection until it ends: a line in, a line out. A request longer than the cap ends
/// the connection, so a peer cannot make the helper buffer without bound.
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
        let reply = answer(&line, desktop);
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
        asked: std::cell::RefCell<Vec<String>>,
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
            self.checks
                .iter()
                .find(|(h, _)| *h == handle)
                .map(|(_, c)| c.to_string())
                .unwrap_or_else(|| UNKNOWN.to_string())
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
            asked: std::cell::RefCell::new(Vec::new()),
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
}
