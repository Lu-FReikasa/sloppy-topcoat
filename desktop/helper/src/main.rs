//! topcoat-desktop-helper (D131): runs in the person's session, started at logon by the scheduled
//! task `topcoat-node-desktop`, and answers the topcoat-node service over the named pipe
//! `\\.\pipe\topcoat-node-desktop-<session>`, which only the service's SID may open. It reads
//! which windows are open and which element has the focus; it changes nothing and opens no port.
#![cfg_attr(windows, windows_subsystem = "windows")]

mod browser;
#[cfg(windows)]
mod browser_win;
mod capture;
#[cfg(windows)]
mod capture_win;
#[cfg(any(windows, test))]
mod focus_read;
mod guide;
#[cfg(windows)]
mod guide_win;
#[cfg(any(windows, test))]
mod private_walk;
mod protocol;
mod reaper;
mod registry;
mod rules;
#[cfg(any(windows, test))]
mod tree_read;
#[cfg(windows)]
mod win;

/// A virtual service account's SID: S-1-5-80 and five numbers.
fn valid_service_sid(s: &str) -> bool {
    let parts: Vec<&str> = s.split('-').collect();
    parts.len() == 9
        && parts[..4] == ["S", "1", "5", "80"]
        && parts[4..]
            .iter()
            .all(|p| !p.is_empty() && p.len() <= 10 && p.bytes().all(|b| b.is_ascii_digit()))
}

fn service_sid(args: &[String]) -> Result<String, String> {
    match args {
        [flag, sid] if flag == "--service-sid" && valid_service_sid(sid) => Ok(sid.clone()),
        _ => Err("usage: topcoat-desktop-helper --service-sid S-1-5-80-…".into()),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // spike (e) of #318: one guide from a file, without the node (see desktop/helper/spike/)
    if let [flag, plan] = args.as_slice() {
        if flag == "--try-guide" {
            #[cfg(windows)]
            {
                if let Err(e) = guide_win::try_guide(plan) {
                    let _ = std::fs::write(format!("{plan}.error.txt"), &e);
                    std::process::exit(1);
                }
                return;
            }
            #[cfg(not(windows))]
            {
                let _ = plan;
                eprintln!("topcoat-desktop-helper runs on Windows only");
                std::process::exit(1);
            }
        }
    }
    // started by a browser as its native messaging host (#322): the first argument is the
    // calling extension's origin; it only relays to the helper of this session
    if args.first().is_some_and(|a| browser::extension_origin(a)) {
        #[cfg(windows)]
        {
            if let Err(e) = browser_win::host(&args) {
                eprintln!("topcoat-desktop-helper (browser host): {e}");
                std::process::exit(1);
            }
            return;
        }
        #[cfg(not(windows))]
        {
            eprintln!("topcoat-desktop-helper runs on Windows only");
            std::process::exit(1);
        }
    }
    let sid = match service_sid(&args) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    #[cfg(windows)]
    {
        if let Err(e) = win::run(&sid) {
            eprintln!("topcoat-desktop-helper: {e}");
            std::process::exit(1);
        }
    }
    #[cfg(not(windows))]
    {
        let _ = sid;
        eprintln!("topcoat-desktop-helper runs on Windows only");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_service_sid_is_accepted() {
        let ok = "S-1-5-80-1234567890-1-22-333-4444";
        assert_eq!(
            service_sid(&["--service-sid".into(), ok.into()]),
            Ok(ok.to_string())
        );
        for bad in [
            "S-1-1-0",
            "S-1-5-32-545",
            "S-1-5-80-1-2-3-4",
            "S-1-5-80-1-2-3-4-x",
            "D:P(A;;GA;;;WD)",
        ] {
            assert!(
                service_sid(&["--service-sid".into(), bad.into()]).is_err(),
                "{bad} was accepted"
            );
        }
        assert!(service_sid(&[]).is_err());
    }
}
