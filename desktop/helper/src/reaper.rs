//! `reaper`: what the node's `desktop.reaper` needs of the person's REAPER folder
//! (`%APPDATA%\REAPER`). Only two fixed files are opened, and of them only the lines the node
//! reads; of three folders only the names. The licence file (`reaper-reginfo2.ini`) is never
//! touched. Nothing is written.

use std::fs;
use std::io::{ErrorKind, Read};
use std::path::Path;

use serde::{Deserialize, Serialize};

const SETTINGS_FILE: &str = "REAPER.ini";
const PLUGIN_FILE: &str = "reaper-vstplugins64.ini";
/// The most bytes read of a file.
const MAX_FILE: u64 = 8 << 20;
/// The most bytes of each text sent: with the names below it stays under the node's 512 KiB reply.
const MAX_TEXT: usize = 192 << 10;
/// The most names of one folder, and characters of one name.
const MAX_NAMES: usize = 200;
const MAX_NAME: usize = 200;

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ReaperFiles {
    /// The `[reaper]` and `[Recent]` lines the node reads, nothing else of `REAPER.ini`.
    pub settings: String,
    /// The `[vstcache]` section of the VST cache.
    pub plugins: String,
    pub themes: Vec<String>,
    pub user_plugins: Vec<String>,
    pub scripts: Vec<String>,
    /// A cap left something out.
    #[serde(skip_serializing_if = "std::ops::Not::not", default)]
    pub truncated: bool,
}

/// Reads the folder; `None` when there is no `REAPER.ini` (REAPER is not installed for this person).
pub fn read(dir: &Path) -> Result<Option<ReaperFiles>, String> {
    let Some(ini) = text(&dir.join(SETTINGS_FILE))? else {
        return Ok(None);
    };
    let mut out = ReaperFiles::default();
    let mut cut = false;
    out.settings = lines(&ini, &mut cut, |section, line| {
        let key = line
            .split_once('=')
            .map(|(k, _)| k.trim().to_ascii_lowercase());
        let Some(key) = key else { return false };
        match section {
            "reaper" => matches!(key.as_str(), "lastthemefn5" | "defsavepath" | "vstpath64"),
            "recent" => key
                .strip_prefix("recent")
                .is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit())),
            _ => false,
        }
    });
    if let Some(cache) = text(&dir.join(PLUGIN_FILE))? {
        out.plugins = lines(&cache, &mut cut, |section, _| section == "vstcache");
    }
    out.themes = names(&dir.join("ColorThemes"), &mut cut, |n| {
        let n = n.to_ascii_lowercase();
        n.ends_with(".reapertheme") || n.ends_with(".reaperthemezip")
    });
    out.user_plugins = names(&dir.join("UserPlugins"), &mut cut, |_| true);
    out.scripts = names(&dir.join("Scripts"), &mut cut, |_| true);
    out.truncated = cut;
    Ok(Some(out))
}

/// A file's text, `None` when it is not there. A link is not followed: only the file of this name
/// in REAPER's folder is meant.
fn text(path: &Path) -> Result<Option<String>, String> {
    let name = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned();
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("{name}: {e}")),
    };
    if !meta.is_file() {
        return Err(format!("{name} is not a plain file"));
    }
    if meta.len() > MAX_FILE {
        return Err(format!("{name} is too large"));
    }
    let mut bytes = Vec::new();
    fs::File::open(path)
        .and_then(|f| f.take(MAX_FILE).read_to_end(&mut bytes))
        .map_err(|e| format!("{name}: {e}"))?;
    Ok(Some(String::from_utf8_lossy(&bytes).into_owned()))
}

/// The section headers and the lines `keep` wants (it gets the section in lower case), up to the
/// text cap.
fn lines(text: &str, cut: &mut bool, keep: impl Fn(&str, &str) -> bool) -> String {
    let mut out = String::new();
    let mut section = String::new();
    let mut written = String::new();
    for line in text.trim_start_matches('\u{feff}').lines() {
        let line = line.trim();
        if let Some(name) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            section = name.to_ascii_lowercase();
            continue;
        }
        if !keep(&section, line) {
            continue;
        }
        if out.len() + line.len() + section.len() + 4 > MAX_TEXT {
            *cut = true;
            break;
        }
        if written != section {
            out.push_str(&format!("[{section}]\n"));
            written.clone_from(&section);
        }
        out.push_str(line);
        out.push('\n');
    }
    out
}

