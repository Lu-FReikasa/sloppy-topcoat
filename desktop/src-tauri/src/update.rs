//! The client updates itself from the hub (D50): the page hands over the signed manifest of the
//! newest desktop release and then downloads the program. Nothing is run that was not signed with
//! a key built into this program (`TOPCOAT_UPDATE_KEYS` at build time, the public halves of
//! `topcoat-sign keygen`), so a hub that is wrong or taken over cannot put code on this machine.
//! The old program stays next to the new one as `<name>.old.exe`.
//!
//! UNVERIFIED on real hardware: the download inside WebView2, the swap and the restart.

use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
    time::{Duration, Instant},
};

use base64::{engine::general_purpose::STANDARD, Engine};
use ed25519_dalek::{Signature, VerifyingKey};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tauri::{webview::DownloadEvent, AppHandle, Manager};
use url::Url;

const PRODUCT: &str = "topcoat-desktop";
const CHANNEL: &str = "desktop";
const SIG_SCHEME: &str = "topcoat-sig-v1";
const SIGNED_PREFIX: &[u8] = b"topcoat-update-v1\n";
/// In front of the version inside the program. The release page reads it from the file the admin
/// picks, so nobody types a version that differs from the one built.
const MARKER_HEAD: &str = "TOPCOAT-DESKTOP-VERSION:";

/// The marker of this build (`…:0.3.0;`).
pub static MARKER: &str = concat!("TOPCOAT-DESKTOP-VERSION:", env!("CARGO_PKG_VERSION"), ";");

/// The public keys this build trusts; none switches updates off.
pub const KEYS: Option<&str> = option_env!("TOPCOAT_UPDATE_KEYS");

pub fn enabled() -> bool {
    KEYS.is_some_and(|k| !parse_keys(k).is_empty())
}

#[derive(Deserialize, Debug, Clone)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    format: u32,
    product: String,
    channel: String,
    pub version: String,
    os: String,
    arch: String,
    size: u64,
    sha256: String,
    #[allow(dead_code)]
    created: String,
}

fn parse_keys(text: &str) -> Vec<(String, VerifyingKey)> {
    text.split(',')
        .filter_map(|part| {
            let raw: [u8; 32] = STANDARD.decode(part.trim()).ok()?.try_into().ok()?;
            let id = Sha256::digest(raw)[..8]
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect();
            Some((id, VerifyingKey::from_bytes(&raw).ok()?))
        })
        .collect()
}

/// MAJOR.MINOR.PATCH[-pre] as something that sorts; a pre-release is older than its release.
fn version_key(v: &str) -> Option<(u64, u64, u64, bool, String)> {
    let (core, pre) = v.split_once('-').unwrap_or((v, ""));
    let mut n = core.split('.').map(|p| p.parse::<u64>().ok());
    let key = (
        n.next()??,
        n.next()??,
        n.next()??,
        pre.is_empty(),
        pre.to_string(),
    );
    n.next().is_none().then_some(key)
}

/// The manifest, if a trusted key signed exactly these bytes and it names a newer client for this
/// platform than `installed`.
pub fn check_manifest(
    keys: &str,
    manifest: &str,
    signature: &str,
    installed: &str,
) -> Result<Manifest, String> {
    let fields: Vec<&str> = signature.split_whitespace().collect();
    let [scheme, id, sig] = fields[..] else {
        return Err("the signature is malformed".into());
    };
    if scheme != SIG_SCHEME {
        return Err("the signature is malformed".into());
    }
    let sig = STANDARD
        .decode(sig)
        .ok()
        .and_then(|b| Signature::from_slice(&b).ok())
        .ok_or("the signature is malformed")?;
    let key = parse_keys(keys)
        .into_iter()
        .find(|(kid, _)| kid == id)
        .ok_or("signed with a key this client does not trust")?
        .1;
    let message = [SIGNED_PREFIX, manifest.as_bytes()].concat();
    key.verify_strict(&message, &sig)
        .map_err(|_| "the signature does not match the release")?;
    let m: Manifest = serde_json::from_str(manifest).map_err(|e| e.to_string())?;
    if m.format != 1 || m.product != PRODUCT || m.channel != CHANNEL {
        return Err("not a release of the desktop client".into());
    }
    if m.os != "windows" || m.arch != "amd64" {
        return Err("built for another platform".into());
    }
    let newer = match (version_key(&m.version), version_key(installed)) {
        (Some(new), Some(old)) => new > old,
        _ => false,
    };
    if !newer {
        return Err(format!("{} is not newer than {installed}", m.version));
    }
    Ok(m)
}

