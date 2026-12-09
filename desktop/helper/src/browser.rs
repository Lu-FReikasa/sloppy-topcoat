//! The browser extension's side of the helper (#322, D131): the agent reads the pages of the tabs
//! the person allowed in the Topcoat browser extension (Chrome and Edge first).
//!
//! The browser starts this helper's program as its native messaging host (`com.topcoat.desktop`,
//! one process per connection, talking over stdin and stdout; no port). That host process only
//! relays: it connects to the helper of its session over a second pipe, which only the person's
//! own account may open and which the helper serves only to its own program, says which browser
//! started it, and passes the extension's messages on as lines ([`relay`]). The helper keeps one
//! connection per browser ([`Browsers`]) and asks it when the node asks (`browser_tabs`,
//! `browser_page`). Everything here only reads; a page's text is untrusted data.
//!
//! The rules (also in the extension, and again in the node): only tabs the person allowed with a
//! click on the extension's button, never a private window (the extension may not run there), no
//! field values at all (so never a password), nothing of Topcoat's own pages, only http and https
//! pages, and nothing of a browser the deny lists name.

use std::collections::HashMap;
use std::io::{self, BufRead, Read, Write};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::rules::Rules;

/// The native messaging host's name, as the host manifest and the extension name it.
#[cfg(test)]
pub const HOST_NAME: &str = "com.topcoat.desktop";
/// The most bytes of one message from the browser, and of one line on the helper's pipe. The
/// extension keeps a page well below it.
pub const MAX_MESSAGE: usize = 1 << 20;
/// The most characters of a page's text, of a title and of a URL.
pub const MAX_TEXT: usize = 60_000;
pub const MAX_TITLE: usize = 300;
pub const MAX_URL: usize = 2_000;
/// The most tabs a reply lists and links a page reply carries, and the longest link.
pub const MAX_TABS: usize = 50;
pub const MAX_LINKS: usize = 60;
pub const MAX_LINK_TEXT: usize = 120;
pub const MAX_LINK_URL: usize = 1_000;
/// The most bytes a page takes in the reply to the node (whose cap for a whole reply is 512 KiB).
pub const MAX_PAGE_BYTES: usize = 384 << 10;
/// How long the helper waits for a browser's answer.
pub const WAIT: Duration = Duration::from_secs(5);

/// One message from the browser: a 32-bit length in native byte order (little endian on
/// Windows), then that many bytes of JSON. `None` when the browser closed the stream.
pub fn read_frame<R: Read>(r: &mut R, max: usize) -> io::Result<Option<Vec<u8>>> {
    let mut len = [0u8; 4];
    match r.read_exact(&mut len) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::UnexpectedEof => return Ok(None),
        Err(e) => return Err(e),
    }
    let n = u32::from_le_bytes(len) as usize;
    if n > max {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "message too long",
        ));
    }
    let mut body = vec![0u8; n];
    r.read_exact(&mut body)?;
    Ok(Some(body))
}

/// One message to the browser, framed the same way. The browser takes at most 1 MiB.
pub fn write_frame<W: Write>(w: &mut W, body: &[u8]) -> io::Result<()> {
    if body.len() > MAX_MESSAGE {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "message too long",
        ));
    }
    w.write_all(&(body.len() as u32).to_le_bytes())?;
    w.write_all(body)?;
    w.flush()
}

/// Is this the origin a Chromium browser passes to its native messaging host
/// (`chrome-extension://<32 letters a-p>/`)? Anything else did not come from a browser.
pub fn extension_origin(arg: &str) -> bool {
    let Some(id) = arg
        .strip_prefix("chrome-extension://")
        .and_then(|r| r.strip_suffix('/'))
    else {
        return false;
    };
    id.len() == 32 && id.bytes().all(|b| (b'a'..=b'p').contains(&b))
}

