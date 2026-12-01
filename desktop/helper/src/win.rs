//! The Windows side: the named pipe and UI Automation.
//!
//! UNVERIFIED on real hardware: everything in this file was written and type-checked
//! (`cargo check --target x86_64-pc-windows-gnu`) without a Windows machine. In particular: that the
//! service's SID may open the pipe with this ACL, that the window filter matches what Alt+Tab
//! shows, and that UI Automation answers from this helper's process for every focused element.

use std::io::{BufReader, Read, Write};

use windows::core::{BOOL, PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    CloseHandle, LocalFree, ERROR_PIPE_CONNECTED, HANDLE, HLOCAL, HWND, LPARAM, RECT,
};
use windows::Win32::Graphics::Dwm::{
    DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS,
};
use windows::Win32::Graphics::Gdi::{
    EnumDisplayMonitors, MonitorFromWindow, HDC, HMONITOR, MONITOR_DEFAULTTONEAREST,
};
use windows::Win32::Security::Authorization::{
    ConvertStringSecurityDescriptorToSecurityDescriptorW, SDDL_REVISION_1,
};
use windows::Win32::Security::{
    GetTokenInformation, TokenElevation, PSECURITY_DESCRIPTOR, SECURITY_ATTRIBUTES,
    TOKEN_ELEVATION, TOKEN_QUERY,
};
use windows::Win32::Storage::FileSystem::{
    ReadFile, WriteFile, FILE_FLAG_FIRST_PIPE_INSTANCE, PIPE_ACCESS_DUPLEX,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
};
use windows::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, PIPE_READMODE_BYTE,
    PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_WAIT,
};
use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows::Win32::System::Threading::{
    GetCurrentProcessId, OpenProcess, OpenProcessToken, QueryFullProcessImageNameW,
    PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::UI::Accessibility::{CUIAutomation, IUIAutomation, IUIAutomationElement};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GetForegroundWindow, GetWindow, GetWindowLongW, GetWindowTextLengthW,
    GetWindowTextW, GetWindowThreadProcessId, IsWindowVisible, GWL_EXSTYLE, GW_OWNER,
    WS_EX_TOOLWINDOW,
};

use crate::protocol::{serve, Bounds, Desktop, Element, Window};

/// The most parents walked from the focused element to the root (D131: all of them are checked).
const MAX_WALK: usize = 512;

fn pipe_name(session: u32) -> String {
    format!(r"\\.\pipe\topcoat-node-desktop-{session}")
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// A pipe handle read and written synchronously.
struct Pipe(HANDLE);

impl Read for Pipe {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let mut n = 0u32;
        match unsafe { ReadFile(self.0, Some(buf), Some(&mut n), None) } {
            Ok(()) => Ok(n as usize),
            Err(_) => Ok(0), // a broken or disconnected pipe ends this client
        }
    }
}

impl Write for Pipe {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        let mut n = 0u32;
        unsafe { WriteFile(self.0, Some(buf), Some(&mut n), None) }
            .map_err(std::io::Error::other)?;
        Ok(n as usize)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// Serves the pipe of this session until the process is ended (logoff, the task ended).
pub fn run(service_sid: &str) -> Result<(), String> {
    let mut session = 0u32;
    unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut session) }
        .map_err(|e| format!("session: {e}"))?;
    // read and write for the service and nobody else (the same rule as the input helper's pipe)
    let sddl = wide(&format!("D:P(A;;GRGW;;;{service_sid})"));
    let mut sd = PSECURITY_DESCRIPTOR::default();
    unsafe {
        ConvertStringSecurityDescriptorToSecurityDescriptorW(
            PCWSTR(sddl.as_ptr()),
            SDDL_REVISION_1,
            &mut sd,
            None,
        )
    }
    .map_err(|e| format!("pipe ACL: {e}"))?;
    let sa = SECURITY_ATTRIBUTES {
        nLength: std::mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
        lpSecurityDescriptor: sd.0,
        bInheritHandle: BOOL(0),
    };
    let name = wide(&pipe_name(session));
    // one instance only: a second helper of the session is refused
    let pipe = unsafe {
        CreateNamedPipeW(
            PCWSTR(name.as_ptr()),
            PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
            1,
            64 << 10,
            4 << 10,
            0,
            Some(&sa),
        )
    };
    unsafe {
        let _ = LocalFree(Some(HLOCAL(sd.0)));
    }
    if pipe.is_invalid() {
        return Err(format!(
            "create {}: {}",
            pipe_name(session),
            windows::core::Error::from_thread()
        ));
    }
    unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }
        .ok()
        .map_err(|e| format!("COM: {e}"))?;
    let desktop = Uia::new()?;
    loop {
        if let Err(e) = unsafe { ConnectNamedPipe(pipe, None) } {
            if e.code() != ERROR_PIPE_CONNECTED.to_hresult() {
                std::thread::sleep(std::time::Duration::from_secs(1));
                continue;
            }
        }
        let mut reader = BufReader::new(Pipe(pipe));
        let mut writer = Pipe(pipe);
        let _ = serve(&mut reader, &mut writer, &desktop);
        unsafe {
            let _ = DisconnectNamedPipe(pipe);
        }
    }
}

