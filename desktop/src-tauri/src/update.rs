//! The client updates itself from the hub (D50): the page hands over the signed manifest of the
//! newest desktop release and then downloads the program. Nothing is run that was not signed with
//! a key built into this program (`TOPCOAT_UPDATE_KEYS` at build time, the public halves of
//! `topcoat-sign keygen`), so a hub that is wrong or taken over cannot put code on this machine.
//! The old program stays next to the new one as `<name>.old.exe`.

use std::{
    fs,
    path::{Path, PathBuf},
    sync::Mutex,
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

/// The downloaded program is the one the manifest describes, and says the same version itself
/// (else the client would offer the same update again after every restart).
pub fn check_program(m: &Manifest, bytes: &[u8]) -> Result<(), String> {
    let sum: String = Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    if bytes.len() as u64 != m.size || sum != m.sha256 {
        return Err("the download does not match the release".into());
    }
    let marker = format!("{MARKER_HEAD}{};", m.version);
    if !bytes.windows(marker.len()).any(|w| w == marker.as_bytes()) {
        return Err("the program is not the version the release names".into());
    }
    Ok(())
}

/// Puts `staged` where `current` is. Windows lets a running program be renamed, not overwritten.
/// When the new one cannot be put there, the old one goes back.
pub fn swap(current: &Path, staged: &Path) -> Result<(), String> {
    let old: PathBuf = current.with_extension("old.exe");
    let _ = fs::remove_file(&old);
    fs::rename(current, &old).map_err(|e| format!("the old program could not be moved: {e}"))?;
    // copy, not rename: the staging folder may be on another drive
    if let Err(e) = fs::copy(staged, current) {
        let _ = fs::remove_file(current);
        fs::rename(&old, current).map_err(|e| format!("the old program is at {old:?}: {e}"))?;
        return Err(format!("the new program could not be put in place: {e}"));
    }
    let _ = fs::remove_file(staged);
    Ok(())
}

/// The release a window announced and whose program it is about to download.
static EXPECTED: Mutex<Option<(String, Manifest)>> = Mutex::new(None);
const AFTER: &str = "--after-update=";

fn expected() -> std::sync::MutexGuard<'static, Option<(String, Manifest)>> {
    EXPECTED.lock().unwrap_or_else(|e| e.into_inner())
}

/// The page in window `from` announces an update: checked before anything is downloaded.
pub fn expect(from: &str, manifest: &str, signature: &str, installed: &str) -> Result<(), String> {
    let m = check_manifest(KEYS.unwrap_or(""), manifest, signature, installed)?;
    *expected() = Some((from.to_string(), m));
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
    let announced = |url: &Url| {
        is_the_program(hub, url) && expected().as_ref().is_some_and(|(from, _)| from == label)
    };
    match event {
        DownloadEvent::Requested { url, destination } if announced(&url) => {
            match staged_path(app) {
                Ok(path) => {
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
        DownloadEvent::Finished { url, success, .. } if announced(&url) => {
            let Some((_, m)) = expected().take() else {
                return true;
            };
            let result = if success {
                install(app, &m)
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

fn install(app: &AppHandle, m: &Manifest) -> Result<(), String> {
    let staged = staged_path(app)?;
    let bytes = fs::read(&staged).map_err(|e| e.to_string())?;
    check_program(m, &bytes)?;
    let current = std::env::current_exe().map_err(|e| e.to_string())?;
    swap(&current, &staged)?;
    std::process::Command::new(&current)
        .arg(format!("{AFTER}{}", std::process::id()))
        .spawn()
        .map_err(|e| format!("installed, but it did not start: {e}"))?;
    app.exit(0);
    Ok(())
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

    #[test]
    fn the_swap_keeps_the_old_program_and_restores_it_on_failure() {
        let dir = std::env::temp_dir().join(format!("topcoat-swap-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let (cur, new) = (dir.join("client.exe"), dir.join("staged"));
        fs::write(&cur, "old").unwrap();
        fs::write(&new, "new").unwrap();
        swap(&cur, &new).unwrap();
        assert_eq!(fs::read_to_string(&cur).unwrap(), "new");
        assert_eq!(
            fs::read_to_string(dir.join("client.old.exe")).unwrap(),
            "old"
        );
        assert!(swap(&cur, &dir.join("missing")).is_err());
        assert_eq!(fs::read_to_string(&cur).unwrap(), "new");
        fs::remove_dir_all(&dir).unwrap();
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