/// The browser among the programs above the host process, nearest first (its parent, then that
/// one's parent): Chrome and Edge on Windows start a native messaging host through `cmd.exe`, so
/// the shell is passed over. The file name, lower case; None when no browser is left.
pub fn browser_in_chain(images: &[String]) -> Option<String> {
    images
        .iter()
        .map(|p| p.rsplit(['\\', '/']).next().unwrap_or("").to_lowercase())
        .find(|name| name != "cmd.exe" && name != "conhost.exe")
        .filter(|name| name.ends_with(".exe"))
}

/// The first line the host process sends the helper: which browser started it (the program of
/// its parent window, `chrome.exe`, `msedge.exe`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Hello {
    pub browser: String,
}

/// The host process (started by the browser): says hello, then passes every message of the
/// browser on to the helper as one JSON line and every line of the helper back as a message. A
/// message that is not JSON ends the relay. Returns when either side closes.
pub fn relay<BR, BW, HR, HW>(
    browser: &str,
    mut from_browser: BR,
    mut to_browser: BW,
    mut from_helper: HR,
    mut to_helper: HW,
) -> io::Result<()>
where
    BR: Read + Send + 'static,
    BW: Write + Send + 'static,
    HR: BufRead + Send + 'static,
    HW: Write + Send + 'static,
{
    let hello = serde_json::to_vec(&Hello {
        browser: browser.to_string(),
    })
    .map_err(io::Error::other)?;
    to_helper.write_all(&hello)?;
    to_helper.write_all(b"\n")?;
    to_helper.flush()?;
    // the helper's lines back to the browser, on a thread of their own
    let back = std::thread::spawn(move || -> io::Result<()> {
        loop {
            let Some(line) = read_line(&mut from_helper)? else {
                return Ok(());
            };
            write_frame(&mut to_browser, &line)?;
        }
    });
    let out = (|| -> io::Result<()> {
        while let Some(msg) = read_frame(&mut from_browser, MAX_MESSAGE)? {
            // compact JSON on one line: a message is checked to be JSON and can hold no newline
            let v: Value = serde_json::from_slice(&msg)
                .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "not JSON"))?;
            let mut line = serde_json::to_vec(&v).map_err(io::Error::other)?;
            line.push(b'\n');
            to_helper.write_all(&line)?;
            to_helper.flush()?;
        }
        Ok(())
    })();
    drop(to_helper); // the helper sees the end and drops the connection, which ends `back`
    let _ = back.join();
    out
}

/// One line of at most [`MAX_MESSAGE`] bytes, without its newline; `None` at the end.
fn read_line<R: BufRead>(r: &mut R) -> io::Result<Option<Vec<u8>>> {
    let mut line = Vec::new();
    let n = r
        .by_ref()
        .take(MAX_MESSAGE as u64 + 1)
        .read_until(b'\n', &mut line)?;
    if n == 0 {
        return Ok(None);
    }
    if line.last() != Some(&b'\n') {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "line too long"));
    }
    line.pop();
    Ok(Some(line))
}

/// A tab the person allowed.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Tab {
    pub browser: String,
    pub tab: u64,
    pub url: String,
    pub title: String,
}

/// A link of a page.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct PageLink {
    pub text: String,
    pub href: String,
}

/// What the extension read of one allowed tab: its visible text in reading order (headings
/// marked with `#`), its links, and how many form fields it left out (it reads no field values).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Page {
    pub browser: String,
    pub tab: u64,
    pub url: String,
    pub title: String,
    pub text: String,
    pub links: Vec<PageLink>,
    #[serde(skip_serializing_if = "is_zero")]
    pub fields_skipped: u32,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub truncated: bool,
    /// The extension found Topcoat's own marker on the page: never passed on.
    #[serde(skip_serializing)]
    pub topcoat: bool,
}

fn is_zero(n: &u32) -> bool {
    *n == 0
}

/// One connected browser: a request goes out as a line with an id, its answer comes back by that
/// id on the connection's reader thread.
pub struct Conn {
    browser: String,
    out: Mutex<Box<dyn Write + Send>>,
    pending: Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>>,
    next: AtomicU64,
    alive: Arc<AtomicBool>,
}

