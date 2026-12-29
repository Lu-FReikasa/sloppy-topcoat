//! The client's window manager, part 1 (D131, #320): it keeps track of the person's top-level
//! windows (Topcoat's own and every other program's) and moves the focus between them with
//! Alt+Shift+arrow keys, by the same geometry rule as the web desktop's Ctrl+arrow keys
//! (`web/src/desktop/spatial.ts`; both run `proto/ui/spatial-cases.json`).
//!
//! This file is the part without Windows: the geometry, which windows are candidates, and the
//! bookkeeping of the window events. `wm_win.rs` feeds it from `SetWinEventHook` and moves the
//! focus. Windows that are left alone, and said so: elevated ones (the client runs unelevated and
//! may not bring them forward), windows on another virtual desktop (cloaked), and a program in
//! exclusive full screen (a game).
//!
//! The keys are Alt+Shift+arrow (the maintainer's choice, 2026-12-05; Ctrl+Alt+arrow did not move
//! the focus on his PC and AltGr is awkward), not the web desktop's Ctrl+arrow: a global Ctrl+arrow
//! would take the word jump from every text field of every program. Alt+Shift+arrow is taken from
//! other programs too (an editor's "copy line up/down"); `"focus_keys": false` gives it back.

use std::collections::HashMap;

/// A direction of an arrow key.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Dir {
    Left,
    Right,
    Up,
    Down,
}

impl Dir {
    #[cfg(test)]
    pub fn parse(s: &str) -> Option<Dir> {
        match s {
            "left" => Some(Dir::Left),
            "right" => Some(Dir::Right),
            "up" => Some(Dir::Up),
            "down" => Some(Dir::Down),
            _ => None,
        }
    }

    pub const ALL: [Dir; 4] = [Dir::Left, Dir::Right, Dir::Up, Dir::Down];

    /// The global key that moves the focus this way.
    pub fn key(self) -> &'static str {
        match self {
            Dir::Left => "alt+shift+ArrowLeft",
            Dir::Right => "alt+shift+ArrowRight",
            Dir::Up => "alt+shift+ArrowUp",
            Dir::Down => "alt+shift+ArrowDown",
        }
    }
}

/// A rectangle in physical pixels of the virtual screen (all monitors).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

/// One top-level window as the hook and the enumeration see it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Win {
    pub hwnd: isize,
    /// Its real bounds (`DWMWA_EXTENDED_FRAME_BOUNDS`, without the invisible resize border).
    pub rect: Rect,
    pub visible: bool,
    pub minimized: bool,
    /// A tool window, an owned window (a dialog), one without a title or the desktop itself
    /// (the shell window): not an Alt+Tab window. The title itself is never read or kept: only
    /// whether there is one, so no private window's title sits in the client's memory.
    pub not_app: bool,
    /// DWM cloaks windows of another virtual desktop (and suspended store apps).
    pub cloaked: bool,
    /// Its process runs elevated, or could not be asked.
    pub elevated: bool,
    /// It covers its whole monitor without a frame, in front: a game in exclusive full screen.
    pub fullscreen: bool,
}

/// Why a window is left alone.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Skip {
    Elevated,
    OtherDesktop,
    FullScreen,
}

impl Skip {
    /// What the client says when the focus would have gone there.
    pub fn say(self) -> &'static str {
        match self {
            Skip::Elevated => {
                "The next window runs as administrator: Topcoat leaves it alone (it cannot bring it forward)."
            }
            Skip::OtherDesktop => "The next window is on another virtual desktop: Topcoat leaves it alone.",
            Skip::FullScreen => {
                "A program is in full screen (a game?): Topcoat leaves it alone and moves no focus."
            }
        }
    }
}

