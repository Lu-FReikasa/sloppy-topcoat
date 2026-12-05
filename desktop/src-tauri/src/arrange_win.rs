//! The Windows side of "arrange my windows" (#321): the arranger window over one screen, the live
//! DWM thumbnails in its tiles, and the placing of the real windows.
//!
//! UNVERIFIED on real hardware: written and type-checked for the Windows target without a Windows
//! machine. In particular: the thumbnails' places on a screen whose scale is not 100 % (the
//! spike c saw them sharp at 150 % and 175 % with a per-monitor-v2 window, as Tauri's are), the
//! double `SetWindowPos` across screens of different DPI, the put-back against Snap layouts and
//! FancyZones, and the z-order coverage test.

use std::sync::{Mutex, OnceLock};
use std::time::Instant;

use tauri::{AppHandle, Manager, PhysicalPosition, PhysicalSize, WebviewUrl, WebviewWindowBuilder};
use windows::Win32::Foundation::{HWND, LPARAM, RECT};
use windows::Win32::Graphics::Dwm::{
    DwmQueryThumbnailSourceSize, DwmRegisterThumbnail, DwmUnregisterThumbnail,
    DwmUpdateThumbnailProperties, DWM_THUMBNAIL_PROPERTIES, DWM_TNP_OPACITY,
    DWM_TNP_RECTDESTINATION, DWM_TNP_SOURCECLIENTAREAONLY, DWM_TNP_VISIBLE,
};
use windows::Win32::Graphics::Gdi::{
    GetMonitorInfoW, MonitorFromWindow, HMONITOR, MONITORINFO, MONITOR_DEFAULTTONEAREST,
};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GetClassNameW, GetForegroundWindow, GetGUIThreadInfo, GetWindowRect,
    GetWindowTextW, GetWindowThreadProcessId, IsIconic, SetWindowPos, ShowWindow, GUITHREADINFO,
    GUI_INMOVESIZE, SWP_NOACTIVATE, SWP_NOZORDER, SW_RESTORE,
};

use crate::arrange::{self, Layout, Moved, Node};
use crate::wm::{classify, Rect, Skip};
use crate::wm_win;

const LABEL: &str = "arrange";
/// The title strip of a tile, in CSS pixels; the thumbnail stands below it.
const TITLE_CSS: f64 = 26.0;
/// The strip under the tiles that keeps the key hint (`#hint` in `arrange.css`) clear of the
/// thumbnails, which Windows draws over the page.
const HINT_CSS: f64 = 28.0;
/// A tile's border (`.tile` in `arrange.css`); the thumbnail stays inside it.
const BORDER_CSS: f64 = 2.0;

#[derive(Default)]
struct State {
    tree: Option<Node>,
    zoom: Vec<usize>,
    /// The screen's work area (physical pixels) and its scale.
    area: Rect,
    scale: f64,
    /// Per window: its title, class and whether its thumbnail would be a blank page.
    info: Vec<(isize, String, bool)>,
    thumbs: Vec<isize>,
    layout: Layout,
}

static APP: OnceLock<AppHandle> = OnceLock::new();

/// The client hands itself over once, so the window hook can say a let-be window in the tray.
pub fn set_app(app: &AppHandle) {
    let _ = APP.set(app.clone());
}

fn state() -> &'static Mutex<State> {
    static S: OnceLock<Mutex<State>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(State::default()))
}

fn rect(r: &RECT) -> Rect {
    Rect {
        x: r.left,
        y: r.top,
        w: r.right - r.left,
        h: r.bottom - r.top,
    }
}

unsafe extern "system" fn collect(hwnd: HWND, lparam: LPARAM) -> windows::core::BOOL {
    (*(lparam.0 as *mut Vec<HWND>)).push(hwnd);
    windows::core::BOOL(1)
}

