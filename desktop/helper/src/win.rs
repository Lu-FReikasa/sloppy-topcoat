//! The Windows side: the named pipe and UI Automation.
//!
//! UNVERIFIED on real hardware: everything in this file was written and type-checked
//! (`cargo check --target x86_64-pc-windows-gnu`) without a Windows machine. In particular: that the
//! service's SID may open the pipe with this ACL, that the window filter matches what Alt+Tab
//! shows, and that UI Automation answers from this helper's process for every focused element.
//! The second check for private windows (#344) is UNVERIFIED as well: that Chrome, Edge and Brave
//! name their private-mode toolbar button with a title marker within the walk's bounds, that
//! Firefox gives a private window an AppUserModelID with `PrivateBrowsing` in it, and that
//! `NtQueryInformationProcess` gives this unelevated helper a browser's command line.
//! The tree of one window (#316) is UNVERIFIED as well: that one `BuildUpdatedCache` with a
//! subtree scope returns the whole control view in one round trip, that the render widget child
//! (`Chrome_RenderWidgetHostHWND`) of a Chromium window gives its page when the frame does not,
//! and that a store app's window (ApplicationFrameHost) names its app through its CoreWindow child.
//! The HKCU read for `windows.registry` (#317) is UNVERIFIED too.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::io::{BufReader, Read, Write};
use std::sync::Arc;
use std::time::Instant;

use windows::core::{w, BOOL, PCWSTR, PWSTR};
use windows::Wdk::System::Threading::{NtQueryInformationProcess, ProcessCommandLineInformation};
use windows::Win32::Foundation::{
    CloseHandle, LocalFree, ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND, ERROR_PIPE_CONNECTED,
    HANDLE, HLOCAL, HWND, LPARAM, PROPERTYKEY, RECT, UNICODE_STRING,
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
use windows::Win32::System::Com::StructuredStorage::{PropVariantClear, PropVariantToStringAlloc};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
};
use windows::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, PIPE_READMODE_BYTE,
    PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_WAIT,
};
use windows::Win32::System::Registry::{
    RegCloseKey, RegEnumKeyExW, RegEnumValueW, RegOpenKeyExW, RegQueryInfoKeyW, HKEY,
    HKEY_CURRENT_USER, KEY_READ, KEY_WOW64_64KEY, REG_BINARY, REG_DWORD, REG_EXPAND_SZ,
    REG_MULTI_SZ, REG_QWORD, REG_SZ, REG_VALUE_TYPE,
};
use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows::Win32::System::Threading::{
    GetCurrentProcessId, OpenProcess, OpenProcessToken, QueryFullProcessImageNameW,
    PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::UI::Accessibility::{
    AutomationElementMode_None, CUIAutomation, IUIAutomation, IUIAutomationElement,
    IUIAutomationTreeWalker, TreeScope_Subtree, UIA_AutomationIdPropertyId,
    UIA_ClassNamePropertyId, UIA_ControlTypePropertyId, UIA_IsPasswordPropertyId,
    UIA_NamePropertyId, UIA_ProcessIdPropertyId,
};
use windows::Win32::UI::Shell::PropertiesSystem::{IPropertyStore, SHGetPropertyStoreForWindow};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumChildWindows, EnumWindows, FindWindowExW, GetAncestor, GetClassNameW, GetForegroundWindow,
    GetWindow, GetWindowLongW, GetWindowRect, GetWindowTextLengthW, GetWindowTextW,
    GetWindowThreadProcessId, IsWindowVisible, GA_ROOT, GA_ROOTOWNER, GWL_EXSTYLE, GW_OWNER,
    WS_EX_TOOLWINDOW,
};

use crate::focus_read::{focus_chain, Focused};
use crate::guide::Guides;
use crate::private_walk::{has_marker, Control, FirstLooks, Unread};
use crate::protocol::{
    serve, Bounds, Desktop, Element, TreeNode, Window, CHROMIUM_CLASS, CLEAR, EARLY, PRIVATE,
    UNKNOWN,
};
use crate::registry::{RegKey, RegValue, MAX_SUBKEYS, MAX_VALUES};
use crate::rules::Rules;
use crate::tree_read::{window_tree, Cached};