impl Conn {
    /// Starts reading the browser's answers. The connection is dead once its reader ends.
    pub fn start<R: BufRead + Send + 'static>(
        browser: &str,
        mut reader: R,
        writer: Box<dyn Write + Send>,
    ) -> Arc<Conn> {
        let pending: Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>> = Arc::default();
        let alive = Arc::new(AtomicBool::new(true));
        let (p, a) = (pending.clone(), alive.clone());
        std::thread::spawn(move || {
            while let Ok(Some(line)) = read_line(&mut reader) {
                let Ok(v) = serde_json::from_slice::<Value>(&line) else {
                    continue; // not an answer: ignored
                };
                let Some(id) = v.get("id").and_then(Value::as_u64) else {
                    continue;
                };
                if let Some(tx) = p.lock().ok().and_then(|mut m| m.remove(&id)) {
                    let _ = tx.send(v);
                }
            }
            a.store(false, Ordering::SeqCst);
            if let Ok(mut m) = p.lock() {
                m.clear(); // every waiting ask ends now
            }
        });
        Arc::new(Conn {
            browser: browser.to_lowercase(),
            out: Mutex::new(writer),
            pending,
            next: AtomicU64::new(1),
            alive,
        })
    }

    pub fn browser(&self) -> &str {
        &self.browser
    }

    pub fn alive(&self) -> bool {
        self.alive.load(Ordering::SeqCst)
    }

    /// Sends `req` (an object) with an id and waits at most `wait` for its answer.
    pub fn ask(&self, mut req: Value, wait: Duration) -> Result<Value, String> {
        if !self.alive() {
            return Err("the browser is gone".into());
        }
        let id = self.next.fetch_add(1, Ordering::SeqCst);
        req["id"] = json!(id);
        let (tx, rx) = mpsc::channel();
        self.pending
            .lock()
            .map_err(|_| "the browser connection broke")?
            .insert(id, tx);
        let mut line = serde_json::to_vec(&req).map_err(|e| e.to_string())?;
        line.push(b'\n');
        let sent = self
            .out
            .lock()
            .map_err(|_| "the browser connection broke".to_string())
            .and_then(|mut w| {
                w.write_all(&line)
                    .and_then(|_| w.flush())
                    .map_err(|e| e.to_string())
            });
        if let Err(e) = sent {
            self.forget(id);
            return Err(format!("the browser could not be asked: {e}"));
        }
        let got = rx.recv_timeout(wait);
        self.forget(id);
        got.map_err(|_| "the browser did not answer in time".to_string())
    }

    fn forget(&self, id: u64) {
        if let Ok(mut m) = self.pending.lock() {
            m.remove(&id);
        }
    }
}

/// The browsers connected now, one connection each (a new one replaces the old).
#[derive(Default)]
pub struct Browsers {
    conns: Mutex<Vec<Arc<Conn>>>,
}

/// Why a browser read gave nothing.
#[derive(Debug, PartialEq)]
pub enum Miss {
    /// No browser with the extension is connected.
    NoBrowser,
    /// This tab is not one the person allowed, or the page is not one that may be read.
    Withheld,
    Error(String),
}

fn cut(s: &str, max: usize) -> (String, bool) {
    match s.char_indices().nth(max) {
        Some((i, _)) => (s[..i].to_string(), true),
        None => (s.to_string(), false),
    }
}

/// Only http and https pages are read: no `file:`, no browser pages, no other extension.
fn web_url(url: &str) -> bool {
    let u = url.trim_start().to_ascii_lowercase();
    (u.starts_with("https://") || u.starts_with("http://")) && url.len() <= MAX_URL
}

/// A page's text without control characters other than line breaks and tabs.
fn plain(s: &str) -> String {
    s.chars()
        .filter(|c| !c.is_control() || *c == '\n' || *c == '\t')
        .collect()
}