unsafe fn class_of(hwnd: HWND) -> String {
    let mut buf = [0u16; 256];
    let n = GetClassNameW(hwnd, &mut buf);
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

/// A window's title, read only while the arranger is open (the tracker keeps none) and shown
/// only on this screen.
unsafe fn title_of(hwnd: HWND) -> String {
    let mut buf = [0u16; 256];
    let n = GetWindowTextW(hwnd, &mut buf);
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

unsafe fn monitor_of(hwnd: HWND) -> (HMONITOR, Rect) {
    let m = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
    let mut info = MONITORINFO {
        cbSize: std::mem::size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    let _ = GetMonitorInfoW(m, &mut info);
    (m, rect(&info.rcWork))
}

/// Builds the arranger's window, hidden, once. The client calls this at start-up from a task of its
/// own: building a web view inside a key's handler waits for the event loop that runs the handler,
/// so the client froze on the first Ctrl+Alt+N (seen on Windows, 2026-12-05).
pub fn build_window(app: &AppHandle) -> Result<(), String> {
    if app.get_webview_window(LABEL).is_some() {
        return Ok(());
    }
    WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("arrange.html".into()))
        .title("Topcoat")
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .visible(false)
        .build()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// The key: opens the arranger over the screen of the window in front, or, while it is open,
/// leaves (as Esc does). What goes wrong is said in the tray: a GUI program has no console.
pub fn toggle(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(LABEL) {
        if w.is_visible().unwrap_or(false) {
            leave(app);
            return;
        }
    }
    if let Err(e) = open(app) {
        eprintln!("arrange: {e}");
        crate::say_in_tray(app, &e);
    }
}

fn open(app: &AppHandle) -> Result<(), String> {
    // never built here (see build_window): if start-up has not built it yet, build it now from a
    // task of its own and let the next press open it
    let Some(w) = app.get_webview_window(LABEL) else {
        let app = app.clone();
        tauri::async_runtime::spawn(async move {
            if let Err(e) = build_window(&app) {
                eprintln!("arrange: the window could not be built: {e}");
            }
        });
        return Err(
            "Topcoat is still preparing the arranger: press the key again in a moment.".into(),
        );
    };
    let own = app
        .get_webview_window(LABEL)
        .and_then(|w| w.hwnd().ok())
        .map(|h| h.0 as isize);
    unsafe {
        let front = GetForegroundWindow();
        let (mon, area) = monitor_of(front);
        // every top-level window, in z-order from the top: what lies above a window covers it
        let mut all: Vec<HWND> = Vec::new();
        let _ = EnumWindows(Some(collect), LPARAM(&mut all as *mut _ as isize));
        let mut above: Vec<Rect> = Vec::new();
        let mut picked: Vec<(isize, String, bool)> = Vec::new();
        for h in all {
            let w = wm_win::read(h);
            // a window of another virtual desktop is not drawn here: it covers nothing
            let kind = classify(&w);
            if Some(w.hwnd) == own || kind.is_none() || kind == Some(Err(Skip::OtherDesktop)) {
                continue;
            }
            let on_screen = MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST) == mon;
            if on_screen && kind == Some(Ok(())) {
                let blank =
                    arrange::blank_when_covered(&class_of(h), arrange::covered(w.rect, &above));
                picked.push((w.hwnd, title_of(h), blank));
            }
            above.push(w.rect);
        }
        let tree = arrange::build(&picked.iter().map(|p| p.0).collect::<Vec<_>>())
            .ok_or("There is no window to arrange on this screen.")?;
        // the screen's scale, not the front window's: a DPI-unaware program is told 96 everywhere
        let (mut dx, mut dy) = (96u32, 96u32);
        let _ = GetDpiForMonitor(mon, MDT_EFFECTIVE_DPI, &mut dx, &mut dy);
        let scale = dx.max(96) as f64 / 96.0;
        let mut s = state().lock().map_err(|e| e.to_string())?;
        s.tree = Some(tree);
        s.zoom.clear();
        s.layout.end(); // the windows of the old arrangement are free again
        s.area = area;
        s.scale = scale;
        s.info = picked;
    }
    let area = state().lock().map_err(|e| e.to_string())?.area;
    // twice, as for the windows it places: a move onto a screen of another scale makes Windows
    // rescale the window first (it ran over onto the next screen at 175 % next to 150 %, seen
    // 2026-12-05); the second time it gets the work area exactly
    // (at most three times: stop once it stands exactly on the work area)
    let pos = PhysicalPosition::new(area.x, area.y);
    let size = PhysicalSize::new(area.w as u32, area.h as u32);
    for _ in 0..3 {
        let _ = w.set_position(pos);
        let _ = w.set_size(size);
        if w.outer_position().ok() == Some(pos) && w.outer_size().ok() == Some(size) {
            break;
        }
    }
    let _ = w.show();
    // the scale stays the screen's (GetDpiForMonitor above): the page gets physical pixels and
    // divides by its own devicePixelRatio, so the web view's scale (which may lag a move) is not
    // needed here, and the windows `leave` places get the gaps of the screen they stand on
    let _ = w.set_focus();
    // the page may not have loaded on the first open: it is drawn again once it asks
    draw(app);
    Ok(())
}

/// Draws the tiles of the zoom: the page gets their rects in CSS pixels, Windows the thumbnails.
pub fn draw(app: &AppHandle) {
    let Some(w) = app.get_webview_window(LABEL) else {
        return;
    };
    let Ok(dest) = w.hwnd() else { return };
    let Ok(mut s) = state().lock() else { return };
    let Some(tree) = s.tree.clone() else { return };
    unsafe {
        for t in s.thumbs.drain(..) {
            let _ = DwmUnregisterThumbnail(t);
        }
    }
    // the arranger covers the work area: tiles are relative to it, above the hint's strip
    let local = Rect {
        x: 0,
        y: 0,
        w: s.area.w,
        h: s.area.h - (HINT_CSS * s.scale).round() as i32,
    };
    let tiles = arrange::tiles(&tree, &s.zoom, local, s.scale);
    let top = (TITLE_CSS * s.scale).round() as i32;
    // 4 px in from the sides and the bottom, more where the border is wider (200 % and up)
    let edge = ((BORDER_CSS * s.scale).ceil() as i32).max(4);
    let mut out = Vec::new();
    for (h, r) in &tiles {
        let (title, blank) = s
            .info
            .iter()
            .find(|i| i.0 == *h)
            .map(|i| (i.1.clone(), i.2))
            .unwrap_or_default();
        if !blank {
            unsafe {
                if let Ok(thumb) = DwmRegisterThumbnail(HWND(dest.0), HWND(*h as *mut _)) {
                    let room = Rect {
                        x: r.x + edge,
                        y: r.y + top,
                        w: r.w - 2 * edge,
                        h: r.h - top - edge,
                    };
                    let p = match DwmQueryThumbnailSourceSize(thumb) {
                        Ok(size) => arrange::fit(size.cx, size.cy, room),
                        Err(_) => room,
                    };
                    let props = DWM_THUMBNAIL_PROPERTIES {
                        dwFlags: DWM_TNP_RECTDESTINATION
                            | DWM_TNP_VISIBLE
                            | DWM_TNP_OPACITY
                            | DWM_TNP_SOURCECLIENTAREAONLY,
                        rcDestination: RECT {
                            left: p.x,
                            top: p.y,
                            right: p.x + p.w,
                            bottom: p.y + p.h,
                        },
                        opacity: 255,
                        fVisible: true.into(),
                        fSourceClientAreaOnly: false.into(),
                        ..Default::default()
                    };
                    let _ = DwmUpdateThumbnailProperties(thumb, &props);
                    s.thumbs.push(thumb);
                }
            }
        }
        // physical pixels, as the thumbnails: the page divides by its own devicePixelRatio, so
        // tiles and thumbnails line up whatever scale the web view ends up with on this screen
        out.push(serde_json::json!({
            "hwnd": h, "title": title, "covered": blank,
            "x": r.x, "y": r.y, "w": r.w, "h": r.h,
        }));
    }
    let js = format!(
        "window.arrangeShow && window.arrangeShow({})",
        serde_json::json!({
            "tiles": out,
            "titleStrip": top,
            "hintStrip": s.area.h - local.h,
        })
    );
    let _ = w.eval(&js);
}

/// Places a window's visible frame at `frame` (physical pixels of its destination screen). Twice
/// across screens of different DPI: the first move lets Windows rescale it, the second puts it
/// where it belongs.
unsafe fn place(hwnd: isize, frame: Rect) {
    let h = HWND(hwnd as *mut _);
    if IsIconic(h).as_bool() {
        let _ = ShowWindow(h, SW_RESTORE);
    }
    for _ in 0..2 {
        let now = wm_win::read(h).rect;
        let mut wr = RECT::default();
        let _ = GetWindowRect(h, &mut wr);
        let r = arrange::window_rect(frame, now, rect(&wr));
        let _ = SetWindowPos(h, None, r.x, r.y, r.w, r.h, SWP_NOZORDER | SWP_NOACTIVATE);
    }
}

/// Enter on a tile: zoom into its group; on a single window, place it at its tile and bring it
/// forward, the arranger hidden (the layout stays active until it is left).
pub fn zoom(app: &AppHandle, hwnd: isize) {
    let leaf = {
        let Ok(mut s) = state().lock() else { return };
        let Some(tree) = s.tree.clone() else { return };
        // only a tile on show (the page names windows by number: nothing else may be placed)
        if !arrange::tiles(&tree, &s.zoom, s.area, s.scale)
            .iter()
            .any(|(h, _)| *h == hwnd)
        {
            return;
        }
        let next = arrange::zoom_in(&tree, &s.zoom, hwnd);
        let leaf = matches!(arrange::at(&tree, &next), Some(Node::Leaf(_))) || next == s.zoom;
        if !leaf {
            s.zoom = next;
        }
        leaf
    };
    if !leaf {
        draw(app);
        return;
    }
    let Ok(mut s) = state().lock() else { return };
    let Some(tree) = s.tree.clone() else { return };
    let area = s.area;
    let frame = arrange::tiles(&tree, &s.zoom, area, s.scale)
        .into_iter()
        .find(|(h, _)| *h == hwnd)
        .map(|(_, r)| r)
        .unwrap_or(area);
    s.layout.place(hwnd, frame, Instant::now());
    close(&mut s); // the arranger goes: its thumbnails and titles with it
    drop(s);
    unsafe { place(hwnd, frame) };
    if let Some(w) = app.get_webview_window(LABEL) {
        let _ = w.hide();
    }
    wm_win::bring_forward(hwnd);
}

/// Backspace: one level out.
pub fn zoom_out(app: &AppHandle) {
    if let Ok(mut s) = state().lock() {
        s.zoom.pop();
    }
    draw(app);
}

/// Esc: every window to its tile of the overview, the arranger gone; the layout stays active, so
/// Topcoat puts back a window another tool moves (`moved`).
pub fn leave(app: &AppHandle) {
    let Ok(mut s) = state().lock() else { return };
    let tree = s.tree.clone();
    close(&mut s);
    if let Some(tree) = tree {
        let now = Instant::now();
        let tiles = arrange::tiles(&tree, &[], s.area, s.scale);
        for (h, r) in &tiles {
            s.layout.place(*h, *r, now);
        }
        drop(s);
        for (h, r) in tiles {
            unsafe { place(h, r) };
        }
    }
    if let Some(w) = app.get_webview_window(LABEL) {
        let _ = w.hide();
    }
}

/// The arranger closes: no thumbnails, no titles, no tree left (a stale click places nothing).
fn close(s: &mut State) {
    unsafe {
        for t in s.thumbs.drain(..) {
            let _ = DwmUnregisterThumbnail(t);
        }
    }
    s.info.clear(); // the titles go with the arranger
    s.tree = None;
    s.zoom.clear();
}

/// Whether the person is dragging or sizing the window right now (its thread is in a move/size loop).
unsafe fn in_drag(hwnd: isize) -> bool {
    let thread = GetWindowThreadProcessId(HWND(hwnd as *mut _), None);
    let mut info = GUITHREADINFO {
        cbSize: std::mem::size_of::<GUITHREADINFO>() as u32,
        ..Default::default()
    };
    thread != 0
        && GetGUIThreadInfo(thread, &mut info).is_ok()
        && (info.flags & GUI_INMOVESIZE) == GUI_INMOVESIZE
}

/// From the window hook: a window moved or changed size. A window that another tool keeps moving
/// is let be, and said in the tray.
pub fn on_moved(hwnd: isize, frame: Rect) {
    if let Some(say) = moved(hwnd, frame) {
        if let Some(app) = APP.get() {
            crate::say_in_tray(app, say);
        }
    }
}

/// The window manager saw a window move: while a layout is active, Topcoat is its only placer.
/// Returns what to say when a window is let be.
fn moved(hwnd: isize, frame: Rect) -> Option<&'static str> {
    let mut s = state().lock().ok()?;
    if !s.layout.is_active() || !s.layout.has(hwnd) {
        return None;
    }
    if unsafe { in_drag(hwnd) } {
        // the person drags it: it leaves the layout, Topcoat doesn't fight them
        s.layout.release(hwnd);
        return None;
    }
    match s.layout.moved(hwnd, frame, Instant::now()) {
        Moved::Nothing => None,
        Moved::PutBack(r) => {
            drop(s);
            unsafe { place(hwnd, r) };
            None
        }
        Moved::LetBe => {
            Some("Another tool keeps moving a window of the layout: Topcoat lets it be.")
        }
    }
}
