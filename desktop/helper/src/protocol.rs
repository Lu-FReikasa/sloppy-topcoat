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

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Bounds {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

/// One top-level window by roughly the Alt+Tab rule.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Window {
    pub handle: String,
    pub title: String,
    pub process: String,
    pub pid: u32,
    pub bounds: Bounds,
    pub monitor: i32,
    pub focused: bool,
}

/// One element of the focus chain. There is no value: version 1 reads none.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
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
            Ok(all) => {
                let (kept, withheld) = rules.filter_windows(all);
                reply.windows = Some(kept);
                reply.withheld = withheld;
            }
            Err(e) => reply.error = e,
        },
        "focus" => match desktop.focus() {
            Ok(chain) => match rules.filter_focus(chain) {
                Some(kept) => reply.focus = Some(kept),
                None => {
                    reply.focus = Some(Vec::new());
                    reply.withheld = 1;
                }
            },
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
    }

    impl Desktop for Fake {
        fn windows(&self) -> Result<Vec<Window>, String> {
            Ok(self.windows.clone())
        }
        fn focus(&self) -> Result<Vec<Element>, String> {
            Ok(self.focus.clone())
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