/// The most parents walked from the focused element to the root (D131: all of them are checked).
const MAX_WALK: usize = 512;
/// The bounds of the walk through a browser window's own controls in the second check for
/// private windows: a window that is not looked at whole within them is not read.
const MAX_CONTROLS: usize = 1500;
const MAX_DEPTH: usize = 24;
/// The most elements of one window's tree that are read and checked (#316); a larger tree cannot
/// be checked whole and is not answered. The spike measured at most ~270 (VS Code).
const MAX_READ: usize = 5000;
/// How long a Chromium-based program gets to build its tree after the first request (the spike:
/// VS Code had it within ~5 s).
const SETTLE: std::time::Duration = std::time::Duration::from_secs(3);
/// UIA_DocumentControlTypeId (a web page: its text is the page's, not the browser's) and
/// UIA_TabItemControlTypeId (a tab's title is the page's too).
const DOCUMENT: i32 = 50030;
const TAB_ITEM: i32 = 50019;
/// PKEY_AppUserModel_ID ({9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}, 5).
const PKEY_APP_USER_MODEL_ID: PROPERTYKEY = PROPERTYKEY {
    fmtid: windows::core::GUID::from_u128(0x9f4c2855_9f79_4b39_a8d0_e1d42de1d5f3),
    pid: 5,
};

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
    // guide ids carry the helper's start time, so an id of an earlier run is never taken for one
    // of this run (#318)
    let started = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let guides = Arc::new(Guides::new(format!("{started:x}")));
    crate::guide_win::spawn(guides.clone());
    let desktop = Uia::new(guides)?;
    // the browser extension's host processes connect on a pipe of their own (#322)
    crate::browser_win::serve(session, desktop.browsers.clone());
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

pub(crate) struct Uia {
    pub(crate) automation: IUIAutomation,
    /// the fixed lists, for the second check (the request's own additions name programs only)
    pub(crate) rules: Rules,
    /// the guide of this session (#318), shared with the thread that draws its frame
    guides: Arc<Guides>,
    /// the windows asked for their tree before (Desktop::first_read)
    seen: RefCell<HashSet<String>>,
    /// the Chromium-based windows looked through for a private-window marker
    looks: RefCell<FirstLooks>,
    /// the browsers whose Topcoat extension is connected (#322), filled by browser_win's thread
    pub(crate) browsers: Arc<crate::browser::Browsers>,
}

impl Uia {
    pub(crate) fn new(guides: Arc<Guides>) -> Result<Uia, String> {
        let automation: IUIAutomation =
            unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }
                .map_err(|e| format!("UI Automation: {e}"))?;
        Ok(Uia {
            automation,
            rules: Rules::new(&[]),
            guides,
            seen: RefCell::new(HashSet::new()),
            looks: RefCell::new(FirstLooks::new(SETTLE)),
            browsers: Arc::default(),
        })
    }

    /// Looks through the window's own controls, not the page in it and not the tab titles, for one
    /// named with a private-window marker (Chrome's and Brave's "Incognito", Edge's "InPrivate"
    /// toolbar button). `Some(true)` found one, `Some(false)` looked at the whole window and found
    /// none, `None` could not look at all of it.
    unsafe fn private_control(&self, hwnd: HWND) -> Option<bool> {
        let walker = self.automation.ControlViewWalker().ok()?;
        let element = self.automation.ElementFromHandle(hwnd).ok()?;
        let top = Walked {
            walker: &walker,
            element,
        };
        has_marker(
            &top,
            &|name| self.rules.private_title(name),
            MAX_CONTROLS,
            MAX_DEPTH,
        )
        .ok()
    }

    /// The control view below `e` in one round trip: a cache request for the whole subtree,
    /// with the properties the rules and the reply need and no live element behind them.
    unsafe fn cached_subtree(
        &self,
        e: &IUIAutomationElement,
    ) -> Result<IUIAutomationElement, String> {
        let err = |e: windows::core::Error| format!("UI Automation: {e}");
        let cr = self.automation.CreateCacheRequest().map_err(err)?;
        for p in [
            UIA_ControlTypePropertyId,
            UIA_NamePropertyId,
            UIA_AutomationIdPropertyId,
            UIA_ClassNamePropertyId,
            UIA_ProcessIdPropertyId,
            UIA_IsPasswordPropertyId,
        ] {
            cr.AddProperty(p).map_err(err)?;
        }
        cr.SetTreeScope(TreeScope_Subtree).map_err(err)?;
        cr.SetTreeFilter(&self.automation.ControlViewCondition().map_err(err)?)
            .map_err(err)?;
        cr.SetAutomationElementMode(AutomationElementMode_None)
            .map_err(err)?;
        e.BuildUpdatedCache(&cr).map_err(err)
    }
}

