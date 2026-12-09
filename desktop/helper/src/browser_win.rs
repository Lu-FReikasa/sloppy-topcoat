//! The Windows side of the browser extension's link (#322): the helper serves a second pipe for
//! the native messaging host processes of this session, and the host process (started by the
//! browser) connects to it and relays (`browser::relay`).
//!
//! The pipe `\\.\pipe\topcoat-desktop-browser-<session>` lets only the person's own account in
//! (the browser runs as them), refuses remote clients, and the helper serves it only to a client
//! that runs its own program file; the host checks the same of the server before it says
//! anything. Another program of the person could still start the helper's program itself: the
//! node checks every page again, and a page's text is untrusted data either way. Both ends use
//! overlapped I/O, so one thread can read while another writes on the same handle.
//!
//! UNVERIFIED on real hardware: written and type-checked for the Windows target without a Windows
//! machine. In particular: naming the browser from `--parent-window=<hwnd>` or, when that is 0 (a
//! service worker), from the programs above the host (`cmd.exe`, then the browser), the pipe ACL with the person's SID, the client and server program checks
//! (`GetNamedPipeClientProcessId`, `GetNamedPipeServerProcessId`), the overlapped reads and writes,
//! and that a closed browser ends its connection.

use std::io::{self, BufRead, BufReader, Read, Write};
use std::sync::Arc;

use windows::core::{PCWSTR, PWSTR};
use windows::Wdk::System::Threading::{NtQueryInformationProcess, ProcessBasicInformation};
use windows::Win32::Foundation::{
    CloseHandle, LocalFree, ERROR_IO_PENDING, ERROR_PIPE_CONNECTED, FILETIME, GENERIC_READ,
    GENERIC_WRITE, HANDLE, HLOCAL, HWND,
};
use windows::Win32::Security::Authorization::{
    ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW, SDDL_REVISION_1,
};
use windows::Win32::Security::{
    GetTokenInformation, TokenUser, PSECURITY_DESCRIPTOR, SECURITY_ATTRIBUTES, TOKEN_QUERY,
    TOKEN_USER,
};
use windows::Win32::Storage::FileSystem::{
    CreateFileW, ReadFile, WriteFile, FILE_FLAGS_AND_ATTRIBUTES, FILE_FLAG_FIRST_PIPE_INSTANCE,
    FILE_FLAG_OVERLAPPED, FILE_SHARE_NONE, OPEN_EXISTING, PIPE_ACCESS_DUPLEX,
};
use windows::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, GetNamedPipeClientProcessId, GetNamedPipeServerProcessId,
    PIPE_READMODE_BYTE, PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_WAIT,
};
use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows::Win32::System::Threading::{
    CreateEventW, GetCurrentProcess, GetCurrentProcessId, GetProcessTimes, OpenProcess,
    OpenProcessToken, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
    PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::System::IO::{GetOverlappedResult, OVERLAPPED};
use windows::Win32::UI::WindowsAndMessaging::GetWindowThreadProcessId;

use crate::browser::{self, Browsers, Conn, Hello};

/// Up to this many browsers (host processes) at once.
const INSTANCES: u32 = 4;

pub fn pipe_name(session: u32) -> String {
    format!(r"\\.\pipe\topcoat-desktop-browser-{session}")
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// A pipe handle, closed when the last reader or writer of it is dropped.
struct Handle(HANDLE);

// the handle is only used through overlapped calls, each with its own OVERLAPPED and event
unsafe impl Send for Handle {}
unsafe impl Sync for Handle {}

impl Drop for Handle {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}

/// Reads or writes one pipe handle with overlapped I/O, waiting for each call to finish.
#[derive(Clone)]
struct Overlapped(Arc<Handle>);

impl Overlapped {
    fn call(&self, buf: *mut u8, len: usize, read: bool) -> io::Result<usize> {
        let h = self.0 .0;
        unsafe {
            let event =
                CreateEventW(None, true, false, PCWSTR::null()).map_err(io::Error::other)?;
            let mut ov = OVERLAPPED {
                hEvent: event,
                ..Default::default()
            };
            let started = if read {
                ReadFile(
                    h,
                    Some(std::slice::from_raw_parts_mut(buf, len)),
                    None,
                    Some(&mut ov),
                )
            } else {
                WriteFile(
                    h,
                    Some(std::slice::from_raw_parts(buf, len)),
                    None,
                    Some(&mut ov),
                )
            };
            let result = match started {
                Err(e) if e.code() != ERROR_IO_PENDING.to_hresult() => Err(e),
                _ => {
                    let mut n = 0u32;
                    GetOverlappedResult(h, &ov, &mut n, true).map(|_| n as usize)
                }
            };
            let _ = CloseHandle(event);
            match result {
                Ok(n) => Ok(n),
                Err(_) if read => Ok(0), // a broken or closed pipe ends the connection
                Err(e) => Err(io::Error::other(e)),
            }
        }
    }
}

impl Read for Overlapped {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        self.call(buf.as_mut_ptr(), buf.len(), true)
    }
}

impl Write for Overlapped {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.call(buf.as_ptr() as *mut u8, buf.len(), false)
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// The program file of a process, lower case; None when it cannot be asked.
fn image_of(pid: u32) -> Option<String> {
    unsafe {
        let p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut buf = [0u16; 1024];
        let mut len = buf.len() as u32;
        let ok =
            QueryFullProcessImageNameW(p, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len)
                .is_ok();
        let _ = CloseHandle(p);
        ok.then(|| String::from_utf16_lossy(&buf[..len as usize]).to_lowercase())
    }
}

fn own_image() -> Option<String> {
    image_of(unsafe { GetCurrentProcessId() })
}

fn session() -> Result<u32, String> {
    let mut s = 0u32;
    unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut s) }
        .map_err(|e| format!("session: {e}"))?;
    Ok(s)
}

