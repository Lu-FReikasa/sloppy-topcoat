//! The Windows side of guides (D131, #318): reads the screen for the state machine of
//! `guide.rs`, opens a guide's places and draws its frame, on a thread of its own.
//!
//! UNVERIFIED on real hardware: everything in this file was written and type-checked
//! (`cargo clippy --target x86_64-pc-windows-gnu`) without a Windows machine. In particular: that
//! a layered `WS_EX_TRANSPARENT` window takes no clicks and is skipped by `WindowFromPoint`, that
//! its per-pixel alpha (GDI draws with alpha 0; the pixels are made opaque afterwards) looks right
//! at 100/150/175 % and across two screens, that `WDA_EXCLUDEFROMCAPTURE` keeps it out of
//! screenshots, that `Ctrl+Alt+Esc` can be registered, that a re-read every 200 ms sees Settings'
//! page changes and toggles (no UI Automation events are used yet), and that `ms-settings:` opens
//! in an already open Settings window. Spike (e) checked these on the maintainer's PC (#318).
//! Still UNVERIFIED after its fixes: that `EnumWindows` (and so `windows_over`) lists windows in
//! z-order, front first, and that its owned, untitled and tool windows of other programs (system
//! overlays) do not keep the frame hidden too often; that a Settings page reached through `ms-settings:` gives its elements
//! new runtime ids; and that the shared, wrapper-free depth finds VSCodium's activity bar.

use std::cell::RefCell;
use std::collections::HashMap;
use std::sync::Arc;

use windows::core::{w, Interface, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    CloseHandle, COLORREF, HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM,
};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, CreateFontW, CreateSolidBrush, DeleteDC, DeleteObject,
    FillRect, GetMonitorInfoW, GetTextExtentPoint32W, MonitorFromRect, SelectObject, SetBkMode,
    SetTextColor, TextOutW, AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO, BITMAPINFOHEADER, BI_RGB,
    BLENDFUNCTION, CLEARTYPE_QUALITY, CLIP_DEFAULT_PRECIS, DEFAULT_CHARSET, DIB_RGB_COLORS,
    FW_SEMIBOLD, HBRUSH, HDC, HGDIOBJ, MONITORINFO, MONITOR_DEFAULTTONEAREST, OUT_DEFAULT_PRECIS,
    TRANSPARENT,
};
use windows::Win32::Storage::FileSystem::{GetDriveTypeW, GetFileAttributesW};
use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Ole::SafeArrayDestroy;
use windows::Win32::System::SystemInformation::GetWindowsDirectoryW;
use windows::Win32::System::Threading::{
    CreateProcessW, PROCESS_CREATION_FLAGS, PROCESS_INFORMATION, STARTUPINFOW,
};
use windows::Win32::UI::Accessibility::{
    ExpandCollapseState_Expanded, IUIAutomation2, IUIAutomationElement,
    IUIAutomationExpandCollapsePattern, IUIAutomationSelectionItemPattern,
    IUIAutomationTogglePattern, IUIAutomationTreeWalker, ToggleState_On,
    UIA_ExpandCollapsePatternId, UIA_SelectionItemPatternId, UIA_TogglePatternId,
};
use windows::Win32::UI::HiDpi::{
    GetDpiForMonitor, SetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
    MDT_EFFECTIVE_DPI,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    RegisterHotKey, UnregisterHotKey, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, VK_ESCAPE,
};
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetAncestor, GetForegroundWindow, IsIconic,
    MsgWaitForMultipleObjects, PeekMessageW, RegisterClassW, SetWindowDisplayAffinity,
    SetWindowPos, ShowWindow, TranslateMessage, UpdateLayeredWindow, WindowFromPoint, GA_ROOT,
    HWND_TOPMOST, MSG, PM_REMOVE, QS_ALLINPUT, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
    SWP_SHOWWINDOW, SW_HIDE, SW_SHOWNORMAL, ULW_ALPHA, WDA_EXCLUDEFROMCAPTURE, WM_HOTKEY,
    WNDCLASSW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT,
    WS_POPUP,
};

