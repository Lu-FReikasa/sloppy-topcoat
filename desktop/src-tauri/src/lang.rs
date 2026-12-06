// The client's own texts (tray menu) in English or German, like the pages of desktop/ui pick theirs
// from the browser language (CLAUDE.md: English by default, German supported). The hub keeps the
// person's language, but the tray is built before any hub is reached, so the system's language
// decides here.

/// Whether a language tag such as "de-AT", "de_DE.UTF-8" or "en-US" names German.
#[cfg_attr(windows, allow(dead_code))] // Windows asks for a language id instead
pub fn is_german(tag: &str) -> bool {
    let base = tag.trim().split(['-', '_', '.', '@']).next().unwrap_or("");
    base.eq_ignore_ascii_case("de")
}

/// The texts of the tray menu: choose a program, arrange the windows, quit.
pub struct TrayTexts {
    pub open: &'static str,
    pub arrange: &'static str,
    pub quit: &'static str,
}

pub fn tray_texts(german: bool) -> TrayTexts {
    if german {
        TrayTexts {
            open: "Programm wählen",
            arrange: "Fenster anordnen",
            quit: "Beenden",
        }
    } else {
        TrayTexts {
            open: "Choose a program",
            arrange: "Arrange windows",
            quit: "Quit",
        }
    }
}

/// Whether the system speaks German: the user's UI language on Windows, the locale variables
/// elsewhere (LC_ALL, LC_MESSAGES, LANG, the first one set).
pub fn system_is_german() -> bool {
    #[cfg(windows)]
    {
        // a LANGID: the low 10 bits are the primary language, 0x07 is German
        let id = unsafe { windows::Win32::Globalization::GetUserDefaultUILanguage() };
        id & 0x3ff == 0x07
    }
    #[cfg(not(windows))]
    {
        ["LC_ALL", "LC_MESSAGES", "LANG"]
            .iter()
            .filter_map(|k| std::env::var(k).ok())
            .find(|v| !v.is_empty())
            .is_some_and(|v| is_german(&v))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn german_tags_are_recognised_and_others_are_not() {
        for tag in ["de", "de-AT", "de_DE.UTF-8", "DE-ch", "de@euro"] {
            assert!(is_german(tag), "{tag}");
        }
        for tag in ["", "en", "en-US", "C.UTF-8", "deu", "nl-BE", "POSIX"] {
            assert!(!is_german(tag), "{tag}");
        }
    }

    #[test]
    fn the_tray_speaks_english_by_default_and_german_when_asked() {
        assert_eq!(tray_texts(false).quit, "Quit");
        assert_eq!(tray_texts(true).quit, "Beenden");
        assert_eq!(tray_texts(true).open, "Programm wählen");
        assert_eq!(tray_texts(false).arrange, "Arrange windows");
    }
}
