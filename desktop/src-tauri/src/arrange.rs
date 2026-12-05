//! "Arrange my windows" (D131, #321): the client's window manager, part 2. A key lays the nest over
//! the screen of the window in front: the person's windows on that screen as tiles of nested
//! splits, each showing a live DWM thumbnail, not the window moved. Enter on a tile zooms into its
//! group, or for a single window restores it and places it there, in front. Leaving the mode places
//! every real window at its tile. While a layout is active Topcoat is the only placer: a window
//! that another tool (Snap layouts, FancyZones) moves away is put back, a few times, then left.
//!
//! This file is the part without Windows: the tree, the tiles of a zoom, where a window goes in
//! physical pixels of its destination screen, which windows are covered (a covered Chromium window
//! paints no page, so its thumbnail would be a blank page: D131 spike c), and the "only placer"
//! rule. `arrange_win.rs` draws and places.

use std::collections::HashMap;
use std::time::{Duration, Instant};

use crate::wm::Rect;

/// `X`: the children stand side by side; `Y`: above each other (as in `web/src/desktop/nest.ts`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Split {
    X,
    Y,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Node {
    Leaf(isize),
    Split(Split, Vec<Node>),
}

/// The gap between tiles, in physical pixels at 100 %.
const GAP: i32 = 8;

/// The windows (newest in front first) as a nest: the newest takes one half, the others share the
/// other half the same way, split side by side, then above each other, and so on.
pub fn build(hwnds: &[isize]) -> Option<Node> {
    fn go(h: &[isize], split: Split) -> Node {
        if h.len() == 1 {
            return Node::Leaf(h[0]);
        }
        let next = if split == Split::X {
            Split::Y
        } else {
            Split::X
        };
        let (a, b) = h.split_at(1);
        let mut kids = vec![go(a, next)];
        kids.push(go(b, next));
        Node::Split(split, kids)
    }
    (!hwnds.is_empty()).then(|| go(hwnds, Split::X))
}

/// The node at a zoom path ([] is the whole tree).
pub fn at<'a>(node: &'a Node, zoom: &[usize]) -> Option<&'a Node> {
    match (zoom.split_first(), node) {
        (None, n) => Some(n),
        (Some((i, rest)), Node::Split(_, kids)) => kids.get(*i).and_then(|k| at(k, rest)),
        _ => None,
    }
}

/// The windows of a node in their order.
#[cfg(test)]
pub fn leaves(node: &Node) -> Vec<isize> {
    match node {
        Node::Leaf(h) => vec![*h],
        Node::Split(_, kids) => kids.iter().flat_map(leaves).collect(),
    }
}

/// The path to a window's leaf.
pub fn path_of(node: &Node, hwnd: isize) -> Option<Vec<usize>> {
    match node {
        Node::Leaf(h) => (*h == hwnd).then(Vec::new),
        Node::Split(_, kids) => kids.iter().enumerate().find_map(|(i, k)| {
            path_of(k, hwnd).map(|mut p| {
                p.insert(0, i);
                p
            })
        }),
    }
}

/// One level deeper towards `hwnd` from `zoom`.
pub fn zoom_in(node: &Node, zoom: &[usize], hwnd: isize) -> Vec<usize> {
    match path_of(node, hwnd) {
        Some(p) if p.len() > zoom.len() && p.starts_with(zoom) => p[..zoom.len() + 1].to_vec(),
        _ => zoom.to_vec(),
    }
}

/// Where each window of the framed node stands when it fills `area`, gaps scaled by `scale`.
pub fn tiles(node: &Node, zoom: &[usize], area: Rect, scale: f64) -> Vec<(isize, Rect)> {
    let gap = (GAP as f64 * scale).round() as i32;
    let mut out = Vec::new();
    fn lay(n: &Node, r: Rect, gap: i32, out: &mut Vec<(isize, Rect)>) {
        match n {
            Node::Leaf(h) => out.push((*h, r)),
            Node::Split(s, kids) => {
                let k = kids.len() as i32;
                let along = if *s == Split::X { r.w } else { r.h };
                let each = (along - gap * (k - 1)).max(k) / k;
                for (i, c) in kids.iter().enumerate() {
                    let off = i as i32 * (each + gap);
                    // the last child takes what rounding left over
                    let size = if i as i32 == k - 1 { along - off } else { each };
                    let cr = if *s == Split::X {
                        Rect {
                            x: r.x + off,
                            y: r.y,
                            w: size,
                            h: r.h,
                        }
                    } else {
                        Rect {
                            x: r.x,
                            y: r.y + off,
                            w: r.w,
                            h: size,
                        }
                    };
                    lay(c, cr, gap, out);
                }
            }
        }
    }
    if let Some(n) = at(node, zoom) {
        lay(n, area, gap, &mut out);
    }
    out
}