/// What a window is to the focus walk: a candidate, left alone (and why), or nothing (hidden,
/// minimised, a dialog or tool window). A cloaked window (another virtual desktop, a suspended
/// store app) is not on this screen, so it never stops the walk: `Tracker::step` names it only
/// at the edge.
pub fn classify(w: &Win) -> Option<Result<(), Skip>> {
    if !w.visible || w.minimized || w.not_app || w.rect.w <= 0 || w.rect.h <= 0 {
        return None;
    }
    Some(if w.cloaked {
        Err(Skip::OtherDesktop)
    } else if w.elevated {
        Err(Skip::Elevated)
    } else if w.fullscreen {
        Err(Skip::FullScreen)
    } else {
        Ok(())
    })
}

fn apart(a0: i64, a1: i64, b0: i64, b1: i64) -> i64 {
    0.max(a0.max(b0) - a1.min(b1))
}

/// (start, size) along an axis.
fn axis(r: &Rect, horizontal: bool) -> (i64, i64) {
    if horizontal {
        (r.x as i64, r.w as i64)
    } else {
        (r.y as i64, r.h as i64)
    }
}

/// Twice the centre, so it stays an integer.
fn centre2(r: &Rect, horizontal: bool) -> i64 {
    let (s, n) = axis(r, horizontal);
    2 * s + n
}

fn gap(a: &Rect, b: &Rect, horizontal: bool) -> i64 {
    let (a0, an) = axis(a, horizontal);
    let (b0, bn) = axis(b, horizontal);
    apart(a0, a0 + an, b0, b0 + bn)
}

/// The window that lies nearest to `from` in direction `dir`, or None at the edge: the rule of
/// `spatial.ts`. A window counts as lying in that direction when its centre is beyond `from`'s
/// centre on that axis; one that overlaps `from` across the axis (same row or column) comes
/// first, then the smaller gap across, the smaller gap along, the nearer centre across. Without
/// `from` among them, the first window.
pub fn neighbour<K: Clone + PartialEq>(boxes: &[(K, Rect)], from: &K, dir: Dir) -> Option<K> {
    let Some((_, f)) = boxes.iter().find(|(k, _)| k == from) else {
        return boxes.first().map(|(k, _)| k.clone());
    };
    let horizontal = matches!(dir, Dir::Left | Dir::Right);
    let sign = if matches!(dir, Dir::Right | Dir::Down) {
        1
    } else {
        -1
    };
    boxes
        .iter()
        .filter(|(k, b)| k != from && (centre2(b, horizontal) - centre2(f, horizontal)) * sign > 0)
        .min_by_key(|(_, b)| {
            (
                gap(f, b, !horizontal),
                gap(f, b, horizontal),
                (centre2(b, !horizontal) - centre2(f, !horizontal)).abs(),
            )
        })
        .map(|(k, _)| k.clone())
}

/// One event of `SetWinEventHook`, already read out.
#[derive(Clone, Debug, PartialEq)]
pub enum Event {
    /// A window came to the front (EVENT_SYSTEM_FOREGROUND).
    Foreground(Win),
    /// Shown, moved, resized, minimised or restored: its state as it is now.
    Changed(Win),
    /// Hidden (EVENT_OBJECT_HIDE) or destroyed (EVENT_OBJECT_DESTROY).
    Gone(isize),
}

/// The windows as the client knows them, kept up to date by the events.
#[derive(Default)]
pub struct Tracker {
    wins: HashMap<isize, Win>,
    /// Window handles in the order they were last in front (newest last), for the start of a walk.
    order: Vec<isize>,
    pub foreground: Option<isize>,
}

/// What an Alt+Shift+arrow key does.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Step {
    /// Bring this window to the front.
    Focus(isize),
    /// Nothing that way.
    Edge,
    /// The window in front, or the nearest one that way, is left alone; the client says why.
    Skipped(Skip),
}

impl Tracker {
    /// Starts from a list (the first enumeration), the window in front last.
    pub fn reset(&mut self, all: Vec<Win>, foreground: Option<isize>) {
        self.wins.clear();
        self.order.clear();
        for w in all {
            self.order.push(w.hwnd);
            self.wins.insert(w.hwnd, w);
        }
        self.foreground = foreground;
    }