const WRONG_DOWNLOAD: &str = "the download does not match the release";

/// The downloaded program is the one the manifest describes, and says the same version itself
/// (else the client would offer the same update again after every restart).
pub fn check_program(m: &Manifest, bytes: &[u8]) -> Result<(), String> {
    let sum: String = Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    if bytes.len() as u64 != m.size || sum != m.sha256 {
        return Err(WRONG_DOWNLOAD.into());
    }
    let marker = format!("{MARKER_HEAD}{};", m.version);
    if !bytes.windows(marker.len()).any(|w| w == marker.as_bytes()) {
        return Err("the program is not the version the release names".into());
    }
    Ok(())
}

fn old_path(current: &Path) -> PathBuf {
    current.with_extension("old.exe")
}

/// Puts the checked bytes where `current` is; the program there becomes `<name>.old.exe`. They
/// are written here and not copied from the download: what was checked is what runs, whatever
/// happens to that file meanwhile, and Windows' "from the internet" mark on a download does not
/// come along. The new program is complete on the disk before the old one is moved (Windows lets
/// a running program be renamed, not overwritten), and when it cannot go there, the old one goes
/// back.
pub fn swap(current: &Path, program: &[u8]) -> Result<(), String> {
    let new = current.with_extension("new.exe");
    let _ = fs::remove_file(&new);
    let written = fs::File::create_new(&new).and_then(|mut f| {
        f.write_all(program)?;
        f.sync_all()
    });
    let moved = written
        .map_err(|e| format!("the new program could not be written: {e}"))
        .and_then(|()| {
            fs::rename(current, old_path(current))
                .map_err(|e| format!("the old program could not be moved: {e}"))
        });
    if let Err(e) = moved {
        let _ = fs::remove_file(&new);
        return Err(e);
    }
    if let Err(e) = fs::rename(&new, current) {
        let _ = fs::remove_file(&new);
        put_back(current)?;
        return Err(format!("the new program could not be put in place: {e}"));
    }
    Ok(())
}

/// The program that `swap` moved away goes back to its place.
fn put_back(current: &Path) -> Result<(), String> {
    let old = old_path(current);
    fs::rename(&old, current).map_err(|e| format!("the old program is at {old:?}: {e}"))
}

/// The release a window announced and whose program it is about to download.
struct Announced {
    from: String,
    manifest: Manifest,
    at: Instant,
    /// the download that was taken as the program
    url: Option<Url>,
}

/// How long after the announcement the download may start. A page whose own request for the
/// program failed starts none, and a later file of that window must not be taken for it.
const ANNOUNCED_FOR: Duration = Duration::from_secs(300);

impl Announced {
    /// Whether the download that starts now is the program; only one is.
    fn takes(&mut self, hub: &Url, label: &str, url: &Url, now: Instant) -> bool {
        let yes = self.url.is_none()
            && self.from == label
            && now.saturating_duration_since(self.at) <= ANNOUNCED_FOR
            && is_the_program(hub, url);
        if yes {
            self.url = Some(url.clone());
        }
        yes
    }
}

static EXPECTED: Mutex<Option<Announced>> = Mutex::new(None);
const AFTER: &str = "--after-update=";
/// The screens whose overlay was up when the client replaced itself.
const REOPEN: &str = "--reopen=";

fn expected() -> std::sync::MutexGuard<'static, Option<Announced>> {
    EXPECTED.lock().unwrap_or_else(|e| e.into_inner())
}