/// The window rectangle that puts a window's visible frame at `target`: Windows 10 and 11 draw an
/// invisible resize border around a window, so its window rectangle is larger than the frame DWM
/// reports (`DWMWA_EXTENDED_FRAME_BOUNDS`). Both are physical pixels of the same screen.
pub fn window_rect(target: Rect, frame: Rect, window: Rect) -> Rect {
    Rect {
        x: target.x + (window.x - frame.x),
        y: target.y + (window.y - frame.y),
        w: target.w + (window.w - frame.w),
        h: target.h + (window.h - frame.h),
    }
}

/// A thumbnail of a `src_w` x `src_h` window inside `dest`, its shape kept and centred: DWM stretches
/// a thumbnail to whatever rectangle it is given.
pub fn fit(src_w: i32, src_h: i32, dest: Rect) -> Rect {
    if src_w <= 0 || src_h <= 0 || dest.w <= 0 || dest.h <= 0 {
        return dest;
    }
    let k = (dest.w as f64 / src_w as f64).min(dest.h as f64 / src_h as f64);
    let w = ((src_w as f64 * k).round() as i32).min(dest.w);
    let h = ((src_h as f64 * k).round() as i32).min(dest.h);
    Rect {
        x: dest.x + (dest.w - w) / 2,
        y: dest.y + (dest.h - h) / 2,
        w,
        h,
    }
}

/// How much of `r` the rectangles above it cover, from 0 to 1.
pub fn covered(r: Rect, above: &[Rect]) -> f64 {
    let area = r.w as i64 * r.h as i64;
    if area <= 0 {
        return 0.0;
    }
    let clip: Vec<Rect> = above
        .iter()
        .filter_map(|a| {
            let x0 = a.x.max(r.x);
            let y0 = a.y.max(r.y);
            let x1 = (a.x + a.w).min(r.x + r.w);
            let y1 = (a.y + a.h).min(r.y + r.h);
            (x1 > x0 && y1 > y0).then_some(Rect {
                x: x0,
                y: y0,
                w: x1 - x0,
                h: y1 - y0,
            })
        })
        .collect();
    // the union's area over the grid of all edges
    let mut xs: Vec<i32> = clip.iter().flat_map(|c| [c.x, c.x + c.w]).collect();
    let mut ys: Vec<i32> = clip.iter().flat_map(|c| [c.y, c.y + c.h]).collect();
    xs.sort_unstable();
    xs.dedup();
    ys.sort_unstable();
    ys.dedup();
    let mut sum = 0i64;
    for xw in xs.windows(2) {
        for yw in ys.windows(2) {
            let inside = clip
                .iter()
                .any(|c| c.x <= xw[0] && xw[1] <= c.x + c.w && c.y <= yw[0] && yw[1] <= c.y + c.h);
            if inside {
                sum += (xw[1] - xw[0]) as i64 * (yw[1] - yw[0]) as i64;
            }
        }
    }
    sum as f64 / area as f64
}

/// A Chromium window (`Chrome_WidgetWin_1`: Chrome, Edge, Electron) that is covered whole paints
/// no page, so its thumbnail would show a blank page: the tile says "covered" instead.
pub fn blank_when_covered(class: &str, coverage: f64) -> bool {
    class.eq_ignore_ascii_case("Chrome_WidgetWin_1") && coverage >= 0.98
}

/// How often a window that another tool moves away is put back before Topcoat lets it be.
const MAX_PUT_BACK: u32 = 3;
/// A move this soon after Topcoat placed a window is its own placing settling.
const OWN_MOVE: Duration = Duration::from_millis(500);
/// A move within this many pixels is no move.
const SLACK: i32 = 2;

