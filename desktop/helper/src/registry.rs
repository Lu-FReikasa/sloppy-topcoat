//! `registry` (#317): one key of the person's own hive (HKCU), for the node's `windows.registry`.
//! The node service cannot read that hive (D131 spike d), so it asks here. Only paths of the fixed
//! list `proto/windows/registry.json` are read (its HKCU keys, down to each key's depth), never one
//! with a part of its `never` list; the node walks, filters and caps the rest.

use serde::{Deserialize, Serialize};

const LIST_JSON: &str = include_str!("../../../proto/windows/registry.json");
/// The most values and subkey names of one key, and characters of one text, sent.
pub const MAX_VALUES: usize = 100;
pub const MAX_SUBKEYS: usize = 501;
pub const MAX_TEXT: usize = 600;
/// The most bytes a key may take on the wire, below the node's 512 KiB reply cap: a full count of
/// long names could pass it (as a window's tree could, #449), so subkeys, then values, are dropped
/// until the key fits.
pub const MAX_BYTES: usize = 384 << 10;

#[derive(Deserialize)]
struct ListFile {
    keys: Vec<ListKey>,
    never: Vec<String>,
}

#[derive(Deserialize)]
struct ListKey {
    hives: Vec<String>,
    paths: Vec<String>,
    depth: usize,
}

/// One value: `type` is string, number, strings, binary (data as hex) or other (data says what).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RegValue {
    pub name: String,
    #[serde(rename = "type")]
    pub kind: String,
    pub data: serde_json::Value,
}

/// One key: its values and the names of its subkeys.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct RegKey {
    pub values: Vec<RegValue>,
    pub subkeys: Vec<String>,
}

fn segments(path: &str) -> Vec<String> {
    path.split('\\')
        .filter(|s| !s.is_empty())
        .map(|s| s.to_lowercase())
        .collect()
}

/// Is this a path of HKCU that the list allows: one of its HKCU paths (`{param}` standing for one
/// part) or below it within the key's depth, and with no part of `never` in it?
pub fn allowed(path: &str) -> bool {
    let list: ListFile =
        serde_json::from_str(LIST_JSON).expect("proto/windows/registry.json is valid");
    let p = segments(path);
    if p.is_empty() || path.contains('/') || p.iter().any(|s| s == "." || s == "..") {
        return false;
    }
    let joined = format!("\\{}\\", p.join("\\"));
    if list
        .never
        .iter()
        .any(|n| joined.contains(&format!("\\{}\\", n.to_lowercase())))
    {
        return false;
    }
    list.keys
        .iter()
        .filter(|k| k.hives.iter().any(|h| h == "HKCU"))
        .any(|k| {
            k.paths.iter().any(|t| {
                let t = segments(t);
                p.len() >= t.len()
                    && p.len() - t.len() <= k.depth
                    && t.iter().zip(&p).all(|(a, b)| a == "{param}" || a == b)
            })
        })
}

/// Cuts a key to what is sent.
pub fn cap(mut k: RegKey) -> RegKey {
    k.values.truncate(MAX_VALUES);
    k.subkeys.truncate(MAX_SUBKEYS);
    for v in k.values.iter_mut() {
        v.name = cut(&v.name);
        match &mut v.data {
            serde_json::Value::String(s) => *s = cut(s),
            serde_json::Value::Array(a) => {
                a.truncate(20);
                for s in a.iter_mut() {
                    if let serde_json::Value::String(t) = s {
                        *t = cut(t);
                    }
                }
            }
            _ => {}
        }
    }
    for s in k.subkeys.iter_mut() {
        *s = cut(s);
    }
    let mut size = serde_json::to_vec(&k)
        .map(|v| v.len())
        .unwrap_or(usize::MAX);
    while size > MAX_BYTES {
        if let Some(s) = k.subkeys.pop() {
            size -= json_len(&s) + 1; // with its comma
        } else if let Some(v) = k.values.pop() {
            size -= json_len(&v) + 1;
        } else {
            break;
        }
    }
    k
}

/// The length of an item's JSON.
fn json_len<T: Serialize>(v: &T) -> usize {
    serde_json::to_vec(v).map(|b| b.len()).unwrap_or(0)
}

fn cut(s: &str) -> String {
    if s.chars().count() <= MAX_TEXT {
        return s.to_string();
    }
    s.chars().take(MAX_TEXT).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_listed_hkcu_keys_within_their_depth() {
        for ok in [
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            r"software\microsoft\windows\currentversion\run\",
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SomeApp",
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf\UserChoice",
            r"Software\Policies\Microsoft\Windows\Explorer",
            r"Control Panel\Desktop",
        ] {
            assert!(allowed(ok), "{ok} refused");
        }
        for bad in [
            "",
            r"Software",
            r"Software\Microsoft\Windows\CurrentVersion\Run\Deeper",
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\App\Deeper",
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf",
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf\OpenWithList",
            r"SYSTEM\CurrentControlSet\Services\Spooler", // HKLM only
            r"Software\Policies\Microsoft\Credentials\x",
            r"Software\Policies\Google\Chrome\User Data",
            r"Software\Microsoft\Windows\CurrentVersion\Run\..\..\Protect",
            "Control Panel/Desktop",
        ] {
            assert!(!allowed(bad), "{bad} allowed");
        }
    }

    #[test]
    fn a_key_is_cut_to_what_is_sent() {
        let k = RegKey {
            values: (0..MAX_VALUES + 5)
                .map(|i| RegValue {
                    name: format!("v{i}"),
                    kind: "string".into(),
                    data: serde_json::Value::String("x".repeat(MAX_TEXT + 7)),
                })
                .collect(),
            subkeys: (0..MAX_SUBKEYS + 3).map(|i| format!("k{i}")).collect(),
        };
        let k = cap(k);
        assert_eq!(k.values.len(), MAX_VALUES);
        assert_eq!(k.subkeys.len(), MAX_SUBKEYS);
        assert_eq!(k.values[0].data.as_str().unwrap().len(), MAX_TEXT);
    }

    #[test]
    fn a_key_is_cut_to_the_byte_cap() {
        let long = "ä".repeat(MAX_TEXT);
        let k = cap(RegKey {
            values: (0..MAX_VALUES)
                .map(|i| RegValue {
                    name: format!("v{i}"),
                    kind: "string".into(),
                    data: serde_json::Value::String(long.clone()),
                })
                .collect(),
            subkeys: (0..MAX_SUBKEYS).map(|i| format!("{i}{long}")).collect(),
        });
        assert!(serde_json::to_vec(&k).unwrap().len() <= MAX_BYTES);
        assert_eq!(k.values.len(), MAX_VALUES, "subkeys go first");
        assert!(k.subkeys.len() < MAX_SUBKEYS);
    }
}
