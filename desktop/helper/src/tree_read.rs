//! Reading a window's tree whole (#316): every element of it, or an error. The rules check all of
//! them before a tree or a picture of the window (#323) goes out, so a part that could not be read
//! must not look like a part that is not there. Plain code over [`Cached`], tested without
//! Windows; `win.rs` gives it UI Automation's cached elements.

use crate::protocol::TreeNode;

/// One element of a tree that was read ahead. "There is none" is an empty list; an error is a read
/// that failed.
pub trait Cached: Sized {
    fn node(&self, depth: u32) -> Result<TreeNode, String>;
    fn children(&self) -> Result<Vec<Self>, String>;
}

/// The window's elements in document order. A frame that shows no document is asked for its `page`
/// (a Chromium window's render widget; `None` when it has none), which follows one level down.
/// More than `max` elements are an error, like every failed read.
pub fn window_tree<C: Cached>(
    frame: C,
    page: impl FnOnce() -> Result<Option<C>, String>,
    max: usize,
) -> Result<Vec<TreeNode>, String> {
    let mut out = Vec::new();
    flatten(frame, 0, max, &mut out)?;
    if !out.iter().any(|n| n.control_type == "Document") {
        if let Some(page) = page()? {
            flatten(page, 1, max, &mut out)?;
        }
    }
    Ok(out)
}

/// Appends the subtree of `top` in document order, `depth` being top's level.
fn flatten<C: Cached>(
    top: C,
    depth: u32,
    max: usize,
    out: &mut Vec<TreeNode>,
) -> Result<(), String> {
    let mut stack = vec![(top, depth)];
    while let Some((e, d)) = stack.pop() {
        if out.len() >= max {
            return Err("the window has too many elements to be checked".into());
        }
        out.push(e.node(d)?);
        stack.extend(e.children()?.into_iter().rev().map(|c| (c, d + 1)));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Clone, Default)]
    struct El {
        name: &'static str,
        kind: &'static str,
        children: Vec<El>,
        node_fails: bool,
        children_fail: bool,
    }

    impl Cached for El {
        fn node(&self, depth: u32) -> Result<TreeNode, String> {
            if self.node_fails {
                return Err("node".into());
            }
            Ok(TreeNode {
                depth,
                name: self.name.into(),
                control_type: self.kind.into(),
                ..TreeNode::default()
            })
        }
        fn children(&self) -> Result<Vec<El>, String> {
            if self.children_fail {
                return Err("children".into());
            }
            Ok(self.children.clone())
        }
    }

    fn el(name: &'static str, children: Vec<El>) -> El {
        El {
            name,
            kind: "Pane",
            children,
            ..El::default()
        }
    }

    /// Frame > (Bar > (Back, Menu), Status).
    fn frame() -> El {
        let bar = el("Bar", vec![el("Back", vec![]), el("Menu", vec![])]);
        el("Frame", vec![bar, el("Status", vec![])])
    }

    fn names(nodes: &[TreeNode]) -> Vec<(u32, &str)> {
        nodes.iter().map(|n| (n.depth, n.name.as_str())).collect()
    }

    #[test]
    fn a_tree_comes_in_document_order_with_its_page_below_the_frame() {
        let page = || Ok(Some(el("Page", vec![el("Text", vec![])])));
        let got = window_tree(frame(), page, 7).unwrap();
        let mut want = vec![
            (0, "Frame"),
            (1, "Bar"),
            (2, "Back"),
            (2, "Menu"),
            (1, "Status"),
        ];
        assert_eq!(
            names(&window_tree(frame(), || Ok(None), 5).unwrap()),
            want,
            "a window without a page is whole"
        );
        want.extend([(1, "Page"), (2, "Text")]);
        assert_eq!(names(&got), want);
        // the limit counts the frame and the page together
        assert!(window_tree(frame(), page, 6).is_err());
    }

    #[test]
    fn a_frame_that_shows_its_document_is_not_asked_for_a_page() {
        let mut f = frame();
        f.children[1].kind = "Document";
        let got = window_tree(f, || Err("asked".into()), 100).unwrap();
        assert_eq!(got.len(), 5);
    }

    #[test]
    fn a_tree_with_an_unread_part_is_an_error() {
        let none = || Ok(None);
        let mut f = frame();
        f.children[0].children[1].node_fails = true;
        assert_eq!(window_tree(f, none, 100).unwrap_err(), "node");
        let mut f = frame();
        f.children[1].children_fail = true;
        assert_eq!(window_tree(f, none, 100).unwrap_err(), "children");
        let failed = || Err("page".to_string());
        assert_eq!(window_tree(frame(), failed, 100).unwrap_err(), "page");
        let mut p = el("Page", vec![]);
        p.children_fail = true;
        assert!(window_tree(frame(), || Ok(Some(p)), 100).is_err());
    }
}