/// The active layout: where each window's frame belongs.
#[derive(Default)]
pub struct Layout {
    targets: HashMap<isize, Rect>,
    placed: HashMap<isize, Instant>,
    put_back: HashMap<isize, u32>,
}

/// What to do about a window that moved while a layout is active.
#[derive(Debug, PartialEq, Eq)]
pub enum Moved {
    /// Not ours, or where it belongs.
    Nothing,
    /// Another tool moved it: put its frame back here.
    PutBack(Rect),
    /// It was moved away too often: Topcoat lets it be (and says so).
    LetBe,
}

impl Layout {
    pub fn is_active(&self) -> bool {
        !self.targets.is_empty()
    }

    /// Topcoat places a window's frame at `frame` now.
    pub fn place(&mut self, hwnd: isize, frame: Rect, now: Instant) {
        self.targets.insert(hwnd, frame);
        self.placed.insert(hwnd, now);
    }

    /// Whether a window belongs to the layout.
    pub fn has(&self, hwnd: isize) -> bool {
        self.targets.contains_key(&hwnd)
    }

    /// The person moves the window themselves: it leaves the layout, Topcoat doesn't fight them.
    pub fn release(&mut self, hwnd: isize) {
        self.targets.remove(&hwnd);
    }

    /// A new arrangement replaces the old one.
    pub fn end(&mut self) {
        *self = Layout::default();
    }