use crate::guide::{self, Draw, Guides, Launch, Screen, Seen, Target, WindowRef};
use crate::protocol::{Bounds, Desktop, Window, EARLY};
use crate::rules::Rules;
use crate::win::{control_type, describe, parse_handle, process_name, stacked, Uia};

/// How often a running guide looks at the screen.
const TICK_MS: u32 = 200;
/// How often the thread looks for a new guide while none runs.
const IDLE_MS: u32 = 500;
/// The hot key id of the stop key.
const STOP_KEY: i32 = 0x5447;
/// The longest a single UI Automation call of a tick may wait for a program.
const UIA_TIMEOUT_MS: u32 = 1500;
/// How many elements below the previous part are looked at to find the next part of a path (how
/// deep: `guide::DEPTH_PER_PART`).
const MAX_BELOW: usize = 2000;
/// How long a window's second check for private windows is trusted.
const CHECK_MS: u64 = 5000;
/// `DRIVE_FIXED` of `GetDriveTypeW`.
const DRIVE_FIXED: u32 = 3;
const INVALID_FILE_ATTRIBUTES: u32 = u32::MAX;
const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x400;

/// Starts the thread that runs this session's guides.
pub fn spawn(guides: Arc<Guides>) {
    std::thread::spawn(move || {
        // without UI Automation or a window no guide can be shown; the ops still answer, and a
        // started guide ends as lost when nothing ticks it (the hub sees no progress)
        let _ = unsafe { engine(&guides) };
    });
}

unsafe fn engine(guides: &Guides) -> Result<(), String> {
    // physical pixels everywhere: UI Automation's rectangles are physical too
    let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    CoInitializeEx(None, COINIT_MULTITHREADED)
        .ok()
        .map_err(|e| format!("COM: {e}"))?;
    let uia = Uia::new(Arc::new(Guides::new(String::new())))?;
    // a tick holds the guide's lock while it reads the screen, and the pipe's guide_status and
    // guide_control wait for that lock: a hung program must not keep UI Automation (and so a
    // Stop) waiting for its default 20 s
    if let Ok(a2) = uia.automation.cast::<IUIAutomation2>() {
        let _ = a2.SetConnectionTimeout(UIA_TIMEOUT_MS);
        let _ = a2.SetTransactionTimeout(UIA_TIMEOUT_MS);
    }
    let frame = Frame::new()?;
    let screen = WinScreen {
        uia: &uia,
        frame: frame.hwnd,
        checks: RefCell::new(HashMap::new()),
        now: std::cell::Cell::new(0),
    };
    let mut stop_key = false;
    let mut shown: Option<Draw> = None;
    loop {
        let mut msg = MSG::default();
        while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
            if msg.message == WM_HOTKEY && msg.wParam.0 == STOP_KEY as usize {
                guides.with_running(|g| g.stop_key());
            }
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        let now = guides.now();
        screen.now.set(now);
        let ticked = guides.with_running(|g| g.tick(now, &screen));
        if ticked.is_some() {
            guides.record_tick(guides.now().saturating_sub(now));
        }
        match ticked {
            None => {
                if shown.take().is_some() {
                    let _ = ShowWindow(frame.hwnd, SW_HIDE);
                }
                if stop_key {
                    let _ = UnregisterHotKey(Some(frame.hwnd), STOP_KEY);
                    stop_key = false;
                }
                screen.checks.borrow_mut().clear();
            }
            Some(tick) => {
                if !stop_key {
                    // held only while a guide runs; when another program holds it the guide
                    // still runs and can be stopped from the card or by voice
                    stop_key = RegisterHotKey(
                        Some(frame.hwnd),
                        STOP_KEY,
                        MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
                        u32::from(VK_ESCAPE.0),
                    )
                    .is_ok();
                }
                if let Some(l) = &tick.launch {
                    if !open(l) {
                        guides.with_running(|g| g.open_failed());
                    }
                }
                if shown.as_ref() != Some(&tick.draw) {
                    frame.show(&tick.draw);
                    shown = Some(tick.draw);
                }
            }
        }
        // idle: a started guide waits at most this long for its first tick
        let wait = if shown.is_some() || stop_key {
            TICK_MS
        } else {
            IDLE_MS
        };
        let _ = MsgWaitForMultipleObjects(None, false, wait, QS_ALLINPUT);
    }
}