/// An element of the control view, for [`has_marker`].
struct Walked<'a> {
    walker: &'a IUIAutomationTreeWalker,
    element: IUIAutomationElement,
}

impl Walked<'_> {
    /// The walker answers "there is none" with success and no element, which the `windows` crate
    /// turns into an error whose code is still S_OK; any other error is a failed read.
    fn found(
        &self,
        r: windows::core::Result<IUIAutomationElement>,
    ) -> Result<Option<Self>, Unread> {
        match r {
            Ok(element) => Ok(Some(Walked {
                walker: self.walker,
                element,
            })),
            Err(e) if e.code().is_ok() => Ok(None),
            Err(_) => Err(Unread),
        }
    }
}

impl Control for Walked<'_> {
    fn skipped(&self) -> Result<bool, Unread> {
        let kind = unsafe { self.element.CurrentControlType() }.map_err(|_| Unread)?;
        Ok(kind.0 == DOCUMENT || kind.0 == TAB_ITEM)
    }
    fn name(&self) -> Result<String, Unread> {
        let name = unsafe { self.element.CurrentName() }.map_err(|_| Unread)?;
        Ok(String::from_utf16_lossy(&name))
    }
    fn first_child(&self) -> Result<Option<Self>, Unread> {
        self.found(unsafe { self.walker.GetFirstChildElement(&self.element) })
    }
    fn next_sibling(&self) -> Result<Option<Self>, Unread> {
        self.found(unsafe { self.walker.GetNextSiblingElement(&self.element) })
    }
}

/// An element of a cached subtree, for [`window_tree`]; `names` keeps the programs already named.
struct Ahead<'a> {
    element: IUIAutomationElement,
    names: &'a RefCell<HashMap<u32, String>>,
}

/// A read of an element that the rules need; its failure is an error of the whole tree or chain.
fn needed<T>(r: windows::core::Result<T>) -> Result<T, String> {
    r.map_err(|e| format!("part of the window cannot be read: {e}"))
}

impl Cached for Ahead<'_> {
    /// The name of a password field is never read. A process that cannot be told stays empty,
    /// which the rules withhold; the automation id and the class are only shown.
    fn node(&self, depth: u32) -> Result<TreeNode, String> {
        let e = &self.element;
        unsafe {
            let is_password = needed(e.CachedIsPassword())?.as_bool();
            let pid = e.CachedProcessId().map(|p| p as u32).unwrap_or(0);
            let process = if pid == 0 {
                String::new()
            } else {
                self.names
                    .borrow_mut()
                    .entry(pid)
                    .or_insert_with(|| process_name(pid))
                    .clone()
            };
            Ok(TreeNode {
                depth,
                control_type: control_type(needed(e.CachedControlType())?.0).to_string(),
                name: if is_password {
                    String::new()
                } else {
                    String::from_utf16_lossy(&needed(e.CachedName())?)
                },
                automation_id: e
                    .CachedAutomationId()
                    .map(|s| String::from_utf16_lossy(&s))
                    .unwrap_or_default(),
                class: e
                    .CachedClassName()
                    .map(|s| String::from_utf16_lossy(&s))
                    .unwrap_or_default(),
                process,
                is_password,
            })
        }
    }

    /// An element without children answers with success and no list (an error whose code is S_OK,
    /// as in [`Walked::found`]) or with an empty one.
    fn children(&self) -> Result<Vec<Self>, String> {
        unsafe {
            let list = match self.element.GetCachedChildren() {
                Ok(list) => list,
                Err(e) if e.code().is_ok() => return Ok(Vec::new()),
                Err(e) => return needed(Err(e)),
            };
            (0..needed(list.Length())?)
                .map(|i| {
                    Ok(Ahead {
                        element: needed(list.GetElement(i))?,
                        names: self.names,
                    })
                })
                .collect()
        }
    }
}