impl Browsers {
    pub fn add(&self, conn: Arc<Conn>) {
        if let Ok(mut all) = self.conns.lock() {
            all.retain(|c| c.alive() && c.browser() != conn.browser());
            all.push(conn);
        }
    }

    fn live(&self) -> Vec<Arc<Conn>> {
        self.conns
            .lock()
            .map(|all| all.iter().filter(|c| c.alive()).cloned().collect())
            .unwrap_or_default()
    }

    /// The allowed tabs of every connected browser, and how many were withheld.
    pub fn tabs(&self, rules: &Rules, wait: Duration) -> Result<(Vec<Tab>, usize), Miss> {
        let conns = self.live();
        if conns.is_empty() {
            return Err(Miss::NoBrowser);
        }
        // a browser the person put on the deny list is not even asked; the others are asked at
        // once, so a request holds the helper's single pipe for one `wait` at most, not one per
        // browser (a guide's Stop waits behind it)
        let conns: Vec<_> = conns
            .into_iter()
            .filter(|c| !rules.program_denied(c.browser()))
            .collect();
        let answers: Vec<(Arc<Conn>, Result<Value, String>)> = std::thread::scope(|s| {
            let asks: Vec<_> = conns
                .iter()
                .map(|c| s.spawn(move || c.ask(json!({"op": "tabs"}), wait)))
                .collect();
            conns
                .iter()
                .cloned()
                .zip(asks)
                .map(|(c, a)| (c, a.join().unwrap_or_else(|_| Err("the ask failed".into()))))
                .collect()
        });
        let (mut out, mut withheld) = (Vec::new(), 0);
        for (c, answer) in answers {
            let Ok(answer) = answer else {
                continue; // a browser that does not answer has nothing to list
            };
            let tabs: Vec<Tab> = answer
                .get("tabs")
                .cloned()
                .and_then(|t| serde_json::from_value(t).ok())
                .unwrap_or_default();
            for mut t in tabs {
                if !web_url(&t.url) || rules.private_title(&t.title) {
                    withheld += 1;
                    continue;
                }
                t.browser = c.browser().to_string();
                t.title = cut(&t.title, MAX_TITLE).0;
                out.push(t);
            }
        }
        out.truncate(MAX_TABS);
        Ok((out, withheld))
    }