/// The SID of the account this process runs as (`S-1-5-21-…`).
fn user_sid() -> Result<String, String> {
    unsafe {
        let mut token = HANDLE::default();
        OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token)
            .map_err(|e| format!("token: {e}"))?;
        let mut buf = vec![0u8; 256];
        let mut len = 0u32;
        let got = GetTokenInformation(
            token,
            TokenUser,
            Some(buf.as_mut_ptr() as *mut _),
            buf.len() as u32,
            &mut len,
        );
        let _ = CloseHandle(token);
        got.map_err(|e| format!("token user: {e}"))?;
        let user = &*(buf.as_ptr() as *const TOKEN_USER);
        let mut s = PWSTR::null();
        ConvertSidToStringSidW(user.User.Sid, &mut s).map_err(|e| format!("SID: {e}"))?;
        let out = s.to_string().map_err(|e| format!("SID: {e}"));
        let _ = LocalFree(Some(HLOCAL(s.0 as *mut _)));
        out
    }
}

/// Serves the browser pipe of this session on a thread of its own: every host process that
/// runs the helper's own program and says hello becomes the connection of its browser.
pub fn serve(session: u32, browsers: Arc<Browsers>) {
    std::thread::spawn(move || {
        if let Err(e) = serve_loop(session, &browsers) {
            eprintln!("topcoat-desktop-helper: the browser pipe: {e}");
        }
    });
}

fn serve_loop(session: u32, browsers: &Browsers) -> Result<(), String> {
    let own = own_image().ok_or("the helper cannot name its own program")?;
    // read and write for the person's own account and nobody else
    let sddl = wide(&format!("D:P(A;;GRGW;;;{})", user_sid()?));
    let name = wide(&pipe_name(session));
    // at start the name must be new: a pipe another program created before the helper (with an
    // ACL of its own) is never joined. Later instances join our own pipe; should the name lapse
    // between two of them, the host's server check still refuses a stranger's pipe.
    let mut first = true;
    loop {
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
            bInheritHandle: false.into(),
        };
        let pipe = unsafe {
            CreateNamedPipeW(
                PCWSTR(name.as_ptr()),
                PIPE_ACCESS_DUPLEX
                    | FILE_FLAG_OVERLAPPED
                    | if first {
                        FILE_FLAG_FIRST_PIPE_INSTANCE
                    } else {
                        FILE_FLAGS_AND_ATTRIBUTES(0)
                    },
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                INSTANCES,
                64 << 10,
                64 << 10,
                0,
                Some(&sa),
            )
        };
        unsafe {
            let _ = LocalFree(Some(HLOCAL(sd.0)));
        }
        if pipe.is_invalid() {
            // all instances in use (or another helper holds the name): try again later
            std::thread::sleep(std::time::Duration::from_secs(2));
            continue;
        }
        let handle = Arc::new(Handle(pipe));
        first = false;
        if !connect(pipe) {
            continue; // `handle` closes the instance
        }
        let mut pid = 0u32;
        let client = unsafe { GetNamedPipeClientProcessId(pipe, &mut pid) }
            .ok()
            .and_then(|_| image_of(pid));
        if client.as_deref() != Some(own.as_str()) {
            continue; // only the helper's own program relays for a browser
        }
        let io = Overlapped(handle);
        let mut reader = BufReader::new(io.clone());
        let mut hello_line = String::new();
        if reader
            .by_ref()
            .take(1024)
            .read_line(&mut hello_line)
            .unwrap_or(0)
            == 0
        {
            continue;
        }
        let Ok(hello) = serde_json::from_str::<Hello>(hello_line.trim_end()) else {
            continue;
        };
        let browser = hello.browser.to_lowercase();
        if browser.len() > 64 || !browser.ends_with(".exe") || browser.contains(['\\', '/']) {
            continue;
        }
        browsers.add(Conn::start(&browser, reader, Box::new(io)));
    }
}