unsafe extern "system" fn find_render_widget(hwnd: HWND, lparam: LPARAM) -> BOOL {
    if class_name(hwnd) == "Chrome_RenderWidgetHostHWND" {
        *(lparam.0 as *mut HWND) = hwnd;
        return BOOL(0);
    }
    BOOL(1)
}

/// The window behind a handle as the helper writes it (`0x1a2b`).
pub(crate) fn parse_handle(handle: &str) -> Option<HWND> {
    let n = usize::from_str_radix(handle.strip_prefix("0x")?, 16).ok()?;
    (n != 0).then_some(HWND(n as *mut _))
}

/// The window class (`Chrome_WidgetWin_1`), or "".
unsafe fn class_name(hwnd: HWND) -> String {
    let mut buf = [0u16; 256];
    let n = GetClassNameW(hwnd, &mut buf);
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

/// The window's AppUserModelID, or "" when it has none of its own.
unsafe fn app_id(hwnd: HWND) -> String {
    let Ok(store) = SHGetPropertyStoreForWindow::<IPropertyStore>(hwnd) else {
        return String::new();
    };
    let Ok(mut value) = store.GetValue(&PKEY_APP_USER_MODEL_ID) else {
        return String::new();
    };
    let out = match PropVariantToStringAlloc(&value) {
        Ok(p) if !p.is_null() => {
            let s = p.to_string().unwrap_or_default();
            CoTaskMemFree(Some(p.0 as *const _));
            s
        }
        _ => String::new(),
    };
    let _ = PropVariantClear(&mut value);
    out
}

/// The command line a process was started with, or None when it cannot be read.
unsafe fn command_line(pid: u32) -> Option<String> {
    let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
    // a UNICODE_STRING followed by its text; 64 KiB holds the longest command line
    let mut buf = vec![0u64; (64 << 10) / 8];
    let mut len = 0u32;
    let status = NtQueryInformationProcess(
        h,
        ProcessCommandLineInformation,
        buf.as_mut_ptr() as *mut _,
        (buf.len() * 8) as u32,
        &mut len,
    );
    let _ = CloseHandle(h);
    if status.is_err() {
        return None;
    }
    let us = &*(buf.as_ptr() as *const UNICODE_STRING);
    if us.Buffer.is_null() {
        return Some(String::new());
    }
    let text = std::slice::from_raw_parts(us.Buffer.0, us.Length as usize / 2);
    Some(String::from_utf16_lossy(text))
}

/// The image name of a process (`notepad.exe`), or "" when it cannot be read or the process runs
/// elevated (D131: elevated windows are never read); a window or element without one is withheld
/// by the rules.
pub(crate) fn process_name(pid: u32) -> String {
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

/// The program a top-level window belongs to, and its process id. A store app's window belongs to
/// ApplicationFrameHost, which only frames it: the app is the process of its CoreWindow child
/// (Windows Security is one). Without that child (a minimised app lets go of it) the app cannot be
/// named, and the window is withheld.
unsafe fn owner(hwnd: HWND) -> (String, u32) {
    let mut pid = 0u32;
    GetWindowThreadProcessId(hwnd, Some(&mut pid));
    let name = process_name(pid);
    if !name.eq_ignore_ascii_case("ApplicationFrameHost.exe") {
        return (name, pid);
    }
    match FindWindowExW(
        Some(hwnd),
        None,
        w!("Windows.UI.Core.CoreWindow"),
        PCWSTR::null(),
    ) {
        Ok(core) if !core.is_invalid() => {
            let mut app = 0u32;
            GetWindowThreadProcessId(core, Some(&mut app));
            (process_name(app), app)
        }
        _ => (String::new(), pid),
    }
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

/// Whether a window has an owner, and the program of its root owner (`GA_ROOTOWNER`); an empty
/// name when that program cannot be named (#563). UNVERIFIED on real hardware: that a browser's
/// extension popups are owned by its window.
unsafe fn owned_by(hwnd: HWND) -> (bool, String) {
    let owned = GetWindow(hwnd, GW_OWNER)
        .map(|o| !o.is_invalid())
        .unwrap_or(false);
    if !owned {
        return (false, String::new());
    }
    let root = GetAncestor(hwnd, GA_ROOTOWNER);
    if root.is_invalid() || root == hwnd {
        return (true, String::new());
    }
    (true, owner(root).0)
}

/// Every top-level window shown on this desktop, in z-order (the front one first), for a guide's
/// frame check (#318): unlike `windows`, also owned, untitled and tool windows (a password
/// manager's auto-type dialog, a popup), as only cloaked and empty windows and `skip` (the frame
/// itself) are left out. A window whose program cannot be named comes with an empty process,
/// which the rules withhold. `Err` when the list cannot be read.
pub(crate) unsafe fn stacked(skip: HWND) -> Result<Vec<Window>, String> {
    let mut handles: Vec<HWND> = Vec::new();
    EnumWindows(
        Some(collect_window),
        LPARAM(&mut handles as *mut _ as isize),
    )
    .map_err(|e| format!("EnumWindows: {e}"))?;
    let mut out = Vec::new();
    for hwnd in handles {
        if hwnd == skip || !IsWindowVisible(hwnd).as_bool() {
            continue;
        }
        let mut cloaked = 0u32;
        let _ = DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, &mut cloaked as *mut u32 as *mut _, 4);
        if cloaked != 0 {
            continue;
        }
        let mut r = RECT::default();
        if DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            &mut r as *mut RECT as *mut _,
            std::mem::size_of::<RECT>() as u32,
        )
        .is_err()
        {
            // a window without a DWM frame (a popup): its own rectangle
            let _ = GetWindowRect(hwnd, &mut r);
        }
        if r.right <= r.left || r.bottom <= r.top {
            continue;
        }
        let mut buf = [0u16; 512];
        let n = GetWindowTextW(hwnd, &mut buf);
        let (process, pid) = owner(hwnd);
        let (owned, owner_process) = owned_by(hwnd);
        out.push(Window {
            handle: format!("{:#x}", hwnd.0 as usize),
            title: String::from_utf16_lossy(&buf[..n.max(0) as usize]),
            process,
            pid,
            bounds: Bounds {
                x: r.left,
                y: r.top,
                w: r.right - r.left,
                h: r.bottom - r.top,
            },
            class: class_name(hwnd),
            app_id: app_id(hwnd),
            owner_process,
            owned,
            ..Window::default()
        });
    }
    Ok(out)
}

/// One top-level window with the facts the rules need (for a guide's frame, #318); `None` when its
/// program cannot be named (an elevated program, a store app without its CoreWindow).
pub(crate) unsafe fn describe(hwnd: HWND) -> Option<Window> {
    let mut buf = [0u16; 512];
    let n = GetWindowTextW(hwnd, &mut buf);
    let (process, pid) = owner(hwnd);
    if process.is_empty() {
        return None;
    }
    let (owned, owner_process) = owned_by(hwnd);
    let mut r = RECT::default();
    let _ = DwmGetWindowAttribute(
        hwnd,
        DWMWA_EXTENDED_FRAME_BOUNDS,
        &mut r as *mut RECT as *mut _,
        std::mem::size_of::<RECT>() as u32,
    );
    Some(Window {
        handle: format!("{:#x}", hwnd.0 as usize),
        title: String::from_utf16_lossy(&buf[..n.max(0) as usize]),
        process,
        pid,
        bounds: Bounds {
            x: r.left,
            y: r.top,
            w: r.right - r.left,
            h: r.bottom - r.top,
        },
        class: class_name(hwnd),
        app_id: app_id(hwnd),
        owner_process,
        owned,
        ..Window::default()
    })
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
                let (process, pid) = owner(hwnd);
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
                    process,
                    pid,
                    bounds: Bounds {
                        x: r.left,
                        y: r.top,
                        w: r.right - r.left,
                        h: r.bottom - r.top,
                    },
                    monitor,
                    focused: hwnd == foreground,
                    class: class_name(hwnd),
                    app_id: app_id(hwnd),
                    private_check: String::new(),
                    // the Alt+Tab rule keeps no owned window
                    owner_process: String::new(),
                    owned: false,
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
            let focused = || {
                let element = self
                    .automation
                    .GetFocusedElement()
                    .map_err(|e| format!("no focused element: {e}"))?;
                Ok(Above {
                    automation: &self.automation,
                    walker: &walker,
                    root: &root,
                    element,
                })
            };
            let mut chain = focus_chain(focused, MAX_WALK)?;
            // the last element is the top-level window: its handle for the second check, its
            // AppUserModelID for the rules
            let hwnd = chain
                .iter()
                .rev()
                .find_map(|e| parse_handle(&e.handle))
                .map(|h| GetAncestor(h, GA_ROOT))
                .filter(|h| !h.is_invalid());
            if let Some(top) = chain.last_mut() {
                top.handle = hwnd.map_or_else(String::new, |h| format!("{:#x}", h.0 as usize));
                top.app_id = hwnd.map_or_else(String::new, |h| app_id(h));
            }
            Ok(chain)
        }
    }

    fn private_check(&self, handle: &str) -> String {
        let Some(hwnd) = parse_handle(handle) else {
            return UNKNOWN.into();
        };
        unsafe {
            let hwnd = GetAncestor(hwnd, GA_ROOT);
            if hwnd.is_invalid() {
                return UNKNOWN.into();
            }
            let mut pid = 0u32;
            GetWindowThreadProcessId(hwnd, Some(&mut pid));
            // a browser started for private browsing opens no other windows of that process
            match command_line(pid) {
                None => return UNKNOWN.into(),
                Some(line) if self.rules.private_command_line(&line) => return PRIVATE.into(),
                Some(_) => {}
            }
            let window = (hwnd.0 as usize, pid);
            // a class that cannot be read may be that one
            let class = class_name(hwnd);
            let chromium = class.is_empty() || class.eq_ignore_ascii_case(CHROMIUM_CLASS);
            if chromium && self.looks.borrow().waiting(window, Instant::now()) {
                return EARLY.into();
            }
            match self.private_control(hwnd) {
                Some(true) => PRIVATE.into(),
                Some(false)
                    if chromium && !self.looks.borrow_mut().counts(window, Instant::now()) =>
                {
                    EARLY.into()
                }
                Some(false) => CLEAR.into(),
                None => UNKNOWN.into(),
            }
        }
    }

    fn tree(&self, handle: &str) -> Result<Vec<TreeNode>, String> {
        let hwnd = parse_handle(handle).ok_or("not a window handle")?;
        unsafe {
            let root = self
                .automation
                .ElementFromHandle(hwnd)
                .map_err(|e| format!("UI Automation: {e}"))?;
            let names = RefCell::default();
            let ahead = |e: &IUIAutomationElement| {
                self.cached_subtree(e).map(|element| Ahead {
                    element,
                    names: &names,
                })
            };
            // A Chromium frame may hold no page (the spike: Edge gave only its frame). Its render
            // widget child is the page's own entry point; asking it is what a screen reader does.
            let page = || {
                let mut widget = HWND::default();
                let _ = EnumChildWindows(
                    Some(hwnd),
                    Some(find_render_widget),
                    LPARAM(&mut widget as *mut HWND as isize),
                );
                if widget.is_invalid() {
                    return Ok(None);
                }
                ahead(&needed(self.automation.ElementFromHandle(widget))?).map(Some)
            };
            window_tree(ahead(&root)?, page, MAX_READ)
        }
    }

    fn first_read(&self, handle: &str) -> bool {
        let mut seen = self.seen.borrow_mut();
        if seen.len() > 1000 {
            seen.clear(); // windows come and go; a forgotten one only waits once more
        }
        seen.insert(handle.to_string())
    }

    fn settle(&self) {
        // a sleep can end a little early on Windows; `looks` measures the same time
        let start = Instant::now();
        while let Some(left) = SETTLE.checked_sub(start.elapsed()).filter(|d| !d.is_zero()) {
            std::thread::sleep(left);
        }
    }

    fn guides(&self) -> &Guides {
        &self.guides
    }

    fn browsers(&self) -> &crate::browser::Browsers {
        &self.browsers
    }

    fn registry_key(&self, path: &str) -> Result<Option<RegKey>, String> {
        unsafe { read_hkcu(path) }
    }

    fn reaper(&self) -> Result<Option<crate::reaper::ReaperFiles>, String> {
        // this helper runs as the person, so APPDATA is their own roaming folder
        let appdata = std::env::var_os("APPDATA").ok_or("APPDATA is not set")?;
        crate::reaper::read(&std::path::Path::new(&appdata).join("REAPER"))
    }

    fn capture(&self, handle: &str, max_side: u32) -> Result<crate::capture::Image, String> {
        let hwnd = parse_handle(handle).ok_or("not a window handle")?;
        crate::capture_win::capture(hwnd, max_side)
    }
}

