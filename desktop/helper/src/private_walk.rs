//! The second check for private windows (D131): a walk over a window's own controls for one named
//! with a private-window marker. The walk itself is plain code over [`Control`], so it is tested
//! without Windows; `win.rs` gives it UI Automation's elements.

use std::collections::HashMap;
use std::time::{Duration, Instant};

/// Something of the window could not be read.
#[derive(Debug, PartialEq, Eq)]
pub struct Unread;

/// One control of a window. "There is none" is `Ok(None)`; a read that failed is [`Unread`].
pub trait Control: Sized {
    /// A web page or a tab: neither it nor what is below it is looked at.
    fn skipped(&self) -> Result<bool, Unread>;
    fn name(&self) -> Result<String, Unread>;
    fn first_child(&self) -> Result<Option<Self>, Unread>;
    fn next_sibling(&self) -> Result<Option<Self>, Unread>;
}

/// `Ok(true)` found a control whose name `marked` accepts, `Ok(false)` read the whole window and
/// found none, [`Unread`] could not read all of it: an error, more than `max_controls` controls or
/// more than `max_depth` levels.
pub fn has_marker<C: Control>(
    top: &C,
    marked: &dyn Fn(&str) -> bool,
    max_controls: usize,
    max_depth: usize,
) -> Result<bool, Unread> {
    let mut left = max_controls;
    walk(top, marked, &mut left, max_depth)
}

fn walk<C: Control>(
    e: &C,
    marked: &dyn Fn(&str) -> bool,
    left: &mut usize,
    depth_left: usize,
) -> Result<bool, Unread> {
    if *left == 0 {
        return Err(Unread);
    }
    *left -= 1;
    if e.skipped()? {
        return Ok(false);
    }
    if marked(&e.name()?) {
        return Ok(true);
    }
    let mut child = e.first_child()?;
    while let Some(c) = child {
        if depth_left == 0 {
            return Err(Unread);
        }
        if walk(&c, marked, left, depth_left - 1)? {
            return Ok(true);
        }
        child = c.next_sibling()?;
    }
    Ok(false)
}

/// When each Chromium-based window was first looked through. Such a program builds its tree only
/// after the first request, so "no marker" counts once the window had `settle` to build it.
pub struct FirstLooks {
    settle: Duration,
    /// by window handle and process id: Windows gives a closed window's handle to another one
    at: HashMap<(usize, u32), Instant>,
}

impl FirstLooks {
    pub fn new(settle: Duration) -> FirstLooks {
        FirstLooks {
            settle,
            at: HashMap::new(),
        }
    }

    /// Was the window looked at, and is its time to build the tree not over?
    pub fn waiting(&self, window: (usize, u32), now: Instant) -> bool {
        self.at
            .get(&window)
            .is_some_and(|at| now.duration_since(*at) < self.settle)
    }

    /// A look that ended at `now` found no marker: does that count? Never on the first look.
    pub fn counts(&mut self, window: (usize, u32), now: Instant) -> bool {
        if !self.at.contains_key(&window) {
            if self.at.len() >= 1000 {
                self.at.clear(); // windows come and go; a forgotten one only waits once more
            }
            self.at.insert(window, now);
            return false;
        }
        !self.waiting(window, now)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_marker_counts_after_the_time_to_build_the_tree() {
        let s = Duration::from_secs;
        let (mut looks, start) = (FirstLooks::new(s(3)), Instant::now());
        assert!(!looks.waiting((1, 7), start), "never looked at");
        assert!(!looks.counts((1, 7), start));
        assert!(looks.waiting((1, 7), start + s(2)));
        assert!(!looks.counts((1, 7), start + s(2)));
        assert!(!looks.waiting((1, 7), start + s(3)));
        assert!(looks.counts((1, 7), start + s(3)));
        // the same handle of another program is another window
        assert!(!looks.counts((1, 8), start + s(9)));
    }

    /// A window as a list of controls; `Fail` names the read of a control that fails.
    #[derive(Clone, Copy, PartialEq)]
    enum Fail {
        Nothing,
        Kind,
        Name,
        Child,
        Sibling,
    }
    struct Node {
        name: &'static str,
        skipped: bool,
        child: Option<usize>,
        sibling: Option<usize>,
        fail: Fail,
    }
    struct At<'a>(&'a [Node], usize);

    impl<'a> At<'a> {
        fn read<T>(&self, fails: Fail, v: T) -> Result<T, Unread> {
            if self.0[self.1].fail == fails {
                Err(Unread)
            } else {
                Ok(v)
            }
        }
        fn at(&self, i: Option<usize>) -> Option<At<'a>> {
            i.map(|i| At(self.0, i))
        }
    }
    impl Control for At<'_> {
        fn skipped(&self) -> Result<bool, Unread> {
            self.read(Fail::Kind, self.0[self.1].skipped)
        }
        fn name(&self) -> Result<String, Unread> {
            self.read(Fail::Name, self.0[self.1].name.to_string())
        }
        fn first_child(&self) -> Result<Option<Self>, Unread> {
            self.read(Fail::Child, self.at(self.0[self.1].child))
        }
        fn next_sibling(&self) -> Result<Option<Self>, Unread> {
            self.read(Fail::Sibling, self.at(self.0[self.1].sibling))
        }
    }

    fn node(name: &'static str, child: Option<usize>, sibling: Option<usize>) -> Node {
        Node {
            name,
            skipped: false,
            child,
            sibling,
            fail: Fail::Nothing,
        }
    }

    /// Frame > (Toolbar > (Back, `button`), Page).
    fn window(button: &'static str) -> Vec<Node> {
        let mut w = vec![
            node("Frame", Some(1), None),
            node("Toolbar", Some(2), Some(4)),
            node("Back", None, Some(3)),
            node(button, None, None),
            node("Incognito, the page", None, None),
        ];
        w[4].skipped = true;
        w
    }

    fn look(w: &[Node]) -> Result<bool, Unread> {
        has_marker(&At(w, 0), &|n| n.contains("Incognito"), 100, 10)
    }

    #[test]
    fn a_whole_window_is_answered() {
        assert_eq!(look(&window("Profile")), Ok(false)); // the page's own name does not count
        assert_eq!(look(&window("Incognito")), Ok(true));
    }

    #[test]
    fn a_window_with_an_unread_part_is_not_answered() {
        for i in 0..4 {
            for fail in [Fail::Kind, Fail::Name, Fail::Child, Fail::Sibling] {
                if i == 0 && fail == Fail::Sibling {
                    continue; // the window itself has no sibling that is asked for
                }
                let mut w = window("Profile");
                w[i].fail = fail;
                assert_eq!(look(&w), Err(Unread), "control {i}");
            }
        }
    }

    #[test]
    fn the_limits_leave_a_window_unanswered() {
        let w = window("Profile");
        let none = |_: &str| false;
        assert_eq!(has_marker(&At(&w, 0), &none, 5, 2), Ok(false));
        assert_eq!(has_marker(&At(&w, 0), &none, 4, 2), Err(Unread));
        assert_eq!(has_marker(&At(&w, 0), &none, 5, 1), Err(Unread));
    }
}