    pub fn apply(&mut self, ev: Event) {
        match ev {
            Event::Foreground(w) => {
                let h = w.hwnd;
                self.wins.insert(h, w);
                self.order.retain(|x| *x != h);
                self.order.push(h);
                self.foreground = Some(h);
            }
            Event::Changed(w) => {
                if !self.order.contains(&w.hwnd) {
                    self.order.insert(0, w.hwnd);
                }
                self.wins.insert(w.hwnd, w);
            }
            Event::Gone(h) => {
                self.wins.remove(&h);
                self.order.retain(|x| *x != h);
                if self.foreground == Some(h) {
                    self.foreground = None;
                }
            }
        }
    }

    /// Where Alt+Shift+`dir` goes from the window in front. The candidates are the windows the
    /// walk may focus; a skipped window that lies nearer that way than every candidate stops the
    /// walk and is said, so the person is not taken past it unknowingly.
    pub fn step(&self, dir: Dir) -> Step {
        let front = self.foreground.and_then(|h| self.wins.get(&h));
        if let Some(Some(Err(Skip::FullScreen))) = front.map(classify) {
            return Step::Skipped(Skip::FullScreen);
        }
        // the windows on this screen, and the cloaked ones apart (they never stop the walk)
        let mut all: Vec<(isize, Rect)> = Vec::new();
        let mut cloaked: Vec<(isize, Rect)> = Vec::new();
        let mut kind: HashMap<isize, Result<(), Skip>> = HashMap::new();
        // newest in front first: the start of a walk without a window in front
        for h in self.order.iter().rev() {
            let Some(w) = self.wins.get(h) else { continue };
            match classify(w) {
                None => {}
                Some(Err(Skip::OtherDesktop)) => cloaked.push((w.hwnd, w.rect)),
                Some(c) => {
                    all.push((w.hwnd, w.rect));
                    kind.insert(w.hwnd, c);
                }
            }
        }
        let Some(from) = self.foreground.filter(|h| kind.contains_key(h)) else {
            // nothing usable in front: the newest candidate
            return all
                .iter()
                .find(|(h, _)| kind.get(h) == Some(&Ok(())))
                .map(|(h, _)| Step::Focus(*h))
                .unwrap_or(Step::Edge);
        };
        match neighbour(&all, &from, dir) {
            Some(h) => match kind.get(&h) {
                Some(Err(s)) => Step::Skipped(*s),
                _ => Step::Focus(h),
            },
            None => {
                // at the edge: say so if a window of another desktop lies that way
                let f = all.iter().find(|(h, _)| *h == from).copied();
                let beyond = f.and_then(|f| {
                    let mut with = cloaked.clone();
                    with.push(f);
                    neighbour(&with, &from, dir)
                });
                if beyond.is_some() {
                    Step::Skipped(Skip::OtherDesktop)
                } else {
                    Step::Edge
                }
            }
        }
    }
}

/// Programs that take the focus to capture the screen (#843): while one of them is in front, the
/// overlay stays up instead of going away as for Alt+Tab, so it can be captured. Lower case,
/// file name only.
const SCREENSHOT_TOOLS: [&str; 7] = [
    "snippingtool.exe", // Snipping Tool (Print key, Win+Shift+S opens it on Windows 11)
    "screenclippinghost.exe", // the clipping overlay of Win+Shift+S
    "screensketch.exe", // Snip & Sketch (Windows 10)
    "sharex.exe",
    "greenshot.exe",
    "lightshot.exe",
    "flameshot.exe",
];

/// Whether the process with this executable (a full path or a bare file name, any case) is a
/// screenshot tool.
pub fn is_screenshot_tool(exe: &str) -> bool {
    let name = exe.rsplit(['\\', '/']).next().unwrap_or("").trim();
    !name.is_empty()
        && SCREENSHOT_TOOLS
            .iter()
            .any(|t| name.eq_ignore_ascii_case(t))
}

/// What the window in front is to the overlay.
#[derive(Debug, PartialEq, Eq)]
pub enum InFront {
    /// An overlay window itself.
    Overlay,
    /// A window one of them owns: the file dialog of its page.
    Dialog,
    /// Another program's window.
    Other,
}