// ---- opening a place ------------------------------------------------------------------------

/// Opens a place; false when it could not be opened (or a path is no plain local file).
unsafe fn open(l: &Launch) -> bool {
    match l {
        Launch::Uri(uri) => {
            // only ever `ms-settings:<page of the list>` (guide::launch builds it)
            if !uri.starts_with("ms-settings:") {
                return false;
            }
            let r = ShellExecuteW(
                None,
                w!("open"),
                &HSTRING::from(uri.as_str()),
                PCWSTR::null(),
                PCWSTR::null(),
                SW_SHOWNORMAL,
            );
            r.0 as isize > 32
        }
        Launch::ExplorerSelect(path) => {
            if !guide::local_path_ok(path) || !local_file(path) {
                return false;
            }
            let mut dir = [0u16; 260];
            let n = GetWindowsDirectoryW(Some(&mut dir)) as usize;
            if n == 0 || n >= dir.len() {
                return false;
            }
            let app = format!("{}\\explorer.exe", String::from_utf16_lossy(&dir[..n]));
            let mut cmd: Vec<u16> = guide::explorer_args(path)
                .encode_utf16()
                .chain(Some(0))
                .collect();
            let si = STARTUPINFOW {
                cb: std::mem::size_of::<STARTUPINFOW>() as u32,
                ..Default::default()
            };
            let mut pi = PROCESS_INFORMATION::default();
            let ok = CreateProcessW(
                &HSTRING::from(app),
                Some(PWSTR(cmd.as_mut_ptr())),
                None,
                None,
                false,
                PROCESS_CREATION_FLAGS(0),
                None,
                PCWSTR::null(),
                &si,
                &mut pi,
            )
            .is_ok();
            if ok {
                let _ = CloseHandle(pi.hProcess);
                let _ = CloseHandle(pi.hThread);
            }
            ok
        }
    }
}

/// The path is on a local fixed drive, exists, and no part of it is a link or junction (one could
/// lead to a server, and Explorer would hand it the person's NTLM hash).
unsafe fn local_file(path: &str) -> bool {
    if GetDriveTypeW(&HSTRING::from(&path[..3])) != DRIVE_FIXED {
        return false;
    }
    let mut prefix = path[..2].to_string();
    for seg in path[3..].split('\\').filter(|s| !s.is_empty()) {
        prefix.push('\\');
        prefix.push_str(seg);
        let a = GetFileAttributesW(&HSTRING::from(prefix.as_str()));
        if a == INVALID_FILE_ATTRIBUTES || a & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return false;
        }
    }
    true
}

// ---- reading the screen ---------------------------------------------------------------------

struct WinScreen<'a> {
    uia: &'a Uia,
    frame: HWND,
    /// the second check per window handle, with the time it was made
    checks: RefCell<HashMap<String, (u64, String)>>,
    now: std::cell::Cell<u64>,
}

impl WinScreen<'_> {
    /// Fills in the second check for private windows where the rules want it (kept a while: the
    /// walk through a browser's controls is too slow for every tick).
    fn checked(&self, mut w: Window) -> Window {
        if self.uia.rules.needs_private_check(&w.process, &w.class)
            && !self.uia.rules.unverified_browser(&w.process)
        {
            let now = self.now.get();
            let mut checks = self.checks.borrow_mut();
            let fresh = checks
                .get(&w.handle)
                .filter(|(at, _)| now.saturating_sub(*at) < CHECK_MS)
                .map(|(_, c)| c.clone());
            w.private_check = match fresh {
                Some(c) => c,
                None => {
                    let c = self.uia.private_check(&w.handle);
                    // not decided yet: asked again on the next tick (that costs no walk)
                    if c != EARLY {
                        checks.insert(w.handle.clone(), (now, c.clone()));
                    }
                    c
                }
            };
        }
        w
    }
}

