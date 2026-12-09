//! What can go wrong in a command the program selector calls (#517). The selector gets a stable
//! code and shows its own English or German text for it (`ui/selector.js`, the table beside its
//! other texts); the English text here is what the log and the overlay's reports show. A code the
//! selector does not know falls back to that text.

use std::fmt;

use serde::Serialize;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClientError {
    /// client.json names no hub yet.
    HubMissing,
    /// The hub address is not a web address (the parser's reason).
    HubInvalid(String),
    /// All hub traffic is encrypted (D11): plain HTTP only with an explicit opt-in.
    HubNotHttps,
    /// The key names no program of the hub.
    NotAProgram,
    /// client.json could not be written (the system's reason).
    NotSaved(String),
    /// The program's window could not be built (the system's reason).
    WindowFailed(String),
}

impl ClientError {
    pub fn code(&self) -> &'static str {
        match self {
            Self::HubMissing => "hub_missing",
            Self::HubInvalid(_) => "hub_invalid",
            Self::HubNotHttps => "hub_not_https",
            Self::NotAProgram => "not_a_program",
            Self::NotSaved(_) => "not_saved",
            Self::WindowFailed(_) => "window_failed",
        }
    }

    /// The system's own reason, if there is one (shown after the selector's text).
    fn detail(&self) -> &str {
        match self {
            Self::HubInvalid(d) | Self::NotSaved(d) | Self::WindowFailed(d) => d,
            _ => "",
        }
    }
}

impl fmt::Display for ClientError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::HubMissing => f.write_str("no hub address set"),
            Self::HubInvalid(d) => write!(f, "not a web address: {d}"),
            Self::HubNotHttps => f.write_str("the hub address must start with https://"),
            Self::NotAProgram => f.write_str("not a program"),
            Self::NotSaved(d) => write!(f, "the address could not be saved: {d}"),
            Self::WindowFailed(d) => write!(f, "the window could not open: {d}"),
        }
    }
}

/// Functions that answer with a plain text (the overlay's reports) keep using `?`.
impl From<ClientError> for String {
    fn from(e: ClientError) -> Self {
        e.to_string()
    }
}

/// What a selector command answers with when it fails: `{code, detail, message}`.
#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct SelectorError {
    pub code: &'static str,
    pub detail: String,
    /// The English text, for a selector that does not know the code.
    pub message: String,
}

impl From<ClientError> for SelectorError {
    fn from(e: ClientError) -> Self {
        Self {
            code: e.code(),
            detail: e.detail().to_string(),
            message: e.to_string(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every code a selector command can answer with: `ui/selector.js` must have an English and a
    /// German text for each (the test below reads that file).
    const CODES: [&str; 6] = [
        "hub_missing",
        "hub_invalid",
        "hub_not_https",
        "not_a_program",
        "not_saved",
        "window_failed",
    ];

    fn every_error() -> [ClientError; 6] {
        [
            ClientError::HubMissing,
            ClientError::HubInvalid("relative URL without a base".into()),
            ClientError::HubNotHttps,
            ClientError::NotAProgram,
            ClientError::NotSaved("access denied".into()),
            ClientError::WindowFailed("no display".into()),
        ]
    }

    #[test]
    fn every_error_has_its_own_listed_code() {
        let codes: Vec<&str> = every_error().iter().map(ClientError::code).collect();
        assert_eq!(codes, CODES);
    }

    #[test]
    fn the_selector_has_an_english_and_a_german_text_for_every_code() {
        let selector = include_str!("../../ui/selector.js");
        for code in CODES {
            let texts = selector.matches(&format!("{code}:")).count();
            assert_eq!(
                texts, 2,
                "{code}: {texts} texts in ui/selector.js, want en + de"
            );
        }
    }

    #[test]
    fn the_selector_gets_the_code_the_reason_and_an_english_fallback() {
        let e: SelectorError = ClientError::NotSaved("access denied".into()).into();
        assert_eq!(
            serde_json::to_value(&e).unwrap(),
            serde_json::json!({
                "code": "not_saved",
                "detail": "access denied",
                "message": "the address could not be saved: access denied",
            })
        );
        let plain: SelectorError = ClientError::HubNotHttps.into();
        assert_eq!(plain.detail, "");
        assert_eq!(plain.message, "the hub address must start with https://");
    }
}