struct Uia {
    automation: IUIAutomation,
}

impl Uia {
    fn new() -> Result<Uia, String> {
        let automation: IUIAutomation =
            unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }
                .map_err(|e| format!("UI Automation: {e}"))?;
        Ok(Uia { automation })
    }
}

/// The image name of a process (`notepad.exe`), or "" when it cannot be read or the process runs
/// elevated (D131: elevated windows are never read); a window or element without one is withheld
/// by the rules.
fn process_name(pid: u32) -> String {
    unsafe {
        let Ok(h) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
            return String::new();
        };
        let name = if elevated_or_unknown(h) {
            String::new()
        } else {
            image_name(h)
        };
        let _ = CloseHandle(h);
        name
    }
}

/// True when the process's token is elevated, or when it cannot be asked (an elevated process
/// usually refuses a token query from this unelevated helper): both are withheld.
unsafe fn elevated_or_unknown(process: HANDLE) -> bool {
    let mut token = HANDLE::default();
    if OpenProcessToken(process, TOKEN_QUERY, &mut token).is_err() {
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

unsafe fn image_name(h: HANDLE) -> String {
    let mut buf = [0u16; 1024];
    let mut len = buf.len() as u32;
    if QueryFullProcessImageNameW(h, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len).is_err()
    {
        return String::new();
    }
    let path = String::from_utf16_lossy(&buf[..len as usize]);
    path.rsplit('\\').next().unwrap_or("").to_string()
}

unsafe extern "system" fn collect_window(hwnd: HWND, lparam: LPARAM) -> BOOL {
    let list = &mut *(lparam.0 as *mut Vec<HWND>);
    list.push(hwnd);
    BOOL(1)
}

unsafe extern "system" fn collect_monitor(
    m: HMONITOR,
    _: HDC,
    _: *mut RECT,
    lparam: LPARAM,
) -> BOOL {
    let list = &mut *(lparam.0 as *mut Vec<HMONITOR>);
    list.push(m);
    BOOL(1)
}

/// Roughly the Alt+Tab rule: visible, not cloaked (other virtual desktops, suspended apps), no
/// owner, not a tool window, with a title.
unsafe fn alt_tab(hwnd: HWND) -> bool {
    if !IsWindowVisible(hwnd).as_bool() || GetWindowTextLengthW(hwnd) == 0 {
        return false;
    }
    if GetWindow(hwnd, GW_OWNER)
        .map(|o| !o.is_invalid())
        .unwrap_or(false)
    {
        return false;
    }
    if (GetWindowLongW(hwnd, GWL_EXSTYLE) as u32) & WS_EX_TOOLWINDOW.0 != 0 {
        return false;
    }
    let mut cloaked = 0u32;
    let _ = DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, &mut cloaked as *mut u32 as *mut _, 4);
    cloaked == 0
}

impl Desktop for Uia {
    fn windows(&self) -> Result<Vec<Window>, String> {
        let mut handles: Vec<HWND> = Vec::new();
        let mut monitors: Vec<HMONITOR> = Vec::new();
        unsafe {
            EnumWindows(
                Some(collect_window),
                LPARAM(&mut handles as *mut _ as isize),
            )
            .map_err(|e| format!("EnumWindows: {e}"))?;
            let _ = EnumDisplayMonitors(
                None,
                None,
                Some(collect_monitor),
                LPARAM(&mut monitors as *mut _ as isize),
            );
        }
        let foreground = unsafe { GetForegroundWindow() };
        let mut out = Vec::new();
        for hwnd in handles {
            unsafe {
                if !alt_tab(hwnd) {
                    continue;
                }
                let mut buf = [0u16; 512];
                let n = GetWindowTextW(hwnd, &mut buf);
                let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
                let mut pid = 0u32;
                GetWindowThreadProcessId(hwnd, Some(&mut pid));
                let mut r = RECT::default();
                let _ = DwmGetWindowAttribute(
                    hwnd,
                    DWMWA_EXTENDED_FRAME_BOUNDS,
                    &mut r as *mut RECT as *mut _,
                    std::mem::size_of::<RECT>() as u32,
                );
                let m = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
                let monitor = monitors
                    .iter()
                    .position(|x| *x == m)
                    .map(|i| i as i32 + 1)
                    .unwrap_or(0);
                out.push(Window {
                    handle: format!("{:#x}", hwnd.0 as usize),
                    title,
                    process: process_name(pid),
                    pid,
                    bounds: Bounds {
                        x: r.left,
                        y: r.top,
                        w: r.right - r.left,
                        h: r.bottom - r.top,
                    },
                    monitor,
                    focused: hwnd == foreground,
                });
            }
        }
        Ok(out)
    }

    fn focus(&self) -> Result<Vec<Element>, String> {
        unsafe {
            let walker = self
                .automation
                .ControlViewWalker()
                .map_err(|e| format!("UI Automation: {e}"))?;
            let root = self
                .automation
                .GetRootElement()
                .map_err(|e| format!("UI Automation: {e}"))?;
            let mut current: IUIAutomationElement = self
                .automation
                .GetFocusedElement()
                .map_err(|e| format!("no focused element: {e}"))?;
            // The whole way up to the root is read, not only the MAX_CHAIN elements that are sent:
            // the rules must see the top-level window (a private browser window is known by its
            // title) also when the focused element sits deep inside a web page. A chain that does
            // not reach the root within MAX_WALK cannot be checked and is not answered.
            let mut chain = Vec::new();
            for _ in 0..MAX_WALK {
                if self
                    .automation
                    .CompareElements(&current, &root)
                    .map(|b| b.as_bool())
                    .unwrap_or(false)
                {
                    return Ok(chain);
                }
                chain.push(element(&current));
                match walker.GetParentElement(&current) {
                    Ok(parent) => current = parent,
                    // a parent that cannot be read leaves the window unchecked: no answer
                    Err(e) => return Err(format!("the focus chain breaks off: {e}")),
                }
            }
            Err("the focus chain is too deep to be checked".into())
        }
    }
}

/// One element's control type, name, automation id, class, program and password flag; never its
/// value.
unsafe fn element(e: &IUIAutomationElement) -> Element {
    let is_password = e.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true);
    Element {
        control_type: control_type(e.CurrentControlType().map(|c| c.0).unwrap_or(0)).to_string(),
        name: if is_password {
            String::new()
        } else {
            e.CurrentName().map(|s| s.to_string()).unwrap_or_default()
        },
        automation_id: e
            .CurrentAutomationId()
            .map(|s| s.to_string())
            .unwrap_or_default(),
        class: e
            .CurrentClassName()
            .map(|s| s.to_string())
            .unwrap_or_default(),
        process: e
            .CurrentProcessId()
            .map(|p| process_name(p as u32))
            .unwrap_or_default(),
        is_password,
    }
}

