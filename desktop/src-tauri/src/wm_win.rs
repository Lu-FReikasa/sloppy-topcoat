//! The Windows side of the window manager (#320): `SetWinEventHook` on a thread of its own feeds
//! the tracker of `wm.rs`, and Alt+Shift+arrow brings the chosen window forward.
//!
//! UNVERIFIED on real hardware: written and type-checked for the Windows target without a Windows
//! machine. In particular: that the hook's events arrive for every top-level window (out of
//! context, our own windows included), that `DWMWA_EXTENDED_FRAME_BOUNDS` on a per-monitor-v2
//! thread gives physical pixels on screens of different DPI, the elevation and full-screen tests,
//! the path of the foreground process for the screenshot-tool check (#843),
//! and that `SetForegroundWindow` is allowed right after Topcoat's own hotkey (documented
//! behaviour; spike b was skipped by the maintainer's choice).

use std::sync::{Mutex, OnceLock};

use windows::core::PWSTR;
use windows::Win32::Foundation::{CloseHandle, HANDLE, HWND, LPARAM, RECT};
use windows::Win32::Graphics::Dwm::{
    DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS,
};
use windows::Win32::Graphics::Gdi::{
    GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST,
};
use windows::Win32::Security::{GetTokenInformation, TokenElevation, TOKEN_ELEVATION, TOKEN_QUERY};
use windows::Win32::System::Threading::{
    OpenProcess, OpenProcessToken, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
    PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::UI::Accessibility::{SetWinEventHook, HWINEVENTHOOK};
use windows::Win32::UI::HiDpi::{
    SetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
};
use windows::Win32::UI::WindowsAndMessaging::{
    DispatchMessageW, EnumWindows, GetAncestor, GetForegroundWindow, GetMessageW, GetShellWindow,
    GetWindow, GetWindowLongW, GetWindowTextLengthW, GetWindowThreadProcessId, IsIconic,
    IsWindowVisible, SetForegroundWindow, TranslateMessage, EVENT_OBJECT_CLOAKED,
    EVENT_OBJECT_DESTROY, EVENT_OBJECT_HIDE, EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_UNCLOAKED,
    EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_MINIMIZEEND, EVENT_SYSTEM_MINIMIZESTART,
    EVENT_SYSTEM_MOVESIZEEND, GA_ROOT, GA_ROOTOWNER, GWL_EXSTYLE, GWL_STYLE, GW_OWNER, MSG,
    OBJID_WINDOW, WINEVENT_OUTOFCONTEXT, WS_CAPTION, WS_EX_TOOLWINDOW,
};

use crate::wm::{Event, Rect, Step, Tracker, Win};

fn tracker() -> &'static Mutex<Tracker> {
    static T: OnceLock<Mutex<Tracker>> = OnceLock::new();
    T.get_or_init(|| Mutex::new(Tracker::default()))
}

/// Starts the hook thread: it reads every top-level window once, then follows the events.
pub fn start() {
    std::thread::spawn(|| unsafe {
        // physical pixels on every screen, like the client's own windows
        let _ = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let mut all: Vec<HWND> = Vec::new();
        let _ = EnumWindows(Some(collect), LPARAM(&mut all as *mut _ as isize));
        let wins: Vec<Win> = all.into_iter().map(|h| read(h)).collect();
        let front = GetForegroundWindow();
        tracker()
            .lock()
            .unwrap()
            .reset(wins, (!front.is_invalid()).then_some(front.0 as isize));
        for (min, max) in [
            (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND),
            (EVENT_SYSTEM_MOVESIZEEND, EVENT_SYSTEM_MOVESIZEEND),
            (EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND),
            (EVENT_OBJECT_DESTROY, EVENT_OBJECT_HIDE),
            (EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE),
            (EVENT_OBJECT_CLOAKED, EVENT_OBJECT_UNCLOAKED),
        ] {
            let hook = SetWinEventHook(min, max, None, Some(on_event), 0, 0, WINEVENT_OUTOFCONTEXT);
            if hook.is_invalid() {
                eprintln!("the window hook {min:#x} could not be set");
            }
        }
        // out-of-context hooks are delivered through this thread's message queue
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    });
}

unsafe extern "system" fn collect(hwnd: HWND, lparam: LPARAM) -> windows::core::BOOL {
    (*(lparam.0 as *mut Vec<HWND>)).push(hwnd);
    windows::core::BOOL(1)
}

unsafe extern "system" fn on_event(
    _hook: HWINEVENTHOOK,
    event: u32,
    hwnd: HWND,
    object: i32,
    child: i32,
    _thread: u32,
    _time: u32,
) {
    // only whole top-level windows, not their parts (a caret, a scroll bar)
    if hwnd.is_invalid() || object != OBJID_WINDOW.0 || child != 0 {
        return;
    }
    let ev = match event {
        EVENT_OBJECT_DESTROY => Event::Gone(hwnd.0 as isize),
        _ if GetAncestor(hwnd, GA_ROOT) != hwnd => return,
        EVENT_OBJECT_HIDE => Event::Gone(hwnd.0 as isize),
        EVENT_SYSTEM_FOREGROUND => Event::Foreground(read(hwnd)),
        _ => {
            let w = read(hwnd);
            if event == EVENT_OBJECT_LOCATIONCHANGE || event == EVENT_SYSTEM_MOVESIZEEND {
                // an arranged layout puts back a window another tool moved (#321)
                crate::arrange_win::on_moved(w.hwnd, w.rect);
            }
            Event::Changed(w)
        }
    };
    if let Ok(mut t) = tracker().lock() {
        t.apply(ev);
    }
}