/// One key below HKCU (this helper runs as the person, so HKCU is their own hive), 64-bit view.
unsafe fn read_hkcu(path: &str) -> Result<Option<RegKey>, String> {
    let name = wide(path.trim_matches('\\'));
    let mut key = HKEY::default();
    let rc = RegOpenKeyExW(
        HKEY_CURRENT_USER,
        PCWSTR(name.as_ptr()),
        None,
        KEY_READ | KEY_WOW64_64KEY,
        &mut key,
    );
    if rc == ERROR_FILE_NOT_FOUND || rc == ERROR_PATH_NOT_FOUND {
        return Ok(None);
    }
    rc.ok().map_err(|e| format!("registry: {e}"))?;
    let out = read_key(key);
    let _ = RegCloseKey(key);
    out.map(Some)
}

unsafe fn read_key(key: HKEY) -> Result<RegKey, String> {
    let (mut subkeys, mut max_sub, mut values, mut max_name, mut max_data) =
        (0u32, 0u32, 0u32, 0u32, 0u32);
    RegQueryInfoKeyW(
        key,
        None,
        None,
        None,
        Some(&mut subkeys),
        Some(&mut max_sub),
        None,
        Some(&mut values),
        Some(&mut max_name),
        Some(&mut max_data),
        None,
        None,
    )
    .ok()
    .map_err(|e| format!("registry: {e}"))?;
    let mut out = RegKey::default();
    let mut name = vec![0u16; max_name as usize + 1];
    let mut data = vec![0u8; max_data as usize + 2];
    for i in 0..values.min(MAX_VALUES as u32 * 10) {
        let mut name_len = name.len() as u32;
        let mut data_len = data.len() as u32;
        let mut kind = REG_VALUE_TYPE::default();
        if RegEnumValueW(
            key,
            i,
            Some(PWSTR(name.as_mut_ptr())),
            &mut name_len,
            None,
            Some(&mut kind.0),
            Some(data.as_mut_ptr()),
            Some(&mut data_len),
        )
        .is_err()
        {
            continue; // the key changed while it was read: this value is left out
        }
        let n = String::from_utf16_lossy(&name[..name_len as usize]);
        out.values
            .push(reg_value(n, kind, &data[..data_len as usize]));
    }
    let mut sub = vec![0u16; max_sub as usize + 1];
    for i in 0..subkeys.min(MAX_SUBKEYS as u32) {
        let mut len = sub.len() as u32;
        if RegEnumKeyExW(
            key,
            i,
            Some(PWSTR(sub.as_mut_ptr())),
            &mut len,
            None,
            None,
            None,
            None,
        )
        .is_err()
        {
            continue;
        }
        out.subkeys
            .push(String::from_utf16_lossy(&sub[..len as usize]));
    }
    Ok(out)
}