    /// A window's frame is at `frame` now (a location-change event).
    pub fn moved(&mut self, hwnd: isize, frame: Rect, now: Instant) -> Moved {
        let Some(t) = self.targets.get(&hwnd).copied() else {
            return Moved::Nothing;
        };
        let near = (t.x - frame.x).abs() <= SLACK
            && (t.y - frame.y).abs() <= SLACK
            && (t.w - frame.w).abs() <= SLACK
            && (t.h - frame.h).abs() <= SLACK;
        let own = self
            .placed
            .get(&hwnd)
            .is_some_and(|p| now.duration_since(*p) < OWN_MOVE);
        if near || own {
            return Moved::Nothing;
        }
        let n = self.put_back.entry(hwnd).or_insert(0);
        *n += 1;
        if *n > MAX_PUT_BACK {
            self.targets.remove(&hwnd);
            return Moved::LetBe;
        }
        self.placed.insert(hwnd, now);
        Moved::PutBack(t)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const AREA: Rect = Rect {
        x: 0,
        y: 0,
        w: 1000,
        h: 600,
    };

    #[test]
    fn the_newest_window_gets_the_biggest_place() {
        let t = build(&[1, 2, 3]).unwrap();
        let got = tiles(&t, &[], AREA, 1.0);
        let r1 = got.iter().find(|(h, _)| *h == 1).unwrap().1;
        let r2 = got.iter().find(|(h, _)| *h == 2).unwrap().1;
        assert!(r1.w * r1.h > r2.w * r2.h);
        assert_eq!(leaves(&t), vec![1, 2, 3]);
        // side by side, then above each other; the gap between them
        assert_eq!(
            r1,
            Rect {
                x: 0,
                y: 0,
                w: 496,
                h: 600
            }
        );
        assert_eq!(
            r2,
            Rect {
                x: 504,
                y: 0,
                w: 496,
                h: 296
            }
        );
        assert!(build(&[]).is_none());
        assert_eq!(build(&[7]), Some(Node::Leaf(7)));
    }

    #[test]
    fn zooming_frames_one_group_in_the_whole_area() {
        let t = build(&[1, 2, 3, 4]).unwrap();
        let z = zoom_in(&t, &[], 4);
        assert_eq!(z, vec![1]);
        let got = tiles(&t, &z, AREA, 1.0);
        assert_eq!(
            got.iter().map(|(h, _)| *h).collect::<Vec<_>>(),
            vec![2, 3, 4]
        );
        assert_eq!(got[0].1.w, AREA.w, "the group fills the area");
        assert_eq!(zoom_in(&t, &z, 4), vec![1, 1]);
        assert_eq!(zoom_in(&t, &[1, 1], 4), vec![1, 1, 1]);
        assert_eq!(at(&t, &[1, 1, 1]), Some(&Node::Leaf(4)));
        assert_eq!(
            zoom_in(&t, &[1, 1, 1], 4),
            vec![1, 1, 1],
            "a leaf is as deep as it goes"
        );
        assert_eq!(zoom_in(&t, &[0], 4), vec![0], "not below this group");
        // gaps grow with the screen's scale
        let t2 = build(&[1, 2]).unwrap();
        assert_eq!(tiles(&t2, &[], AREA, 1.5)[1].1.x, 500 - 6 + 12);
    }

    #[test]
    fn a_frame_is_placed_through_the_invisible_border() {
        // a window with a 7 px invisible border left, right and below
        let frame = Rect {
            x: 100,
            y: 100,
            w: 800,
            h: 600,
        };
        let window = Rect {
            x: 93,
            y: 100,
            w: 814,
            h: 607,
        };
        let target = Rect {
            x: 0,
            y: 0,
            w: 960,
            h: 1080,
        };
        assert_eq!(
            window_rect(target, frame, window),
            Rect {
                x: -7,
                y: 0,
                w: 974,
                h: 1087
            }
        );
    }

    #[test]
    fn coverage_counts_overlaps_once() {
        let r = Rect {
            x: 0,
            y: 0,
            w: 100,
            h: 100,
        };
        assert_eq!(covered(r, &[]), 0.0);
        let left = Rect {
            x: -50,
            y: 0,
            w: 100,
            h: 100,
        };
        let right = Rect {
            x: 50,
            y: 0,
            w: 100,
            h: 100,
        };
        assert_eq!(covered(r, &[left]), 0.5);
        assert_eq!(covered(r, &[left, left]), 0.5);
        assert_eq!(covered(r, &[left, right]), 1.0);
        assert!(blank_when_covered(
            "Chrome_WidgetWin_1",
            covered(r, &[left, right])
        ));
        assert!(!blank_when_covered("Chrome_WidgetWin_1", 0.5));
        assert!(!blank_when_covered("Notepad", 1.0));
    }

    #[test]
    fn topcoat_puts_a_moved_window_back_a_few_times_then_lets_it_be() {
        let mut l = Layout::default();
        let t0 = Instant::now();
        let target = Rect {
            x: 0,
            y: 0,
            w: 500,
            h: 500,
        };
        l.place(1, target, t0);
        assert!(l.is_active());
        // its own placing settling, and a pixel off: nothing
        let away = Rect {
            x: 300,
            y: 0,
            w: 500,
            h: 500,
        };
        assert_eq!(
            l.moved(1, away, t0 + Duration::from_millis(100)),
            Moved::Nothing
        );
        assert_eq!(
            l.moved(1, Rect { x: 1, ..target }, t0 + Duration::from_secs(1)),
            Moved::Nothing
        );
        assert_eq!(l.moved(2, away, t0), Moved::Nothing, "not in the layout");
        let mut t = t0;
        for _ in 0..MAX_PUT_BACK {
            t += Duration::from_secs(1);
            assert_eq!(l.moved(1, away, t), Moved::PutBack(target));
        }
        t += Duration::from_secs(1);
        assert_eq!(l.moved(1, away, t), Moved::LetBe);
        assert_eq!(l.moved(1, away, t + Duration::from_secs(1)), Moved::Nothing);
        l.end();
        assert!(!l.is_active());
    }

    #[test]
    fn a_window_the_person_drags_leaves_the_layout() {
        let mut l = Layout::default();
        let t0 = Instant::now();
        let target = Rect {
            x: 0,
            y: 0,
            w: 500,
            h: 500,
        };
        l.place(1, target, t0);
        assert!(l.has(1));
        l.release(1);
        assert!(!l.has(1));
        let away = Rect { x: 300, ..target };
        assert_eq!(
            l.moved(1, away, t0 + Duration::from_secs(1)),
            Moved::Nothing
        );
    }

    #[test]
    fn a_thumbnail_keeps_its_shape() {
        let tile = Rect {
            x: 10,
            y: 20,
            w: 400,
            h: 400,
        };
        // a wide window in a square tile: full width, centred up and down
        assert_eq!(
            fit(1600, 900, tile),
            Rect {
                x: 10,
                y: 107,
                w: 400,
                h: 225
            }
        );
        // a tall one: full height, centred across
        assert_eq!(fit(500, 1000, tile).h, 400);
        assert_eq!(fit(500, 1000, tile).x, 110);
        assert_eq!(fit(0, 0, tile), tile, "no size known: the whole tile");
    }
}