    /// The page of one allowed tab, read now and checked again here.
    pub fn page(
        &self,
        browser: &str,
        tab: u64,
        rules: &Rules,
        wait: Duration,
    ) -> Result<Page, Miss> {
        let browser = browser.to_lowercase();
        let Some(c) = self.live().into_iter().find(|c| c.browser() == browser) else {
            return Err(Miss::NoBrowser);
        };
        if rules.program_denied(c.browser()) {
            return Err(Miss::Withheld);
        }
        let answer = c
            .ask(json!({"op": "page", "tab": tab}), wait)
            .map_err(Miss::Error)?;
        if answer.get("withheld").and_then(Value::as_bool) == Some(true) {
            return Err(Miss::Withheld);
        }
        if let Some(e) = answer.get("error").and_then(Value::as_str) {
            return Err(Miss::Error(cut(e, MAX_TITLE).0));
        }
        let mut p: Page = answer
            .get("page")
            .cloned()
            .and_then(|p| serde_json::from_value(p).ok())
            .ok_or_else(|| Miss::Error("the browser's answer is not understood".into()))?;
        if p.topcoat || !web_url(&p.url) || rules.private_title(&p.title) || p.tab != tab {
            return Err(Miss::Withheld);
        }
        p.browser = c.browser().to_string();
        p.title = plain(&cut(&p.title, MAX_TITLE).0);
        let (text, cut_text) = cut(&p.text, MAX_TEXT);
        p.text = plain(&text);
        p.links
            .retain(|l| web_url(&l.href) && l.href.len() <= MAX_LINK_URL);
        p.truncated |= cut_text || p.links.len() > MAX_LINKS;
        p.links.truncate(MAX_LINKS);
        for l in p.links.iter_mut() {
            l.text = plain(&cut(&l.text, MAX_LINK_TEXT).0);
        }
        // the bytes count, not the characters: escaped text can take twice its length
        while serde_json::to_vec(&p).map_or(0, |b| b.len()) > MAX_PAGE_BYTES {
            let half = p.text.chars().count() / 2;
            p.text = cut(&p.text, half).0;
            p.truncated = true;
        }
        Ok(p)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{BufReader, Cursor};

    #[test]
    fn frames_go_both_ways_and_a_long_one_is_refused() {
        let mut buf = Vec::new();
        write_frame(&mut buf, br#"{"op":"tabs"}"#).unwrap();
        assert_eq!(&buf[..4], &13u32.to_le_bytes());
        let mut r = Cursor::new(buf);
        assert_eq!(
            read_frame(&mut r, MAX_MESSAGE).unwrap().unwrap(),
            br#"{"op":"tabs"}"#
        );
        assert_eq!(read_frame(&mut r, MAX_MESSAGE).unwrap(), None);
        let mut long = Cursor::new((MAX_MESSAGE as u32 + 1).to_le_bytes().to_vec());
        assert!(read_frame(&mut long, MAX_MESSAGE).is_err());
        assert!(write_frame(&mut Vec::new(), &vec![b' '; MAX_MESSAGE + 1]).is_err());
    }

    #[test]
    fn the_browser_is_named_past_the_shell_that_started_the_host() {
        let chain = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            browser_in_chain(&chain(&[
                r"C:\Windows\System32\cmd.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\MSEDGE.EXE",
            ])),
            Some("msedge.exe".into())
        );
        assert_eq!(
            browser_in_chain(&chain(&[
                r"C:\Program Files\Google\Chrome\Application\chrome.exe"
            ])),
            Some("chrome.exe".into())
        );
        assert_eq!(
            browser_in_chain(&chain(&[r"C:\Windows\System32\cmd.exe"])),
            None
        );
        assert_eq!(browser_in_chain(&[]), None);
    }

    #[test]
    fn only_a_browser_extension_origin_counts() {
        assert!(extension_origin(
            "chrome-extension://abcdefghijklmnopabcdefghijklmnop/"
        ));
        for bad in [
            "",
            "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
            "chrome-extension://abcdefghijklmnopabcdefghijklmnoz/",
            "chrome-extension://abc/",
            "https://example.org/",
            "--parent-window=0",
        ] {
            assert!(!extension_origin(bad), "{bad}");
        }
    }

    /// A fake extension on the far end of a connection: answers each request line with `reply`.
    fn fake_browser(
        name: &str,
        reply: impl Fn(&Value) -> Option<Value> + Send + 'static,
    ) -> Arc<Conn> {
        let (from_helper, to_ext) = io::pipe().unwrap();
        let (from_ext, to_helper) = io::pipe().unwrap();
        std::thread::spawn(move || {
            let mut r = BufReader::new(from_helper);
            let mut w = to_helper;
            while let Ok(Some(line)) = read_line(&mut r) {
                let req: Value = serde_json::from_slice(&line).unwrap();
                if let Some(mut a) = reply(&req) {
                    a["id"] = req["id"].clone();
                    let mut out = serde_json::to_vec(&a).unwrap();
                    out.push(b'\n');
                    if w.write_all(&out).is_err() {
                        return;
                    }
                }
            }
        });
        Conn::start(name, BufReader::new(from_ext), Box::new(to_ext))
    }

    fn page(url: &str, title: &str, text: &str) -> Value {
        json!({"page": {"tab": 7, "url": url, "title": title, "text": text,
            "links": [{"text": "Docs", "href": "https://example.org/docs"},
                      {"text": "Mail", "href": "mailto:someone@example.org"}]}})
    }

    #[test]
    fn the_tabs_of_every_browser_are_listed_and_the_others_withheld() {
        let b = Browsers::default();
        b.add(fake_browser("chrome.exe", |_| {
            Some(json!({"tabs": [
                {"tab": 7, "url": "https://example.org/a", "title": "A page"},
                {"tab": 8, "url": "file:///C:/Users/x/secret.txt", "title": "secret.txt"},
                {"tab": 9, "url": "https://example.org/b", "title": "B - Incognito"},
            ]}))
        }));
        b.add(fake_browser("MSEDGE.EXE", |_| {
            Some(json!({"tabs": [{"tab": 3, "url": "http://wiki.example.lan/", "title": "Wiki"}]}))
        }));
        let (tabs, withheld) = b.tabs(&Rules::new(&[]), WAIT).unwrap();
        let names: Vec<_> = tabs.iter().map(|t| (t.browser.as_str(), t.tab)).collect();
        assert_eq!(names, [("chrome.exe", 7), ("msedge.exe", 3)]);
        assert_eq!(withheld, 2);
        // the person's deny list leaves a browser out without asking it
        let (tabs, _) = b.tabs(&Rules::new(&["chrome.exe".into()]), WAIT).unwrap();
        assert_eq!(tabs.len(), 1);
    }

    #[test]
    fn browsers_that_do_not_answer_hold_the_list_for_one_wait_not_one_each() {
        let b = Browsers::default();
        for name in ["chrome.exe", "msedge.exe", "brave.exe"] {
            b.add(fake_browser(name, |_| None));
        }
        b.add(fake_browser("vivaldi.exe", |_| {
            Some(json!({"tabs": [{"tab": 1, "url": "https://example.org/", "title": "A"}]}))
        }));
        let wait = Duration::from_millis(300);
        let started = std::time::Instant::now();
        let (tabs, _) = b.tabs(&Rules::new(&[]), wait).unwrap();
        assert!(started.elapsed() < wait * 2, "{:?}", started.elapsed());
        assert_eq!(tabs.len(), 1);
        assert_eq!(tabs[0].browser, "vivaldi.exe");
    }

    #[test]
    fn no_browser_is_said_as_such() {
        let b = Browsers::default();
        assert_eq!(b.tabs(&Rules::new(&[]), WAIT), Err(Miss::NoBrowser));
        assert_eq!(
            b.page("chrome.exe", 1, &Rules::new(&[]), WAIT),
            Err(Miss::NoBrowser)
        );
    }

    #[test]
    fn a_page_is_checked_again_and_cut() {
        let long = "x".repeat(MAX_TEXT + 10);
        let b = Browsers::default();
        b.add(fake_browser("chrome.exe", move |req| {
            Some(match req["tab"].as_u64() {
                Some(7) => page("https://example.org/a", "A page", &long),
                Some(8) => json!({"withheld": true}),
                Some(9) => json!({"page": {"tab": 9, "url": "https://hub.example.lan/", "title": "Topcoat", "topcoat": true}}),
                Some(10) => json!({"page": {"tab": 10, "url": "chrome://settings/", "title": "Settings"}}),
                Some(11) => json!({"page": {"tab": 99, "url": "https://example.org/", "title": "another tab"}}),
                _ => json!({"error": "no such tab"}),
            })
        }));
        let rules = Rules::new(&[]);
        let p = b.page("Chrome.exe", 7, &rules, WAIT).unwrap();
        assert_eq!(p.browser, "chrome.exe");
        assert_eq!(p.text.chars().count(), MAX_TEXT);
        assert!(p.truncated);
        assert_eq!(p.links.len(), 1, "mailto is no web link");
        for tab in [8, 9, 10, 11] {
            assert_eq!(
                b.page("chrome.exe", tab, &rules, WAIT),
                Err(Miss::Withheld),
                "{tab}"
            );
        }
        assert_eq!(
            b.page("chrome.exe", 12, &rules, WAIT),
            Err(Miss::Error("no such tab".into()))
        );
        // Topcoat's own marker is never sent on
        assert!(!serde_json::to_string(&p).unwrap().contains("topcoat"));
    }

    #[test]
    fn a_page_of_quotes_and_control_characters_stays_below_the_byte_cap() {
        let text = "\"\u{1}".repeat(MAX_TEXT);
        let b = Browsers::default();
        b.add(fake_browser("chrome.exe", move |_| {
            Some(page("https://example.org/a", "A\u{7}page", &text))
        }));
        let p = b.page("chrome.exe", 7, &Rules::new(&[]), WAIT).unwrap();
        assert!(serde_json::to_vec(&p).unwrap().len() <= MAX_PAGE_BYTES);
        assert!(p.truncated);
        assert!(!p.text.contains('\u{1}'));
        assert_eq!(p.title, "Apage");
    }

    #[test]
    fn a_browser_that_does_not_answer_times_out_and_a_closed_one_is_gone() {
        let b = Browsers::default();
        b.add(fake_browser("chrome.exe", |_| None));
        let short = Duration::from_millis(50);
        assert_eq!(
            b.page("chrome.exe", 1, &Rules::new(&[]), short),
            Err(Miss::Error("the browser did not answer in time".into()))
        );
        // a connection whose far end closed is dead and no longer listed
        let (r, w) = io::pipe().unwrap();
        let conn = Conn::start("msedge.exe", BufReader::new(r), Box::new(io::sink()));
        drop(w);
        for _ in 0..100 {
            if !conn.alive() {
                break;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        assert!(!conn.alive());
        b.add(conn);
        assert_eq!(
            b.page("msedge.exe", 1, &Rules::new(&[]), short),
            Err(Miss::NoBrowser)
        );
    }

    #[test]
    fn the_relay_passes_messages_both_ways() {
        // browser -> host: two framed messages; helper -> host: one line
        let mut from_browser = Vec::new();
        write_frame(&mut from_browser, br#"{"id": 1, "tabs": []}"#).unwrap();
        write_frame(&mut from_browser, b"{\"id\":2,\n\"x\":1}").unwrap();
        let (to_browser_r, to_browser_w) = io::pipe().unwrap();
        let (helper_in_r, mut helper_in_w) = io::pipe().unwrap();
        let (to_helper_r, to_helper_w) = io::pipe().unwrap();
        helper_in_w
            .write_all(b"{\"op\":\"tabs\",\"id\":5}\n")
            .unwrap();
        drop(helper_in_w);
        relay(
            "chrome.exe",
            Cursor::new(from_browser),
            to_browser_w,
            BufReader::new(helper_in_r),
            to_helper_w,
        )
        .unwrap();
        let mut sent = String::new();
        BufReader::new(to_helper_r)
            .read_to_string(&mut sent)
            .unwrap();
        let lines: Vec<&str> = sent.lines().collect();
        assert_eq!(lines[0], r#"{"browser":"chrome.exe"}"#);
        assert_eq!(lines[1], r#"{"id":1,"tabs":[]}"#);
        assert_eq!(
            lines[2], r#"{"id":2,"x":1}"#,
            "one line, whatever the browser's spacing"
        );
        let mut back = BufReader::new(to_browser_r);
        assert_eq!(
            read_frame(&mut back, MAX_MESSAGE).unwrap().unwrap(),
            br#"{"op":"tabs","id":5}"#
        );
    }

    #[test]
    fn a_message_that_is_not_json_ends_the_relay() {
        let mut from_browser = Vec::new();
        write_frame(&mut from_browser, b"not json").unwrap();
        let (helper_in_r, helper_in_w) = io::pipe().unwrap();
        drop(helper_in_w);
        let err = relay(
            "chrome.exe",
            Cursor::new(from_browser),
            io::sink(),
            BufReader::new(helper_in_r),
            io::sink(),
        );
        assert!(err.is_err());
    }
}