unsafe fn text(r: windows::core::Result<windows::core::BSTR>) -> String {
    r.map(|s| String::from_utf16_lossy(&s)).unwrap_or_default()
}

unsafe fn part_matches(e: &IUIAutomationElement, control: &str, name: &str) -> bool {
    control_type(e.CurrentControlType().map(|c| c.0).unwrap_or(0)) == control
        && text(e.CurrentName()) == name
}

/// A wrapper level that does not count toward a path's depth: a pane or group without a name.
unsafe fn wrapper(e: &IUIAutomationElement) -> bool {
    matches!(
        control_type(e.CurrentControlType().map(|c| c.0).unwrap_or(0)),
        "Pane" | "Group"
    ) && text(e.CurrentName()).is_empty()
}

/// The children of an element in the control view.
unsafe fn children(
    walker: &IUIAutomationTreeWalker,
    e: &IUIAutomationElement,
) -> Vec<IUIAutomationElement> {
    let mut out = Vec::new();
    let mut child = walker.GetFirstChildElement(e).ok();
    while let Some(c) = child {
        let next = walker.GetNextSiblingElement(&c).ok();
        out.push(c);
        child = next;
    }
    out
}

/// The nearest element below `top` (`guide::search_below`) with this control type and name; for
/// the path's last part one with this control type and automation id counts too when none has the
/// name (a count in it changed, another language). Entries of a path need not be direct children:
/// wrapper panes without a name come and go between versions of an app. Returns the depth it was
/// found at, which the path's later parts cannot use any more.
unsafe fn below(
    walker: &IUIAutomationTreeWalker,
    top: &IUIAutomationElement,
    depth: usize,
    control: &str,
    name: &str,
    automation_id: Option<&str>,
) -> Option<(IUIAutomationElement, usize)> {
    guide::search_below(
        top,
        depth,
        MAX_BELOW,
        |e| children(walker, e),
        |e| usize::from(!wrapper(e)),
        |e| part_matches(e, control, name),
        |e| {
            automation_id.is_some_and(|id| {
                text(e.CurrentAutomationId()) == id
                    && control_type(e.CurrentControlType().map(|x| x.0).unwrap_or(0)) == control
            })
        },
    )
}

/// UI Automation's runtime id of an element as text ("" when it has none).
unsafe fn runtime_key(e: &IUIAutomationElement) -> String {
    let Ok(sa) = e.GetRuntimeId() else {
        return String::new();
    };
    if sa.is_null() {
        return String::new();
    }
    let a = &*sa;
    // `from_raw_parts` needs a non-null pointer even for no elements
    let key = if a.cDims == 1 && a.cbElements == 4 && !a.pvData.is_null() {
        std::slice::from_raw_parts(a.pvData as *const i32, a.rgsabound[0].cElements as usize)
            .iter()
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(".")
    } else {
        String::new()
    };
    let _ = SafeArrayDestroy(sa);
    key
}