/// The sorted names in a folder that `keep` wants; none when the folder is not there.
fn names(dir: &Path, cut: &mut bool, keep: impl Fn(&str) -> bool) -> Vec<String> {
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut out: Vec<String> = entries
        .filter_map(Result::ok)
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .filter(|n| keep(n))
        .collect();
    out.sort_by_key(|n| n.to_lowercase());
    if out.len() > MAX_NAMES {
        *cut = true;
        out.truncate(MAX_NAMES);
    }
    for n in &mut out {
        if n.chars().count() > MAX_NAME {
            *n = n.chars().take(MAX_NAME).collect();
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Dir(std::path::PathBuf);

    impl Dir {
        fn new(name: &str) -> Self {
            let p = std::env::temp_dir().join(format!("tc-reaper-{}-{name}", std::process::id()));
            let _ = fs::remove_dir_all(&p);
            fs::create_dir_all(&p).unwrap();
            Dir(p)
        }
        fn write(&self, path: &str, text: &str) {
            let p = self.0.join(path);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(p, text).unwrap();
        }
    }

    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn only_the_lines_the_node_reads_and_only_names_leave_the_folder() {
        let d = Dir::new("lines");
        d.write(
            SETTINGS_FILE,
            "\u{feff}[REAPER]\r\nlastthemefn5=t\r\nsecret=no\r\n[other]\r\nvstpath64=no\r\n[Recent]\r\nrecent01=a\r\nrecentx=no\r\n",
        );
        d.write(
            PLUGIN_FILE,
            "[xvst3_compat]\nx=1\n[vstcache]\na.dll=01,1,A\n",
        );
        d.write("ColorThemes/b.ReaperThemeZip", "");
        d.write("ColorThemes/A.ReaperTheme", "");
        d.write("ColorThemes/readme.txt", "");
        d.write("UserPlugins/reaper_reapack-x64.dll", "");
        d.write("Scripts/Cockos/x.lua", "");
        d.write("reaper-reginfo2.ini", "licence");
        let got = read(&d.0).unwrap().unwrap();
        assert_eq!(
            got.settings,
            "[reaper]\nlastthemefn5=t\n[recent]\nrecent01=a\n"
        );
        assert_eq!(got.plugins, "[vstcache]\na.dll=01,1,A\n");
        assert_eq!(got.themes, ["A.ReaperTheme", "b.ReaperThemeZip"]);
        assert_eq!(got.user_plugins, ["reaper_reapack-x64.dll"]);
        assert_eq!(got.scripts, ["Cockos"]);
        assert!(!got.truncated);
        assert!(!serde_json::to_string(&got).unwrap().contains("licence"));
    }

    #[test]
    fn no_settings_file_is_no_reaper_and_a_long_cache_is_cut() {
        let d = Dir::new("cut");
        assert_eq!(read(&d.0), Ok(None));
        d.write(SETTINGS_FILE, "");
        d.write(
            PLUGIN_FILE,
            &format!("[vstcache]\n{}", "a.dll=01,1,A\n".repeat(MAX_TEXT / 8)),
        );
        let got = read(&d.0).unwrap().unwrap();
        assert!(got.truncated && got.plugins.len() <= MAX_TEXT);
    }

    #[cfg(unix)]
    #[test]
    fn a_link_in_the_place_of_a_file_is_not_followed() {
        let d = Dir::new("link");
        d.write("elsewhere", "[reaper]\nlastthemefn5=no\n");
        std::os::unix::fs::symlink(d.0.join("elsewhere"), d.0.join(SETTINGS_FILE)).unwrap();
        assert!(read(&d.0).is_err());
    }
}
