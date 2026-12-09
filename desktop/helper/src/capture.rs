//! The pixel fallback (#323, D131): one window, never the whole screen, as a picture for a local
//! vision model. It is the last resort, for programs that show nothing to UI Automation (games,
//! custom-drawn apps). The window must be one `windows` lists now and that the reading rules let
//! through (its program, title, private-window check, Topcoat's own programs, the deny lists): the
//! same rules as `tree`. Windows draws a yellow border around a window while it is captured
//! (`Windows.Graphics.Capture`), which is the visible sign. The picture goes to the node, the node
//! to the hub, and the hub hands it only to a vision model loaded on one of the person's own nodes
//! (D33, D125); the agent gets the model's description, the pixels are kept nowhere.

use serde::{Deserialize, Serialize};

use crate::protocol::{listed_window, Desktop, Reply};
use crate::rules::Rules;

/// The sides tried in turn until the picture fits [`MAX_JPEG`].
pub const SIDES: [u32; 3] = [1280, 960, 640];
/// The most bytes of one JPEG: in base64 it stays well below the node's reply cap (512 KiB).
pub const MAX_JPEG: usize = 300 << 10;

/// What the capture gives: the picture's size in pixels and the JPEG.
#[derive(Debug, Clone, PartialEq)]
pub struct Image {
    pub width: u32,
    pub height: u32,
    pub jpeg: Vec<u8>,
}

/// The picture as it goes out: `data` is the JPEG in base64.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Picture {
    pub content_type: String,
    pub width: u32,
    pub height: u32,
    pub data: String,
}

/// The size a picture of `w`×`h` gets to fit within `max` on its longer side (never larger).
pub fn fit(w: u32, h: u32, max: u32) -> (u32, u32) {
    let long = w.max(h);
    if long <= max || long == 0 {
        return (w, h);
    }
    let scale = |v: u32| ((v as u64 * max as u64 + long as u64 / 2) / long as u64).max(1) as u32;
    (scale(w), scale(h))
}

/// Scales BGRA pixels (`w`×`h`, rows of `stride` bytes) down to `nw`×`nh` by averaging each
/// target pixel's box of source pixels.
pub fn scale_bgra(src: &[u8], w: u32, h: u32, stride: usize, nw: u32, nh: u32) -> Vec<u8> {
    let (w, h, nw, nh) = (w as usize, h as usize, nw as usize, nh as usize);
    let mut out = vec![0u8; nw * nh * 4];
    for y in 0..nh {
        let (y0, y1) = (y * h / nh, ((y + 1) * h / nh).max(y * h / nh + 1).min(h));
        for x in 0..nw {
            let (x0, x1) = (x * w / nw, ((x + 1) * w / nw).max(x * w / nw + 1).min(w));
            let mut sum = [0u32; 4];
            for sy in y0..y1 {
                for sx in x0..x1 {
                    let i = sy * stride + sx * 4;
                    for (c, s) in sum.iter_mut().enumerate() {
                        *s += src.get(i + c).copied().unwrap_or(0) as u32;
                    }
                }
            }
            let n = ((y1 - y0) * (x1 - x0)).max(1) as u32;
            let o = (y * nw + x) * 4;
            for c in 0..4 {
                out[o + c] = (sum[c] / n) as u8;
            }
        }
    }
    out
}

const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/// Standard base64 with padding (no new dependency for one encoder).
pub fn base64(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            chunk.get(1).copied().unwrap_or(0),
            chunk.get(2).copied().unwrap_or(0),
        ];
        let n = (b[0] as u32) << 16 | (b[1] as u32) << 8 | b[2] as u32;
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(B64[(n >> (18 - 6 * i) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// `capture`: the window must pass the reading rules; then its picture is taken, smaller until it
/// fits [`MAX_JPEG`].
pub fn answer(handle: &str, rules: &Rules, desktop: &dyn Desktop, reply: &mut Reply) {
    let Some(w) = listed_window(handle, rules, desktop, reply) else {
        return;
    };
    // The picture holds whatever the window hosts, child windows of other programs too: the same
    // element check as `tree` (every element's program, inner private titles) comes first.
    match desktop
        .tree(handle)
        .map(|nodes| rules.filter_tree(nodes).is_some())
    {
        Ok(true) => {}
        Ok(false) => {
            reply.withheld = 1;
            return;
        }
        Err(e) => {
            reply.error = e;
            return;
        }
    }
    for side in SIDES {
        match desktop.capture(handle, side) {
            Ok(img) if img.jpeg.len() <= MAX_JPEG && img.jpeg.starts_with(&[0xFF, 0xD8, 0xFF]) => {
                reply.image = Some(Picture {
                    content_type: "image/jpeg".into(),
                    width: img.width,
                    height: img.height,
                    data: base64(&img.jpeg),
                });
                reply.window = Some(rules.cut_window(w));
                return;
            }
            Ok(img) if img.jpeg.starts_with(&[0xFF, 0xD8, 0xFF]) => continue, // too big: smaller
            Ok(_) => {
                reply.error = "the window's picture is not a JPEG".into();
                return;
            }
            Err(e) => {
                reply.error = e;
                return;
            }
        }
    }
    reply.error = "the window's picture stays too large even at 640 pixels".into();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_picture_fits_its_longer_side_and_is_never_enlarged() {
        assert_eq!(fit(2560, 1440, 1280), (1280, 720));
        assert_eq!(fit(1440, 2560, 1280), (720, 1280));
        assert_eq!(fit(800, 600, 1280), (800, 600));
        assert_eq!(fit(5000, 1, 1280), (1280, 1));
        assert_eq!(fit(0, 0, 1280), (0, 0));
    }

    #[test]
    fn scaling_averages_boxes_and_respects_the_stride() {
        // 4x2, stride with 8 bytes of padding per row; scaled to 2x1
        let mut src = Vec::new();
        for row in [[10u8, 30, 50, 70], [30, 50, 70, 90]] {
            for v in row {
                src.extend_from_slice(&[v, v, v, 255]);
            }
            src.extend_from_slice(&[0; 8]);
        }
        let out = scale_bgra(&src, 4, 2, 24, 2, 1);
        assert_eq!(out, vec![30, 30, 30, 255, 70, 70, 70, 255]);
    }

    #[test]
    fn base64_is_the_standard_one() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(b"foobar"), "Zm9vYmFy");
        assert_eq!(base64(&[0xFF, 0xD8, 0xFF]), "/9j/");
    }
}