impl Screen for WinScreen<'_> {
    fn window(&self, w: &WindowRef) -> Option<Window> {
        let all = self.uia.windows().ok()?;
        let found = all
            .into_iter()
            .find(|x| x.process.eq_ignore_ascii_case(&w.process) && x.class == w.class)?;
        Some(self.checked(found))
    }

    fn find(&self, window: &Window, t: &Target, rules: &Rules) -> Option<Seen> {
        let hwnd = parse_handle(&window.handle)?;
        unsafe {
            let auto = &self.uia.automation;
            let walker = auto.ControlViewWalker().ok()?;
            let root = auto.ElementFromHandle(hwnd).ok()?;
            let current = guide::walk_path(root, t.path.len(), |e, i, left| {
                let part = &t.path[i];
                let id = if i + 1 == t.path.len() {
                    t.automation_id.as_deref()
                } else {
                    None
                };
                below(&walker, e, left, &part.control_type, &part.name, id)
            })?;
            // an element of a program the rules withhold (a window can host another's elements)
            // (an element whose program cannot be named, an elevated one, counts as withheld),
            // and never a password field (D131)
            let pid = current.CurrentProcessId().ok()? as u32;
            let program = process_name(pid);
            if program.is_empty() || rules.guide_refusal(&program).is_some() {
                return None;
            }
            if current
                .CurrentIsPassword()
                .map(|b| b.as_bool())
                .unwrap_or(true)
            {
                return None;
            }
            let r = current.CurrentBoundingRectangle().ok()?;
            let mut cloaked = 0u32;
            let _ =
                DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, &mut cloaked as *mut u32 as *mut _, 4);
            Some(Seen {
                bounds: Bounds {
                    x: r.left,
                    y: r.top,
                    w: r.right - r.left,
                    h: r.bottom - r.top,
                },
                visible: !IsIconic(hwnd).as_bool() && cloaked == 0,
                offscreen: current
                    .CurrentIsOffscreen()
                    .map(|b| b.as_bool())
                    .unwrap_or(false),
                toggled: current
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .ok()
                    .and_then(|p| p.CurrentToggleState().ok())
                    .map(|s| s == ToggleState_On),
                selected: current
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(
                        UIA_SelectionItemPatternId,
                    )
                    .ok()
                    .and_then(|p| p.CurrentIsSelected().ok())
                    .is_some_and(|b| b.as_bool()),
                expanded: current
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(
                        UIA_ExpandCollapsePatternId,
                    )
                    .ok()
                    .and_then(|p| p.CurrentExpandCollapseState().ok())
                    .is_some_and(|s| s == ExpandCollapseState_Expanded),
                focused: current
                    .CurrentHasKeyboardFocus()
                    .map(|b| b.as_bool())
                    .unwrap_or(false),
                key: runtime_key(&current),
            })
        }
    }

    fn windows_over(&self, area: &Bounds) -> Vec<Window> {
        // every window shown (owned, untitled and tool windows too, not only what `windows`
        // lists), front first; a program that cannot be named (an elevated one) comes with an
        // empty process, which the rules withhold
        let Ok(all) = (unsafe { stacked(self.frame) }) else {
            // nothing known: say there is a window nobody may draw over
            return vec![Window::default()];
        };
        all.into_iter()
            .filter(|w| guide::meets(&w.bounds, area))
            .map(|w| self.checked(w))
            .collect()
    }

    fn foreground(&self) -> Option<Window> {
        unsafe {
            let top = GetAncestor(GetForegroundWindow(), GA_ROOT);
            if top.is_invalid() {
                return None;
            }
            // an elevated program or the secure desktop cannot be named: no frame then
            let w = describe(top)?;
            Some(self.checked(w))
        }
    }

    fn covered(&self, window: &Window, x: i32, y: i32) -> bool {
        let Some(hwnd) = parse_handle(&window.handle) else {
            return true;
        };
        unsafe {
            let at = GetAncestor(WindowFromPoint(POINT { x, y }), GA_ROOT);
            at != hwnd && at != self.frame
        }
    }
}

// ---- the frame ------------------------------------------------------------------------------

struct Frame {
    hwnd: HWND,
}

unsafe extern "system" fn frame_proc(hwnd: HWND, msg: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    DefWindowProcW(hwnd, msg, w, l)
}

/// Topcoat's accent for the frame (an orange that reads on light and dark), and the caption's
/// background and text. None is black: black pixels stay transparent (see `opaque`).
const ACCENT: COLORREF = COLORREF(0x0000_8CFF); // 0x00BBGGRR: RGB(255, 140, 0)
const CAPTION: COLORREF = COLORREF(0x0020_2020);
const CAPTION_TEXT: COLORREF = COLORREF(0x00FF_FFFF);