/// The UIA control type ids (UIA_*ControlTypeId) by name.
fn control_type(id: i32) -> &'static str {
    match id {
        50000 => "Button",
        50001 => "Calendar",
        50002 => "CheckBox",
        50003 => "ComboBox",
        50004 => "Edit",
        50005 => "Hyperlink",
        50006 => "Image",
        50007 => "ListItem",
        50008 => "List",
        50009 => "Menu",
        50010 => "MenuBar",
        50011 => "MenuItem",
        50012 => "ProgressBar",
        50013 => "RadioButton",
        50014 => "ScrollBar",
        50015 => "Slider",
        50016 => "Spinner",
        50017 => "StatusBar",
        50018 => "Tab",
        50019 => "TabItem",
        50020 => "Text",
        50021 => "ToolBar",
        50022 => "ToolTip",
        50023 => "Tree",
        50024 => "TreeItem",
        50025 => "Custom",
        50026 => "Group",
        50027 => "Thumb",
        50028 => "DataGrid",
        50029 => "DataItem",
        50030 => "Document",
        50031 => "SplitButton",
        50032 => "Window",
        50033 => "Pane",
        50034 => "Header",
        50035 => "HeaderItem",
        50036 => "Table",
        50037 => "TitleBar",
        50038 => "Separator",
        50039 => "SemanticZoom",
        50040 => "AppBar",
        _ => "Unknown",
    }
}