fn utf16z(b: &[u8]) -> String {
    let u: Vec<u16> = b
        .as_chunks::<2>()
        .0
        .iter()
        .map(|c| u16::from_le_bytes(*c))
        .collect();
    let end = u.iter().position(|c| *c == 0).unwrap_or(u.len());
    String::from_utf16_lossy(&u[..end])
}

/// A value as the node reads it: string, number, strings, binary (hex) or other (its type).
fn reg_value(name: String, kind: REG_VALUE_TYPE, b: &[u8]) -> RegValue {
    let (k, data) = match kind {
        REG_SZ | REG_EXPAND_SZ => ("string", serde_json::json!(utf16z(b))),
        REG_DWORD if b.len() >= 4 => (
            "number",
            serde_json::json!(u32::from_le_bytes([b[0], b[1], b[2], b[3]])),
        ),
        REG_QWORD if b.len() >= 8 => {
            let mut q = [0u8; 8];
            q.copy_from_slice(&b[..8]);
            ("number", serde_json::json!(u64::from_le_bytes(q)))
        }
        REG_MULTI_SZ => {
            let u: Vec<u16> = b
                .as_chunks::<2>()
                .0
                .iter()
                .map(|c| u16::from_le_bytes(*c))
                .collect();
            let list: Vec<String> = u
                .split(|c| *c == 0)
                .filter(|s| !s.is_empty())
                .map(String::from_utf16_lossy)
                .collect();
            ("strings", serde_json::json!(list))
        }
        REG_BINARY => (
            "binary",
            serde_json::json!(b.iter().map(|x| format!("{x:02x}")).collect::<String>()),
        ),
        _ => (
            "other",
            serde_json::json!(format!("<type {}, {} bytes>", kind.0, b.len())),
        ),
    };
    RegValue {
        name,
        kind: k.into(),
        data,
    }
}