/// `front` is the window in front, `root` the end of its parent and owner chain, `overlay` the
/// overlay's windows.
pub fn in_front(front: isize, root: isize, overlay: &[isize]) -> InFront {
    if overlay.contains(&front) {
        InFront::Overlay
    } else if overlay.contains(&root) {
        InFront::Dialog
    } else {
        InFront::Other
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde::Deserialize;

    #[derive(Deserialize)]
    struct BoxCase {
        key: String,
        x: i32,
        y: i32,
        w: i32,
        h: i32,
    }
    #[derive(Deserialize)]
    struct Case {
        from: String,
        dir: String,
        to: Option<String>,
    }
    #[derive(Deserialize)]
    struct Set {
        boxes: Vec<BoxCase>,
        cases: Vec<Case>,
    }
    #[derive(Deserialize)]
    struct File {
        boxes: Vec<BoxCase>,
        cases: Vec<Case>,
        rows: Set,
    }

    fn run(boxes: &[BoxCase], cases: &[Case]) {
        let list: Vec<(String, Rect)> = boxes
            .iter()
            .map(|b| {
                (
                    b.key.clone(),
                    Rect {
                        x: b.x,
                        y: b.y,
                        w: b.w,
                        h: b.h,
                    },
                )
            })
            .collect();
        for c in cases {
            let dir = Dir::parse(&c.dir).unwrap();
            assert_eq!(neighbour(&list, &c.from, dir), c.to, "{} {}", c.from, c.dir);
        }
    }

    /// The cases the web desktop's tests run too (web/src/desktop/spatial.test.ts).
    #[test]
    fn the_shared_spatial_cases() {
        let f: File =
            serde_json::from_str(include_str!("../../../proto/ui/spatial-cases.json")).unwrap();
        run(&f.boxes, &f.cases);
        run(&f.rows.boxes, &f.rows.cases);
    }

    fn win(hwnd: isize, x: i32, y: i32) -> Win {
        Win {
            hwnd,
            rect: Rect {
                x,
                y,
                w: 100,
                h: 100,
            },
            visible: true,
            ..Win::default()
        }
    }

    fn tracker(wins: Vec<Win>, front: isize) -> Tracker {
        let mut t = Tracker::default();
        t.reset(wins, Some(front));
        t
    }

    #[test]
    fn the_focus_moves_over_topcoats_and_other_windows_alike() {
        // [1 Topcoat][2 editor][3 browser]
        let t = tracker(vec![win(1, 0, 0), win(2, 110, 0), win(3, 220, 0)], 1);
        assert_eq!(t.step(Dir::Right), Step::Focus(2));
        assert_eq!(t.step(Dir::Left), Step::Edge);
    }

    #[test]
    fn hidden_minimised_and_dialog_windows_are_not_candidates() {
        let mut hidden = win(2, 110, 0);
        hidden.visible = false;
        let mut min = win(3, 220, 0);
        min.minimized = true;
        let mut dialog = win(4, 330, 0);
        dialog.not_app = true;
        let t = tracker(vec![win(1, 0, 0), hidden, min, dialog, win(5, 440, 0)], 1);
        assert_eq!(t.step(Dir::Right), Step::Focus(5));
    }

    #[test]
    fn an_elevated_window_that_way_is_left_alone_and_said() {
        let mut admin = win(2, 110, 0);
        admin.elevated = true;
        let t = tracker(vec![win(1, 0, 0), admin, win(3, 220, 0)], 1);
        assert_eq!(t.step(Dir::Right), Step::Skipped(Skip::Elevated));
        assert!(Skip::Elevated.say().contains("administrator"));
    }

    #[test]
    fn a_cloaked_window_never_stops_the_walk_and_is_said_only_at_the_edge() {
        // a window of another desktop (or a suspended store app, which can cover the whole
        // screen) between 1 and 3 is not on this screen: the walk goes on to 3
        let mut other = win(2, 110, 0);
        other.cloaked = true;
        let t = tracker(vec![win(1, 0, 0), other.clone(), win(3, 220, 0)], 1);
        assert_eq!(t.step(Dir::Right), Step::Focus(3));
        let mut screen = win(4, 0, 0);
        screen.rect = Rect {
            x: 0,
            y: 0,
            w: 1920,
            h: 1080,
        };
        screen.cloaked = true;
        let t = tracker(vec![win(1, 0, 0), screen, win(3, 220, 0)], 1);
        assert_eq!(t.step(Dir::Right), Step::Focus(3));
        // nothing on this screen that way, but a window of another desktop: said
        let t = tracker(vec![win(1, 0, 0), other], 1);
        assert_eq!(t.step(Dir::Right), Step::Skipped(Skip::OtherDesktop));
        assert_eq!(t.step(Dir::Left), Step::Edge);
    }

    #[test]
    fn a_full_screen_game_in_front_moves_nothing() {
        let mut game = win(1, 0, 0);
        game.fullscreen = true;
        let t = tracker(vec![game, win(2, 110, 0)], 1);
        assert_eq!(t.step(Dir::Right), Step::Skipped(Skip::FullScreen));
    }

    #[test]
    fn the_events_keep_the_windows_up_to_date() {
        let mut t = tracker(vec![win(1, 0, 0), win(2, 110, 0)], 1);
        // a new window right of 1, nearer than 2, then 2 is closed
        t.apply(Event::Changed(win(3, 105, 0)));
        assert_eq!(t.step(Dir::Right), Step::Focus(3));
        t.apply(Event::Gone(3));
        assert_eq!(t.step(Dir::Right), Step::Focus(2));
        // a window moves to the left of 1
        t.apply(Event::Changed(win(2, -200, 0)));
        assert_eq!(t.step(Dir::Right), Step::Edge);
        assert_eq!(t.step(Dir::Left), Step::Focus(2));
        // the foreground follows the events
        t.apply(Event::Foreground(win(2, -200, 0)));
        assert_eq!(t.step(Dir::Right), Step::Focus(1));
    }

    #[test]
    fn without_a_window_in_front_the_newest_candidate_gets_the_focus() {
        let mut t = tracker(vec![win(1, 0, 0), win(2, 110, 0)], 2);
        t.apply(Event::Foreground(win(1, 0, 0)));
        t.apply(Event::Gone(1));
        assert_eq!(t.foreground, None);
        assert_eq!(t.step(Dir::Up), Step::Focus(2));
        assert_eq!(Tracker::default().step(Dir::Up), Step::Edge);
    }

    #[test]
    fn screenshot_tools_by_name() {
        for exe in [
            r"C:\Windows\System32\SnippingTool.exe",
            r"C:\Program Files\WindowsApps\Microsoft.ScreenSketch_11.2409.25.0_x64__8wekyb3d8bbwe\SnippingTool\SnippingTool.exe",
            r"C:\Windows\SystemApps\MicrosoftWindows.Client.CBS_cw5n1h2txyewy\ScreenClippingHost.exe",
            "ScreenSketch.exe",
            r"C:\Program Files\ShareX\ShareX.exe",
            r"C:\Program Files\Greenshot\GREENSHOT.EXE",
            "lightshot.exe",
            "C:/Tools/flameshot/bin/flameshot.exe",
        ] {
            assert!(is_screenshot_tool(exe), "{exe}");
        }
        for exe in [
            "",
            r"C:\Windows\explorer.exe",
            r"C:\Games\game.exe",
            "SnippingTool.exe.bak",
            "notSnippingTool.exe",
            r"C:\SnippingTool.exe\other.exe",
            r"C:\Tools\",
        ] {
            assert!(!is_screenshot_tool(exe), "{exe}");
        }
    }

    #[test]
    fn a_dialog_of_an_overlay_window_is_not_another_program() {
        let overlay = [10, 20];
        assert_eq!(in_front(10, 10, &overlay), InFront::Overlay);
        assert_eq!(in_front(31, 20, &overlay), InFront::Dialog);
        assert_eq!(in_front(31, 31, &overlay), InFront::Other);
        assert_eq!(in_front(31, 40, &[]), InFront::Other);
    }
}