impl Frame {
    unsafe fn new() -> Result<Frame, String> {
        let instance = GetModuleHandleW(PCWSTR::null()).map_err(|e| format!("module: {e}"))?;
        let class = w!("TopcoatGuideFrame");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(frame_proc),
            hInstance: instance.into(),
            lpszClassName: class,
            ..Default::default()
        };
        RegisterClassW(&wc);
        // takes no clicks (transparent), no focus (no activate), no taskbar entry (tool window)
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            class,
            w!("Topcoat guide"),
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            Some(instance.into()),
            None,
        )
        .map_err(|e| format!("frame window: {e}"))?;
        // not in screenshots, also not in the pixel fallback's (#323)
        let _ = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
        Ok(Frame { hwnd })
    }

    unsafe fn show(&self, draw: &Draw) {
        let Draw::Frame { bounds, say, down } = draw else {
            let _ = ShowWindow(self.hwnd, SW_HIDE);
            return;
        };
        let target = RECT {
            left: bounds.x,
            top: bounds.y,
            right: bounds.x + bounds.w,
            bottom: bounds.y + bounds.h,
        };
        let monitor = MonitorFromRect(&target, MONITOR_DEFAULTTONEAREST);
        let (mut dx, mut dy) = (96u32, 96u32);
        let _ = GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut dx, &mut dy);
        let scale = f64::from(dx.max(96)) / 96.0;
        let px = |v: f64| (v * scale).round() as i32;
        let (border, pad) = (px(3.0).max(2), px(4.0));
        let outer = RECT {
            left: target.left - pad - border,
            top: target.top - pad - border,
            right: target.right + pad + border,
            bottom: target.bottom + pad + border,
        };
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        let _ = GetMonitorInfoW(monitor, &mut info);
        let work = info.rcWork;

        let line: Vec<u16> = format!(
            "{}Topcoat \u{203a} {say}",
            if *down { "\u{2193} " } else { "" }
        )
        .encode_utf16()
        .collect();
        let dc = CreateCompatibleDC(None);
        let font = CreateFontW(
            px(16.0),
            0,
            0,
            0,
            FW_SEMIBOLD.0 as i32,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            OUT_DEFAULT_PRECIS,
            CLIP_DEFAULT_PRECIS,
            CLEARTYPE_QUALITY,
            0,
            w!("Segoe UI"),
        );
        let old_font = SelectObject(dc, HGDIOBJ(font.0));
        let mut ext = SIZE::default();
        let _ = GetTextExtentPoint32W(dc, &line, &mut ext);
        let cap_h = ext.cy + 2 * px(6.0);
        let cap_w = (ext.cx + 2 * px(10.0)).min(px(640.0));
        // the line sits under the frame, or over it when the screen ends below
        let below = outer.bottom + cap_h <= work.bottom;
        let cap = RECT {
            left: outer.left,
            top: if below {
                outer.bottom
            } else {
                outer.top - cap_h
            },
            right: outer.left + cap_w,
            bottom: if below {
                outer.bottom + cap_h
            } else {
                outer.top
            },
        };
        let all = RECT {
            left: outer.left.min(cap.left),
            top: outer.top.min(cap.top),
            right: outer.right.max(cap.right),
            bottom: outer.bottom.max(cap.bottom),
        };
        let (w, h) = (all.right - all.left, all.bottom - all.top);
        if w <= 0 || h <= 0 || w > 16384 || h > 16384 {
            SelectObject(dc, old_font);
            let _ = DeleteObject(HGDIOBJ(font.0));
            let _ = DeleteDC(dc);
            let _ = ShowWindow(self.hwnd, SW_HIDE);
            return;
        }
        let shift = |r: &RECT| RECT {
            left: r.left - all.left,
            top: r.top - all.top,
            right: r.right - all.left,
            bottom: r.bottom - all.top,
        };
        let bmi = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: -h, // top-down
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
        let Ok(bitmap) = CreateDIBSection(Some(dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0)
        else {
            SelectObject(dc, old_font);
            let _ = DeleteObject(HGDIOBJ(font.0));
            let _ = DeleteDC(dc);
            return;
        };
        let old_bitmap = SelectObject(dc, HGDIOBJ(bitmap.0));
        let accent = CreateSolidBrush(ACCENT);
        let o = shift(&outer);
        for r in [
            RECT {
                bottom: o.top + border,
                ..o
            },
            RECT {
                top: o.bottom - border,
                ..o
            },
            RECT {
                right: o.left + border,
                ..o
            },
            RECT {
                left: o.right - border,
                ..o
            },
        ] {
            FillRect(dc, &r, HBRUSH(accent.0));
        }
        let back = CreateSolidBrush(CAPTION);
        let c = shift(&cap);
        FillRect(dc, &c, HBRUSH(back.0));
        // the accent stripe at the line's start marks it as Topcoat's, not a Windows dialog
        FillRect(
            dc,
            &RECT {
                right: c.left + border,
                ..c
            },
            HBRUSH(accent.0),
        );
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, CAPTION_TEXT);
        let _ = TextOutW(dc, c.left + px(10.0), c.top + px(6.0), &line);
        opaque(bits as *mut u32, (w * h) as usize);
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        let _ = UpdateLayeredWindow(
            self.hwnd,
            None::<HDC>,
            Some(&POINT {
                x: all.left,
                y: all.top,
            }),
            Some(&SIZE { cx: w, cy: h }),
            Some(dc),
            Some(&POINT { x: 0, y: 0 }),
            COLORREF(0),
            Some(&blend),
            ULW_ALPHA,
        );
        let _ = SetWindowPos(
            self.hwnd,
            Some(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW,
        );
        SelectObject(dc, old_bitmap);
        SelectObject(dc, old_font);
        let _ = DeleteObject(HGDIOBJ(accent.0));
        let _ = DeleteObject(HGDIOBJ(back.0));
        let _ = DeleteObject(HGDIOBJ(bitmap.0));
        let _ = DeleteObject(HGDIOBJ(font.0));
        let _ = DeleteDC(dc);
    }
}