/// An element on the way up from the focus, for [`focus_chain`].
struct Above<'a> {
    automation: &'a IUIAutomation,
    walker: &'a IUIAutomationTreeWalker,
    root: &'a IUIAutomationElement,
    element: IUIAutomationElement,
}

impl Focused for Above<'_> {
    /// When this cannot be told, the way up goes on; above the desktop it breaks off.
    fn is_desktop(&self) -> bool {
        unsafe { self.automation.CompareElements(&self.element, self.root) }
            .is_ok_and(|b| b.as_bool())
    }

    /// Control type, name, automation id, class, program, password flag and own window; never the
    /// value. A process that cannot be told stays empty, which the rules withhold; the automation
    /// id is only shown.
    fn element(&self) -> Result<Element, String> {
        let e = &self.element;
        unsafe {
            let is_password = needed(e.CurrentIsPassword())?.as_bool();
            Ok(Element {
                control_type: control_type(needed(e.CurrentControlType())?.0).to_string(),
                name: if is_password {
                    String::new()
                } else {
                    String::from_utf16_lossy(&needed(e.CurrentName())?)
                },
                automation_id: e
                    .CurrentAutomationId()
                    .map(|s| String::from_utf16_lossy(&s))
                    .unwrap_or_default(),
                class: String::from_utf16_lossy(&needed(e.CurrentClassName())?),
                process: e
                    .CurrentProcessId()
                    .map(|p| process_name(p as u32))
                    .unwrap_or_default(),
                is_password,
                handle: e
                    .CurrentNativeWindowHandle()
                    .ok()
                    .filter(|h| !h.is_invalid())
                    .map_or_else(String::new, |h| format!("{:#x}", h.0 as usize)),
                ..Element::default()
            })
        }
    }

    fn parent(&self) -> Result<Self, String> {
        let element = unsafe { self.walker.GetParentElement(&self.element) }
            .map_err(|e| format!("the focus chain breaks off: {e}"))?;
        Ok(Above { element, ..*self })
    }
}

/// The UIA control type ids (UIA_*ControlTypeId) by name.
pub(crate) fn control_type(id: i32) -> &'static str {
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
