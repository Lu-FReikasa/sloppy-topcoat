//! Reading the focus chain whole: the focused element and everything above it up to the desktop,
//! or an error. The rules look at each element's program, class, kind and name, and at the
//! top-level window (a private browser window is known by its title) also when the focus sits deep
//! inside a web page, so all of them are read before the chain is cut. Plain code over
//! [`Focused`], tested without Windows; `win.rs` gives it UI Automation's elements.

use crate::protocol::Element;

/// One element on the way up. An error is a read that failed.
pub trait Focused: Sized {
    /// Is it the desktop, which ends the chain and is not part of it?
    fn is_desktop(&self) -> bool;
    fn element(&self) -> Result<Element, String>;
    fn parent(&self) -> Result<Self, String>;
}

/// The chain from what `focused` finds up to its top-level window. An element can go away while it
/// is read, so a chain that fails is read once more, from what has the focus then. More than `max`
/// elements are an error.
pub fn focus_chain<F: Focused>(
    focused: impl Fn() -> Result<F, String>,
    max: usize,
) -> Result<Vec<Element>, String> {
    let read = || climb(focused()?, max);
    read().or_else(|_| read())
}

fn climb<F: Focused>(mut current: F, max: usize) -> Result<Vec<Element>, String> {
    let mut chain = Vec::new();
    while !current.is_desktop() {
        if chain.len() >= max {
            return Err("the focus chain is too deep to be checked".into());
        }
        chain.push(current.element()?);
        current = current.parent()?;
    }
    Ok(chain)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;

    /// The way up from "Search" as names; the one at `fails` cannot be read, the one below
    /// `breaks` has no parent that can be read.
    #[derive(Clone, Copy)]
    struct At {
        i: usize,
        fails: Option<usize>,
        breaks: Option<usize>,
    }
    const NAMES: [&str; 4] = ["Search", "Page", "Window", "Desktop"];

    impl Focused for At {
        fn is_desktop(&self) -> bool {
            self.i == 3
        }
        fn element(&self) -> Result<Element, String> {
            if self.fails == Some(self.i) {
                return Err("element".into());
            }
            Ok(Element {
                name: NAMES[self.i].into(),
                ..Element::default()
            })
        }
        fn parent(&self) -> Result<At, String> {
            if self.breaks == Some(self.i) {
                return Err("parent".into());
            }
            Ok(At {
                i: self.i + 1,
                ..*self
            })
        }
    }

    fn at(fails: Option<usize>, breaks: Option<usize>) -> At {
        At {
            i: 0,
            fails,
            breaks,
        }
    }

    #[test]
    fn a_chain_goes_up_to_the_top_level_window() {
        let got = focus_chain(|| Ok(at(None, None)), 3).unwrap();
        let names: Vec<&str> = got.iter().map(|e| e.name.as_str()).collect();
        assert_eq!(names, NAMES[..3]);
        assert!(focus_chain(|| Ok(at(None, None)), 2).is_err());
    }

    #[test]
    fn a_chain_with_an_unread_part_is_an_error() {
        for i in 0..3 {
            let got = focus_chain(|| Ok(at(Some(i), None)), 9);
            assert_eq!(got.unwrap_err(), "element");
            let got = focus_chain(|| Ok(at(None, Some(i))), 9);
            assert_eq!(got.unwrap_err(), "parent");
        }
    }

    #[test]
    fn a_failed_chain_is_read_once_more_from_the_focus_of_that_moment() {
        let asked = Cell::new(0);
        let focused = |good_from: usize| {
            asked.set(asked.get() + 1);
            Ok(at((asked.get() < good_from).then_some(1), None))
        };
        assert_eq!(focus_chain(|| focused(2), 9).unwrap().len(), 3);
        assert_eq!(asked.get(), 2);
        asked.set(0);
        assert!(focus_chain(|| focused(3), 9).is_err());
        assert_eq!(asked.get(), 2, "not a third time");
        asked.set(0);
        focus_chain(|| focused(0), 9).unwrap();
        assert_eq!(asked.get(), 1, "a whole chain is read once");
    }
}