/// The page in window `from` announces an update: checked before anything is downloaded.
pub fn expect(from: &str, manifest: &str, signature: &str, installed: &str) -> Result<(), String> {
    let manifest = check_manifest(KEYS.unwrap_or(""), manifest, signature, installed)?;
    *expected() = Some(Announced {
        from: from.to_string(),
        manifest,
        at: Instant::now(),
        url: None,
    });
    Ok(())
}

/// The page hands the download over as a blob of the hub's own page: no other download of the
/// window is touched.
fn is_the_program(hub: &Url, url: &Url) -> bool {
    url.scheme() == "blob"
        && Url::parse(url.path()).is_ok_and(|inner| inner.origin() == hub.origin())
}

fn staged_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app.path().app_local_data_dir().map_err(|e| e.to_string())?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir.join("update.download"))
}

pub fn on_download(app: &AppHandle, hub: &Url, label: &str, event: DownloadEvent<'_>) -> bool {
    let starts = |url: &Url| {
        expected()
            .as_mut()
            .is_some_and(|a| a.takes(hub, label, url, Instant::now()))
    };
    let ended = |url: &Url| {
        expected()
            .as_ref()
            .is_some_and(|a| a.url.as_ref() == Some(url))
    };
    match event {
        DownloadEvent::Requested { url, destination } if starts(&url) => {
            match staged_path(app) {
                Ok(path) => {
                    let _ = fs::remove_file(&path); // left by a client that was closed meanwhile
                    *destination = path;
                    true
                }
                Err(e) => {
                    expected().take();
                    crate::overlay::report(app, label, "update", Err(e));
                    false
                }
            }
        }
        DownloadEvent::Finished { url, success, .. } if ended(&url) => {
            let Some(a) = expected().take() else {
                return true;
            };
            let result = if success {
                install(app, &a.manifest)
            } else {
                Err("the download failed".into())
            };
            if result.is_err() {
                crate::overlay::report(app, label, "update", result);
            }
            true
        }
        _ => true,
    }
}

/// The downloaded program, checked. A file of another size is not read into memory at all.
fn read_program(m: &Manifest, staged: &Path) -> Result<Vec<u8>, String> {
    if fs::metadata(staged).map_err(|e| e.to_string())?.len() != m.size {
        return Err(WRONG_DOWNLOAD.into());
    }
    let bytes = fs::read(staged).map_err(|e| e.to_string())?;
    check_program(m, &bytes)?;
    Ok(bytes)
}

fn install(app: &AppHandle, m: &Manifest) -> Result<(), String> {
    let staged = staged_path(app)?;
    let read = read_program(m, &staged);
    let _ = fs::remove_file(&staged); // read or refused: of no use any more
    let current = std::env::current_exe().map_err(|e| e.to_string())?;
    swap(&current, &read?)?;
    let started = std::process::Command::new(&current)
        .arg(format!("{AFTER}{}", std::process::id()))
        .arg(format!(
            "{REOPEN}{}",
            crate::overlay::shown_labels(app).join(",")
        ))
        .spawn();
    let child = match started {
        Ok(child) => child,
        Err(e) => {
            put_back(&current)?;
            return Err(format!("the new program did not start: {e}"));
        }
    };
    // the person's click was here: the new client may take the keyboard with its overlay
    #[cfg(windows)]
    // SAFETY: a plain call with the id of the process just started
    unsafe {
        let _ = windows::Win32::UI::WindowsAndMessaging::AllowSetForegroundWindow(child.id());
    }
    #[cfg(not(windows))]
    let _ = child;
    app.exit(0);
    Ok(())
}

/// Whether this start replaces a client that updated itself, and on which screens its overlay
/// was up (none named: a client before 0.3.2 started this one). A start by hand or by the
/// autostart is neither, and stays quiet in the tray.
pub fn reopen_after_update(args: impl Iterator<Item = String>) -> Option<Vec<String>> {
    let args: Vec<String> = args.collect();
    args.iter().any(|a| a.starts_with(AFTER)).then(|| {
        args.iter()
            .find_map(|a| a.strip_prefix(REOPEN))
            .unwrap_or("")
            .split(',')
            .filter(|l| !l.is_empty())
            .map(String::from)
            .collect()
    })
}