/// One window's state as the tracker needs it.
pub(crate) unsafe fn read(hwnd: HWND) -> Win {
    let mut r = RECT::default();
    let _ = DwmGetWindowAttribute(
        hwnd,
        DWMWA_EXTENDED_FRAME_BOUNDS,
        &mut r as *mut RECT as *mut _,
        std::mem::size_of::<RECT>() as u32,
    );
    let mut cloaked = 0u32;
    let _ = DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, &mut cloaked as *mut u32 as *mut _, 4);
    let owned = GetWindow(hwnd, GW_OWNER)
        .map(|o| !o.is_invalid())
        .unwrap_or(false);
    let tool = (GetWindowLongW(hwnd, GWL_EXSTYLE) as u32) & WS_EX_TOOLWINDOW.0 != 0;
    let framed = (GetWindowLongW(hwnd, GWL_STYLE) as u32) & WS_CAPTION.0 == WS_CAPTION.0;
    let rect = Rect {
        x: r.left,
        y: r.top,
        w: r.right - r.left,
        h: r.bottom - r.top,
    };
    Win {
        hwnd: hwnd.0 as isize,
        rect,
        visible: IsWindowVisible(hwnd).as_bool(),
        minimized: IsIconic(hwnd).as_bool(),
        // only whether it has a title, never the title (private windows); the desktop's own
        // window ("Program Manager") covers the screen and is no program
        not_app: owned || tool || GetWindowTextLengthW(hwnd) == 0 || hwnd == GetShellWindow(),
        cloaked: cloaked != 0,
        elevated: elevated(hwnd),
        fullscreen: !framed && covers_monitor(hwnd, &r),
    }
}

unsafe fn covers_monitor(hwnd: HWND, r: &RECT) -> bool {
    let m = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
    let mut info = MONITORINFO {
        cbSize: std::mem::size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    GetMonitorInfoW(m, &mut info).as_bool() && info.rcMonitor == *r
}

/// True when the window's process runs elevated or cannot be asked (an elevated process refuses
/// the token query of an unelevated one).
unsafe fn elevated(hwnd: HWND) -> bool {
    let mut pid = 0u32;
    GetWindowThreadProcessId(hwnd, Some(&mut pid));
    let Ok(p) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
        return true;
    };
    let mut token = HANDLE::default();
    let opened = OpenProcessToken(p, TOKEN_QUERY, &mut token).is_ok();
    let _ = CloseHandle(p);
    if !opened {
        return true;
    }
    let mut e = TOKEN_ELEVATION::default();
    let mut len = 0u32;
    let ok = GetTokenInformation(
        token,
        TokenElevation,
        Some(&mut e as *mut TOKEN_ELEVATION as *mut _),
        std::mem::size_of::<TOKEN_ELEVATION>() as u32,
        &mut len,
    )
    .is_ok();
    let _ = CloseHandle(token);
    !ok || e.TokenIsElevated != 0
}

/// The executable of the window in front (its full path), or None when there is none or its
/// process cannot be asked (an elevated one). Only the path is read, never a title (#843: is a
/// screenshot tool in front?).
pub fn foreground_exe() -> Option<String> {
    unsafe {
        let front = GetForegroundWindow();
        if front.is_invalid() {
            return None;
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(front, Some(&mut pid));
        if pid == 0 {
            return None;
        }
        let p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut buf = [0u16; 1024];
        let mut len = buf.len() as u32;
        let ok =
            QueryFullProcessImageNameW(p, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len)
                .is_ok();
        let _ = CloseHandle(p);
        ok.then(|| String::from_utf16_lossy(&buf[..len as usize]))
    }
}

/// The window in front and the end of its parent and owner chain (a dialog leads back to the
/// window that opened it), or None when there is none. Only the handles are read.
pub fn foreground_and_owner() -> Option<(isize, isize)> {
    unsafe {
        let front = GetForegroundWindow();
        if front.is_invalid() {
            return None;
        }
        let root = GetAncestor(front, GA_ROOTOWNER);
        Some((front.0 as isize, root.0 as isize))
    }
}

/// The centre of the window in front (physical pixels of the virtual screen), or None when there is
/// none. Only its frame is read (does a program on a screen without overlay have the focus?).
pub fn foreground_centre() -> Option<(f64, f64)> {
    unsafe {
        let front = GetForegroundWindow();
        if front.is_invalid() {
            return None;
        }
        let mut r = RECT::default();
        DwmGetWindowAttribute(
            front,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            &mut r as *mut RECT as *mut _,
            std::mem::size_of::<RECT>() as u32,
        )
        .ok()?;
        Some((
            (r.left as f64 + r.right as f64) / 2.0,
            (r.top as f64 + r.bottom as f64) / 2.0,
        ))
    }
}

/// Alt+Shift+arrow: decide on the tracked windows, then bring the window forward. Called from the
/// hotkey's own handler, so Windows lets this process set the foreground window. Returns what to
/// say when a window is left alone.
/// Brings a window forward (the arranger, after its key).
pub(crate) fn bring_forward(hwnd: isize) {
    unsafe {
        let _ = SetForegroundWindow(HWND(hwnd as *mut _));
    }
}

pub fn step(dir: crate::wm::Dir) -> Option<&'static str> {
    let step = tracker().lock().ok()?.step(dir);
    match step {
        Step::Focus(h) => unsafe {
            let hwnd = HWND(h as *mut _);
            if !SetForegroundWindow(hwnd).as_bool() {
                eprintln!("the window could not be brought forward");
                // said in the tray: Windows refused the focus change (its foreground rule)
                return Some("Windows did not let Topcoat bring the next window forward.");
            }
            None
        },
        Step::Edge => None,
        Step::Skipped(s) => Some(s.say()),
    }
}