/// GDI leaves alpha at 0 where it draws: every pixel it touched (none of the colours is black)
/// becomes opaque, the rest stays fully transparent (premultiplied: colour 0, alpha 0).
unsafe fn opaque(bits: *mut u32, n: usize) {
    let px = std::slice::from_raw_parts_mut(bits, n);
    for p in px.iter_mut() {
        if *p != 0 {
            *p |= 0xFF00_0000;
        }
    }
}

// ---- spike (e): one guide from a file, without the node -------------------------------------

/// `topcoat-desktop-helper --try-guide <plan.json>`: runs one guide on this desktop, as the
/// person who starts it, and writes what happens to `<plan.json>.log.jsonl` (every event with its
/// time, and the ticks' timing). For the spike on a real Windows PC (#318); the node is not
/// involved and nothing is sent anywhere. The stop key ends it as well.
pub fn try_guide(path: &str) -> Result<(), String> {
    use std::io::Write;
    let raw = std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
    let value: serde_json::Value =
        serde_json::from_str(&raw).map_err(|e| format!("{path}: not JSON: {e}"))?;
    let plan = guide::check(&value, &Rules::new(&[]))
        .map_err(|r| format!("{path}: refused: {} (step {:?})", r.code, r.step))?;
    let log_path = format!("{path}.log.jsonl");
    let mut log = std::fs::File::create(&log_path).map_err(|e| format!("{log_path}: {e}"))?;
    let guides = Arc::new(Guides::new("try".into()));
    let id = guides.start(plan, Rules::new(&[]))?;
    spawn(guides.clone());
    let mut after = 0u64;
    let mut last_stats = 0u64;
    loop {
        std::thread::sleep(std::time::Duration::from_millis(250));
        let now = guides.now();
        let Some((events, ended)) = guides.status(&id, after) else {
            return Err("the guide is gone".into());
        };
        for e in &events {
            after = e.n;
            let line = serde_json::json!({"t_ms": now, "event": e});
            let _ = writeln!(log, "{line}");
        }
        if ended || now.saturating_sub(last_stats) >= 5000 {
            last_stats = now;
            let (n, mean, max) = guides.tick_stats();
            let line = serde_json::json!({"t_ms": now, "ticks": n, "tick_mean_ms": mean, "tick_max_ms": max});
            let _ = writeln!(log, "{line}");
        }
        if ended {
            return Ok(());
        }
    }
}