pub fn wait_for_the_old_client(args: impl Iterator<Item = String>) {
    let mut args = args;
    let Some(pid) = args.find_map(|a| a.strip_prefix(AFTER)?.parse::<u32>().ok()) else {
        return;
    };
    #[cfg(windows)]
    {
        use windows::Win32::{
            Foundation::CloseHandle,
            System::Threading::{OpenProcess, WaitForSingleObject, PROCESS_SYNCHRONIZE},
        };
        // SAFETY: plain calls on a handle that is opened and closed here
        unsafe {
            if let Ok(old) = OpenProcess(PROCESS_SYNCHRONIZE, false, pid) {
                WaitForSingleObject(old, 15_000);
                let _ = CloseHandle(old);
            }
        }
    }
    #[cfg(not(windows))]
    let _ = pid;
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};

    fn signed(version: &str, program: &[u8]) -> (String, String, String) {
        let key = SigningKey::from_bytes(&[7; 32]);
        let public = key.verifying_key().to_bytes();
        let sum: String = Sha256::digest(program)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        let manifest = format!(
            r#"{{"format":1,"product":"topcoat-desktop","channel":"desktop","version":"{version}","os":"windows","arch":"amd64","size":{},"sha256":"{sum}","created":"2026-10-07T20:00:00Z"}}"#,
            program.len()
        );
        let message = [SIGNED_PREFIX, manifest.as_bytes()].concat();
        let id: String = Sha256::digest(public)[..8]
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        let line = format!(
            "{SIG_SCHEME} {id} {}",
            STANDARD.encode(key.sign(&message).to_bytes())
        );
        (STANDARD.encode(public), manifest, line)
    }

    #[test]
    fn only_a_newer_release_signed_by_a_trusted_key_is_taken() {
        let program = b"MZ TOPCOAT-DESKTOP-VERSION:0.3.0; rest";
        let (keys, manifest, sig) = signed("0.3.0", program);
        let m = check_manifest(&keys, &manifest, &sig, "0.2.2").unwrap();
        check_program(&m, program).unwrap();
        assert!(check_manifest(&keys, &manifest, &sig, "0.3.0").is_err());
        assert!(check_manifest(&keys, &manifest, &sig, "0.10.0").is_err());
        assert!(check_manifest("", &manifest, &sig, "0.2.2").is_err());
        let tampered = manifest.replace("0.3.0", "0.4.0");
        assert!(check_manifest(&keys, &tampered, &sig, "0.2.2").is_err());
        assert!(check_program(&m, b"something else").is_err());
    }

    #[test]
    fn a_program_that_names_another_version_is_refused() {
        let program = b"MZ TOPCOAT-DESKTOP-VERSION:0.2.2; rest";
        let (keys, manifest, sig) = signed("0.3.0", program);
        let m = check_manifest(&keys, &manifest, &sig, "0.2.2").unwrap();
        assert!(check_program(&m, program).is_err());
    }

    fn folder(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("topcoat-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn names(dir: &Path) -> Vec<String> {
        let mut n: Vec<String> = fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        n.sort();
        n
    }

    #[test]
    fn the_swap_keeps_the_old_program_and_it_can_go_back() {
        let dir = folder("swap");
        let cur = dir.join("client.exe");
        fs::write(&cur, "old").unwrap();
        fs::write(dir.join("client.old.exe"), "older").unwrap();
        fs::write(dir.join("client.new.exe"), "half a program").unwrap();
        swap(&cur, b"new").unwrap();
        assert_eq!(fs::read_to_string(&cur).unwrap(), "new");
        assert_eq!(names(&dir), ["client.exe", "client.old.exe"]);
        put_back(&cur).unwrap();
        assert_eq!(fs::read_to_string(&cur).unwrap(), "old");
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_swap_that_fails_leaves_the_program_where_it_was() {
        let dir = folder("swap-fails");
        let cur = dir.join("client.exe");
        fs::write(&cur, "old").unwrap();
        // the old program cannot be moved: a folder is in the way
        fs::create_dir_all(dir.join("client.old.exe/x")).unwrap();
        assert!(swap(&cur, b"new").is_err());
        assert_eq!(fs::read_to_string(&cur).unwrap(), "old");
        assert_eq!(names(&dir), ["client.exe", "client.old.exe"]);
        // the new program cannot be written
        fs::create_dir_all(dir.join("client.new.exe/x")).unwrap();
        assert!(swap(&cur, b"new").is_err());
        assert_eq!(fs::read_to_string(&cur).unwrap(), "old");
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_download_that_is_not_the_program_is_refused() {
        let dir = folder("read");
        let program = b"MZ TOPCOAT-DESKTOP-VERSION:0.3.0; rest";
        let (keys, manifest, sig) = signed("0.3.0", program);
        let m = check_manifest(&keys, &manifest, &sig, "0.2.2").unwrap();
        let staged = dir.join("staged");
        assert!(read_program(&m, &staged).is_err());
        fs::write(&staged, program).unwrap();
        assert_eq!(read_program(&m, &staged).unwrap(), program);
        fs::write(&staged, [&program[..], b"!"].concat()).unwrap();
        assert!(read_program(&m, &staged).is_err());
        let mut other = program.to_vec();
        other[0] = b'X';
        fs::write(&staged, other).unwrap();
        assert!(read_program(&m, &staged).is_err());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn only_the_first_download_soon_after_the_announcement_is_the_program() {
        let u = |s: &str| Url::parse(s).unwrap();
        let hub = u("https://hub.example.lan/");
        let blob = u("blob:https://hub.example.lan/1f0c");
        let (keys, manifest, sig) = signed("0.3.0", b"x");
        let at = Instant::now();
        let announced = || Announced {
            from: "overlay".into(),
            manifest: check_manifest(&keys, &manifest, &sig, "0.2.2").unwrap(),
            at,
            url: None,
        };
        let mut a = announced();
        assert!(!a.takes(&hub, "another", &blob, at));
        assert!(a.takes(&hub, "overlay", &blob, at + Duration::from_secs(5)));
        let export = u("blob:https://hub.example.lan/2a1b");
        assert!(!a.takes(&hub, "overlay", &export, at + Duration::from_secs(6)));
        let late = at + ANNOUNCED_FOR + Duration::from_secs(1);
        assert!(!announced().takes(&hub, "overlay", &blob, late));
    }

    #[test]
    fn only_a_start_after_an_update_opens_the_overlay() {
        let args = |a: &[&str]| reopen_after_update(a.iter().map(|s| s.to_string()));
        assert_eq!(args(&["client.exe"]), None);
        assert_eq!(args(&["client.exe", "--reopen=overlay-1"]), None);
        // started by a client before 0.3.2: it names no screen
        assert_eq!(args(&["client.exe", "--after-update=7"]), Some(vec![]));
        assert_eq!(
            args(&[
                "client.exe",
                "--after-update=7",
                "--reopen=overlay-1,overlay-2"
            ]),
            Some(vec!["overlay-1".into(), "overlay-2".into()])
        );
    }

    #[test]
    fn only_a_blob_of_the_hubs_page_is_the_program() {
        let u = |s: &str| Url::parse(s).unwrap();
        let hub = u("https://hub.example.lan:8443/");
        assert!(is_the_program(
            &hub,
            &u("blob:https://hub.example.lan:8443/1f0c")
        ));
        assert!(!is_the_program(&hub, &u("blob:https://example.org/1f0c")));
        assert!(!is_the_program(
            &hub,
            &u("https://hub.example.lan:8443/x.exe")
        ));
    }

    #[test]
    fn the_marker_names_the_version_the_client_reports() {
        let conf: serde_json::Value =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        assert_eq!(
            MARKER,
            format!("{MARKER_HEAD}{};", conf["version"].as_str().unwrap())
        );
    }
}