/// Waits for a client on an overlapped pipe instance.
fn connect(pipe: HANDLE) -> bool {
    unsafe {
        let Ok(event) = CreateEventW(None, true, false, PCWSTR::null()) else {
            return false;
        };
        let mut ov = OVERLAPPED {
            hEvent: event,
            ..Default::default()
        };
        let ok = match ConnectNamedPipe(pipe, Some(&mut ov)) {
            Ok(()) => true,
            Err(e) if e.code() == ERROR_PIPE_CONNECTED.to_hresult() => true,
            Err(e) if e.code() == ERROR_IO_PENDING.to_hresult() => {
                let mut n = 0u32;
                GetOverlappedResult(pipe, &ov, &mut n, true).is_ok()
            }
            Err(_) => false,
        };
        let _ = CloseHandle(event);
        ok
    }
}

/// The program of the browser that started this host. Chrome and Edge pass the window that asked
/// (`--parent-window=<hwnd>`), whose process names the browser; a service worker has no window
/// (`--parent-window=0`), so then the programs above this process name it (the browser starts the
/// host through `cmd.exe`).
fn browser_of(args: &[String]) -> Option<String> {
    let by_window = args
        .iter()
        .find_map(|a| a.strip_prefix("--parent-window="))
        .and_then(|h| h.parse::<isize>().ok())
        .filter(|&h| h != 0)
        .and_then(|hwnd| {
            let mut pid = 0u32;
            unsafe { GetWindowThreadProcessId(HWND(hwnd as *mut _), Some(&mut pid)) };
            image_of(pid)
        });
    if let Some(path) = by_window {
        return browser::browser_in_chain(&[path]);
    }
    let mut chain = Vec::new();
    let mut pid = unsafe { GetCurrentProcessId() };
    for _ in 0..3 {
        let Some(parent) = parent_of(pid) else { break };
        let Some(image) = image_of(parent) else { break };
        chain.push(image);
        pid = parent;
    }
    browser::browser_in_chain(&chain)
}

/// The process that started `pid`, if it still runs: a parent created after its child is another
/// process that got the number later.
fn parent_of(pid: u32) -> Option<u32> {
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        // PROCESS_BASIC_INFORMATION: six pointer-sized fields, the parent's id is the last
        let mut info = [0usize; 6];
        let mut len = 0u32;
        let status = NtQueryInformationProcess(
            h,
            ProcessBasicInformation,
            info.as_mut_ptr() as *mut _,
            std::mem::size_of_val(&info) as u32,
            &mut len,
        );
        let child = created(h);
        let _ = CloseHandle(h);
        if status.is_err() {
            return None;
        }
        let parent = u32::try_from(info[5]).ok().filter(|&p| p != 0)?;
        let p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, parent).ok()?;
        let born = created(p);
        let _ = CloseHandle(p);
        match (born, child) {
            (Some(b), Some(c)) if b <= c => Some(parent),
            _ => None,
        }
    }
}

/// When a process was started (FILETIME as one number).
unsafe fn created(h: HANDLE) -> Option<u64> {
    let (mut c, mut e, mut k, mut u) = Default::default();
    GetProcessTimes(h, &mut c, &mut e, &mut k, &mut u).ok()?;
    let c: FILETIME = c;
    Some((u64::from(c.dwHighDateTime) << 32) | u64::from(c.dwLowDateTime))
}

/// The native messaging host (started by the browser, `args[0]` its extension's origin): connects
/// to the helper of this session and relays until the browser or the helper closes.
pub fn host(args: &[String]) -> Result<(), String> {
    let browser = browser_of(args).unwrap_or_else(|| "browser.exe".into());
    let own = own_image().ok_or("the host cannot name its own program")?;
    let name = wide(&pipe_name(session()?));
    let pipe = unsafe {
        CreateFileW(
            PCWSTR(name.as_ptr()),
            (GENERIC_READ | GENERIC_WRITE).0,
            FILE_SHARE_NONE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED | FILE_FLAGS_AND_ATTRIBUTES(0),
            None,
        )
    }
    .map_err(|e| format!("the Topcoat desktop helper is not running in this session: {e}"))?;
    let handle = Arc::new(Handle(pipe));
    let mut pid = 0u32;
    let server = unsafe { GetNamedPipeServerProcessId(pipe, &mut pid) }
        .ok()
        .and_then(|_| image_of(pid));
    if server.as_deref() != Some(own.as_str()) {
        return Err("the browser pipe is not served by the Topcoat desktop helper".into());
    }
    let io = Overlapped(handle);
    browser::relay(
        &browser,
        io::stdin(),
        io::stdout(),
        BufReader::new(io.clone()),
        io,
    )
    .map_err(|e| e.to_string())
}
