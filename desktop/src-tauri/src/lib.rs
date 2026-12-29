//! The Topcoat desktop client: every program of the hub in its own, free window (positions kept
//! per machine), a global key that opens the program selector, and a tray icon. The windows show
//! the hub's own web GUI (`?solo=<key>`); the client adds windows, not a second GUI. The tiled
//! desktop with its taskbar stays the browser's: the client has no window for it.
//!
//! Only the local selector may call the commands below: the hub's pages get no IPC
//! (capabilities/default.json). When a page goes to another program, the client sees the address
//! and opens that program's window (`nav.rs`); pages outside the hub go to the system browser.
//! The client opens no port and keeps no token: the sign-in lives in the web view's own cookie
//! store, like in a browser.
//!
//! With `"mode": "overlay"` (the default) the key lays the overlay over all screens instead
//! (`overlay.rs`): the whole web desktop on a blurred backdrop, without native program windows.
//! `"mode": "windows"` keeps the selector and a native window per program.

mod arrange;
#[cfg(windows)]
mod arrange_win;
mod devtools;
mod errors;
mod lang;
mod nav;
mod overlay;
mod update;
mod wm;
#[cfg(windows)]
mod wm_win;

use std::{
    fs,
    path::PathBuf,
    sync::Mutex,
    time::{SystemTime, UNIX_EPOCH},
};

use errors::{ClientError, SelectorError};
use nav::{is_program_key, Route};
use serde::{Deserialize, Serialize};
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    webview::NewWindowResponse,
    AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};
use tauri_plugin_opener::OpenerExt;
use url::Url;

const DEFAULT_KEY: &str = "ctrl+alt+space";

#[derive(Serialize, Deserialize, Clone)]
struct Config {
    hub: String,
    #[serde(default = "default_key")]
    key: String,
    /// "overlay" (the default) or "windows" (the selector and a native window per program).
    #[serde(default = "default_mode")]
    mode: String,
    /// The overlay's backdrop: "blur" (the default) or "none" (only the page's tint).
    #[serde(default = "default_effect")]
    effect: String,
    /// The global key that shows the overlay on every screen at once (AltGr+F); the overlay key
    /// shows it on the screen of the mouse. (A client.json of an older client may still name a
    /// `span`: it is read over, each screen has its own window now.)
    #[serde(default = "default_all_key")]
    all_key: String,
    /// The overlay's page starts with its frame meter shown (also TOPCOAT_DEBUG_FPS=1).
    #[serde(default)]
    fps: bool,
    /// The global key that attaches Clipper to the window in front (AltGr = ctrl+alt on Windows).
    #[serde(default = "default_clipper_key")]
    clipper_key: String,
    /// Alt+Shift+arrow moves the focus to the neighbouring window, Topcoat's or another program's
    /// (`wm.rs`, #320). On by default; `false` leaves the four keys to other programs.
    #[serde(default = "default_true")]
    focus_keys: bool,
    /// The global key that arranges the windows of one screen (#321, `arrange.rs`); empty leaves
    /// it unregistered (the tray item still works).
    #[serde(default = "default_arrange_key")]
    arrange_key: String,
}

fn default_arrange_key() -> String {
    "ctrl+alt+KeyN".into()
}

fn default_true() -> bool {
    true
}

fn default_clipper_key() -> String {
    "ctrl+alt+KeyC".into()
}

fn default_all_key() -> String {
    "ctrl+alt+KeyF".into()
}

impl Config {
    fn new(hub: String) -> Self {
        Config {
            hub,
            key: default_key(),
            mode: default_mode(),
            effect: default_effect(),
            all_key: default_all_key(),
            fps: false,
            clipper_key: default_clipper_key(),
            focus_keys: true,
            arrange_key: default_arrange_key(),
        }
    }
}

fn default_effect() -> String {
    "blur".into()
}

fn default_key() -> String {
    DEFAULT_KEY.into()
}

fn default_mode() -> String {
    "overlay".into()
}

/// Does the key lay the overlay (a hub is set and the mode is not "windows")?
fn overlay_mode(app: &AppHandle) -> bool {
    load_config(app).is_some_and(|c| c.mode != "windows")
}

fn config_path(app: &AppHandle) -> Option<PathBuf> {
    app.path()
        .app_config_dir()
        .ok()
        .map(|d| d.join("client.json"))
}

/// The hub's address: TOPCOAT_HUB_URL, else client.json in the app's config folder, else none.
fn load_config(app: &AppHandle) -> Option<Config> {
    let mut config = if let Ok(hub) = std::env::var("TOPCOAT_HUB_URL") {
        Config::new(hub)
    } else {
        let text = fs::read_to_string(config_path(app)?).ok()?;
        // an editor on Windows may have saved the file with a byte order mark
        serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?
    };
    if std::env::var("TOPCOAT_DEBUG_FPS").is_ok_and(|v| v == "1") {
        config.fps = true;
    }
    Some(config)
}

fn save_config(app: &AppHandle, config: &Config) -> Result<(), String> {
    let path = config_path(app).ok_or("no config folder")?;
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(config).map_err(|e| e.to_string())?;
    fs::write(path, text).map_err(|e| e.to_string())
}

/// The global key that shows the overlay, changed while the client runs (the settings of the
/// overlay's page). The new key is registered first; the old one stays when the system refuses
/// the new one (another program holds it), and only a key that works is written to client.json.
pub(crate) fn set_key(app: &AppHandle, slot: nav::KeySlot, key: &str) -> Result<(), String> {
    let new: Shortcut = key.parse().map_err(|e| format!("not a key: {e}"))?;
    let mut config = load_config(app).ok_or("no hub address set")?;
    let (current, others) = match slot {
        nav::KeySlot::Overlay => (&config.key, [&config.all_key, &config.clipper_key]),
        nav::KeySlot::All => (&config.all_key, [&config.key, &config.clipper_key]),
        nav::KeySlot::Clipper => (&config.clipper_key, [&config.key, &config.all_key]),
    };
    if others
        .iter()
        .any(|o| o.parse::<Shortcut>().ok() == Some(new))
    {
        return Err("that key already does another thing".into());
    }
    let old: Option<Shortcut> = current.parse().ok();
    if old == Some(new) {
        return Ok(());
    }
    let keys = app.global_shortcut();
    if let Some(o) = old {
        let _ = keys.unregister(o);
    }
    if let Err(e) = keys.register(new) {
        if let Some(o) = old {
            let _ = keys.register(o);
        }
        return Err(format!(
            "the key could not be registered (another program may hold it): {e}"
        ));
    }
    match slot {
        nav::KeySlot::Overlay => config.key = key.to_string(),
        nav::KeySlot::All => config.all_key = key.to_string(),
        nav::KeySlot::Clipper => config.clipper_key = key.to_string(),
    }
    save_config(app, &config)
}

/// Is `shortcut` the configured Clipper key?
fn is_clipper_key(app: &AppHandle, shortcut: &Shortcut) -> bool {
    let key = load_config(app)
        .map(|c| c.clipper_key)
        .unwrap_or_else(default_clipper_key);
    key.parse::<Shortcut>().ok().as_ref() == Some(shortcut)
}

/// Is `shortcut` the configured key for the overlay on every screen?
fn is_all_key(app: &AppHandle, shortcut: &Shortcut) -> bool {
    let key = load_config(app)
        .map(|c| c.all_key)
        .unwrap_or_else(default_all_key);
    key.parse::<Shortcut>().ok().as_ref() == Some(shortcut)
}

fn hub_url(app: &AppHandle) -> Result<Url, ClientError> {
    let hub = load_config(app)
        .map(|c| c.hub)
        .ok_or(ClientError::HubMissing)?;
    let parsed = Url::parse(&hub).map_err(|e| ClientError::HubInvalid(e.to_string()))?;
    if parsed.scheme() != "https" && std::env::var("TOPCOAT_ALLOW_HTTP").is_err() {
        // all hub traffic is encrypted (D11); plain HTTP only with an explicit opt-in
        return Err(ClientError::HubNotHttps);
    }
    Ok(parsed)
}

#[tauri::command]
fn get_hub(app: AppHandle) -> String {
    load_config(&app).map(|c| c.hub).unwrap_or_default()
}

#[tauri::command]
fn set_hub(app: AppHandle, hub: String) -> Result<(), SelectorError> {
    let parsed = Url::parse(hub.trim()).map_err(|e| ClientError::HubInvalid(e.to_string()))?;
    if parsed.scheme() != "https" {
        return Err(ClientError::HubNotHttps.into());
    }
    let mut config = load_config(&app).unwrap_or_else(|| Config::new(String::new()));
    config.hub = parsed.to_string();
    save_config(&app, &config).map_err(|e| ClientError::NotSaved(e).into())
}

/// Open the window of one program (or bring it forward) and put the selector away.
///
/// `async` on purpose: a synchronous command runs on the main thread, and building a web view
/// there waits for that same thread on Windows (the new window stayed white, the selector hung).
#[tauri::command]
async fn open_program(app: AppHandle, key: String) -> Result<(), SelectorError> {
    show_program(&app, &key, None, None, true)?;
    hide_selector(app);
    Ok(())
}

fn program_url(hub: &Url, key: &str) -> Url {
    let mut target = hub.clone();
    target.set_query(Some(&format!("solo={key}")));
    target.set_fragment(Some(&format!("/w/{key}")));
    target
}

/// Where a window goes on the screen, in physical pixels (a pin from the overlay).
#[derive(Clone, Copy)]
pub(crate) struct Place {
    pub pos: tauri::PhysicalPosition<i32>,
    pub size: tauri::PhysicalSize<u32>,
}

/// Open the window of program `key` or bring it forward. `to` is an address a page asked for:
/// when it names a view (`view=`), an open window goes there too. `place` puts the window there
/// (a pin); `focus` false leaves the focus where it is (the overlay stays up).
fn show_program(
    app: &AppHandle,
    key: &str,
    to: Option<Url>,
    place: Option<Place>,
    focus: bool,
) -> Result<(), ClientError> {
    if !is_program_key(key) {
        return Err(ClientError::NotAProgram);
    }
    let label = format!("p-{key}");
    if let Some(w) = app.get_webview_window(&label) {
        if let Some(to) = to.filter(|u| u.query_pairs().any(|(k, _)| k == "view")) {
            let _ = w.navigate(to);
        }
        let _ = w.unminimize();
        if let Some(p) = place {
            let _ = w.set_position(p.pos);
            let _ = w.set_size(p.size);
        }
        let _ = w.show();
        if focus {
            let _ = w.set_focus();
        }
        return Ok(());
    }
    let hub = hub_url(app)?;
    let target = to.unwrap_or_else(|| program_url(&hub, key));
    let (nav_app, nav_hub, nav_own) = (app.clone(), hub.clone(), key.to_string());
    let (pop_app, pop_hub, pop_own) = (app.clone(), hub, key.to_string());
    let w = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(target))
        .title(format!("Topcoat · {key}"))
        .inner_size(1100.0, 780.0)
        .focused(focus)
        .on_navigation(move |to| {
            sign_in_stays(&nav_hub, to) || follow(&nav_app, &nav_hub, &nav_own, to)
        })
        .on_new_window(move |to, _features| {
            if follow(&pop_app, &pop_hub, &pop_own, &to) {
                NewWindowResponse::Allow // a page of the hub itself (a file), with the same sign-in
            } else {
                NewWindowResponse::Deny
            }
        })
        // the page names its program in the person's language
        .on_document_title_changed(|w, title| {
            let _ = w.set_title(&title);
        })
        .build()
        .map_err(|e| ClientError::WindowFailed(e.to_string()))?;
    if let Some(p) = place {
        // after the build: the window-state plugin puts a known window back where it was
        let _ = w.set_position(p.pos);
        let _ = w.set_size(p.size);
    }
    Ok(())
}

/// The issuer of the hub's sign-in, shared by every window (one webview profile, one sign-in).
static SIGN_IN: Mutex<nav::SignIn> = Mutex::new(nav::SignIn::new());

/// Whether `to` belongs to the hub's sign-in at the issuer (D130): then it loads in the window.
/// UNVERIFIED on real hardware (WebView2 on Windows): the issuer's redirect is seen here as a
/// navigation of its own.
pub(crate) fn sign_in_stays(hub: &Url, to: &Url) -> bool {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs());
    let mut state = SIGN_IN.lock().unwrap_or_else(|e| e.into_inner());
    state.route(hub, to, now) == Some(true)
}

/// What a program window does with an address its page goes to: true lets the page go there.
/// Popups (`on_new_window`) come here directly, never through the sign-in: an allowed popup has
/// no navigation guard of its own.
fn follow(app: &AppHandle, hub: &Url, own: &str, to: &Url) -> bool {
    match nav::route(hub, own, to) {
        Route::Stay => true,
        Route::Program(key) => {
            let (app, to) = (app.clone(), to.clone());
            // not inside the web view's own event: a window built there waits for itself
            tauri::async_runtime::spawn(async move {
                if let Err(e) = show_program(&app, &key, Some(to), None, true) {
                    eprintln!("the window of {key} could not open: {e}");
                }
            });
            false
        }
        Route::Outside => {
            if let Err(e) = app.opener().open_url(to.as_str(), None::<&str>) {
                eprintln!("the browser could not open {to}: {e}");
            }
            false
        }
        Route::Block => false,
    }
}

#[tauri::command]
fn hide_selector(app: AppHandle) {
    if let Some(w) = app.get_webview_window("selector") {
        let _ = w.hide();
    }
}

const TRAY: &str = "tray";

/// The direction of an Alt+Shift+arrow key, or None for any other key.
fn focus_dir(shortcut: &Shortcut) -> Option<wm::Dir> {
    wm::Dir::ALL.into_iter().find(|d| {
        d.key()
            .parse::<Shortcut>()
            .map(|s| s == *shortcut)
            .unwrap_or(false)
    })
}

/// Registers Alt+Shift+arrow and starts following the windows (Windows only).
fn start_focus_keys(app: &AppHandle) {
    #[cfg(windows)]
    {
        wm_win::start();
        let mut refused = Vec::new();
        for d in wm::Dir::ALL {
            if let Err(e) = app.global_shortcut().register(d.key()) {
                eprintln!("the key {} could not be registered: {e}", d.key());
                refused.push(d.key());
            }
        }
        if !refused.is_empty() {
            // a GUI program has no console: the tray says it (another program may hold the keys)
            let say = format!(
                "Topcoat could not take the focus keys ({}): another program may hold them.",
                refused.join(", ")
            );
            say_in_tray_owned(app, say);
        }
    }
    #[cfg(not(windows))]
    let _ = app;
}

/// Moves the focus; a window that is left alone is said in the tray icon's tooltip for a while.
fn focus_step(app: &AppHandle, dir: wm::Dir) {
    #[cfg(windows)]
    if let Some(say) = wm_win::step(dir) {
        say_in_tray(app, say);
    }
    #[cfg(not(windows))]
    let _ = (app, dir);
}

/// `say_in_tray` for a text built at run time. The tray is made after the keys are registered,
/// so the text is said once the tray exists.
#[cfg(windows)]
fn say_in_tray_owned(app: &AppHandle, say: String) {
    let app = app.clone();
    std::thread::spawn(move || {
        for _ in 0..50 {
            if app.tray_by_id(TRAY).is_some() {
                say_in_tray(&app, &say);
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
    });
}

/// Says something in the tray icon's tooltip for 10 s.
pub(crate) fn say_in_tray(app: &AppHandle, say: &str) {
    if let Some(tray) = app.tray_by_id(TRAY) {
        // only the newest notice resets the tooltip: an older timer must not cut it short
        static SAID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let n = SAID.fetch_add(1, std::sync::atomic::Ordering::SeqCst) + 1;
        let _ = tray.set_tooltip(Some(say));
        let tray = tray.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_secs(10));
            if SAID.load(std::sync::atomic::Ordering::SeqCst) == n {
                let _ = tray.set_tooltip(Some("Topcoat"));
            }
        });
    }
}

fn is_arrange_key(app: &AppHandle, shortcut: &Shortcut) -> bool {
    let key = load_config(app)
        .map(|c| c.arrange_key)
        .unwrap_or_else(default_arrange_key);
    !key.is_empty()
        && key
            .parse::<Shortcut>()
            .map(|s| s == *shortcut)
            .unwrap_or(false)
}

/// "Arrange my windows" (#321): opens the arranger over the screen of the window in front.
fn arrange(app: &AppHandle) {
    #[cfg(windows)]
    arrange_win::toggle(app);
    #[cfg(not(windows))]
    let _ = app;
}

/// The arranger's page has loaded: it gets its tiles.
#[tauri::command]
fn arrange_ready(app: AppHandle) {
    #[cfg(windows)]
    arrange_win::draw(&app);
    #[cfg(not(windows))]
    let _ = app;
}

/// Enter or a click on a tile: zoom into its group, or place the single window and bring it forward.
#[tauri::command]
fn arrange_zoom(app: AppHandle, hwnd: isize) {
    #[cfg(windows)]
    arrange_win::zoom(&app, hwnd);
    #[cfg(not(windows))]
    let _ = (app, hwnd);
}

/// Backspace: one level out.
#[tauri::command]
fn arrange_out(app: AppHandle) {
    #[cfg(windows)]
    arrange_win::zoom_out(&app);
    #[cfg(not(windows))]
    let _ = app;
}

/// Esc: the windows go to their tiles and the arranger closes.
#[tauri::command]
fn arrange_leave(app: AppHandle) {
    #[cfg(windows)]
    arrange_win::leave(&app);
    #[cfg(not(windows))]
    let _ = app;
}

/// The global key: the overlay on the screen of the mouse (or on every screen with `all`), or the
/// selector (no hub yet, or the mode "windows").
fn on_key(app: &AppHandle, all: bool) {
    if overlay_mode(app) {
        hide_selector(app.clone());
        overlay::toggle(app, all);
    } else {
        toggle_selector(app);
    }
}

fn toggle_selector(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("selector") {
        if w.is_visible().unwrap_or(false) {
            let _ = w.hide();
        } else {
            let _ = w.center();
            let _ = w.show();
            let _ = w.set_focus();
            let _ = w.eval("window.topcoatSelectorShown && window.topcoatSelectorShown()");
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // a developer's opt-in only (TOPCOAT_DEVTOOLS_PORT): lets web/scripts/overlay-capture.mjs
    // take screenshots of the real overlay; set before the first web view starts
    devtools::enable_from_env();
    // started by the client it replaces: wait until that one is gone, or the single-instance
    // plugin would hand the start to it
    update::wait_for_the_old_client(std::env::args());
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            on_key(app, false)
        }))
        .plugin(tauri_plugin_window_state::Builder::default().build())
        .plugin(tauri_plugin_opener::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state != ShortcutState::Pressed {
                        return;
                    }
                    if let Some(dir) = focus_dir(shortcut) {
                        // at once, inside the hotkey's own handling: only then may the client
                        // bring another program's window forward
                        focus_step(app, dir);
                    } else if *shortcut == overlay::esc() {
                        // Esc is registered only while the overlay is up; the page closes its
                        // own palette or dialog first and asks to hide only when it has none
                        // (outside this handler: hiding unregisters a key from its own event)
                        let app = app.clone();
                        tauri::async_runtime::spawn(async move { overlay::escape(&app) });
                    } else if is_arrange_key(app, shortcut) {
                        // at once as well: the arranger brings windows forward
                        arrange(app);
                    } else if is_clipper_key(app, shortcut) {
                        let app = app.clone();
                        tauri::async_runtime::spawn(async move { overlay::clipper(&app) });
                    } else if is_all_key(app, shortcut) {
                        on_key(app, true);
                    } else {
                        on_key(app, false);
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            get_hub,
            set_hub,
            open_program,
            hide_selector,
            arrange_ready,
            arrange_zoom,
            arrange_out,
            arrange_leave
        ])
        .manage(overlay::Overlay::default())
        .setup(|app| {
            let handle = app.handle().clone();
            let key = load_config(&handle)
                .map(|c| c.key)
                .unwrap_or_else(default_key);
            if let Err(e) = handle.global_shortcut().register(key.as_str()) {
                eprintln!("the key {key} could not be registered: {e}");
            }
            if overlay_mode(&handle) {
                let ck = load_config(&handle)
                    .map(|c| c.clipper_key)
                    .unwrap_or_else(default_clipper_key);
                if let Err(e) = handle.global_shortcut().register(ck.as_str()) {
                    eprintln!("the Clipper key {ck} could not be registered: {e}");
                }
                let ak = load_config(&handle)
                    .map(|c| c.all_key)
                    .unwrap_or_else(default_all_key);
                if let Err(e) = handle.global_shortcut().register(ak.as_str()) {
                    eprintln!(
                        "the key {ak} (overlay on every screen) could not be registered: {e}"
                    );
                }
                // the herald waits at the screen's corner, hidden, until a task of the person ends
                let h = handle.clone();
                tauri::async_runtime::spawn(async move {
                    if let Err(e) = overlay::build_herald(&h) {
                        eprintln!("the herald could not be built: {e}");
                    }
                });
            }
            if let Some(screens) = update::reopen_after_update(std::env::args()) {
                if overlay_mode(&handle) {
                    let h = handle.clone();
                    tauri::async_runtime::spawn(async move { overlay::reopen(&h, &screens) });
                }
            }
            if load_config(&handle).map(|c| c.focus_keys).unwrap_or(true) {
                start_focus_keys(&handle);
            }
            #[cfg(windows)]
            {
                arrange_win::set_app(&handle);
                // the arranger's window is built now, hidden, from a task of its own: built inside
                // the key's handler it froze the client (the handler waits for its own event loop)
                let h = handle.clone();
                tauri::async_runtime::spawn(async move {
                    if let Err(e) = arrange_win::build_window(&h) {
                        eprintln!("the arranger could not be built: {e}");
                    }
                });
                let ak = load_config(&handle)
                    .map(|c| c.arrange_key)
                    .unwrap_or_else(default_arrange_key);
                if !ak.is_empty() {
                    if let Err(e) = handle.global_shortcut().register(ak.as_str()) {
                        eprintln!(
                            "the key {ak} (arrange the windows) could not be registered: {e}"
                        );
                    }
                }
            }
            let show = MenuItem::with_id(app, "overlay", "Overlay", true, None::<&str>)?;
            let say = lang::tray_texts(lang::system_is_german());
            let open = MenuItem::with_id(app, "open", say.open, true, None::<&str>)?;
            let tidy = MenuItem::with_id(app, "arrange", say.arrange, cfg!(windows), None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", say.quit, true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &open, &tidy, &quit])?;
            let mut tray = TrayIconBuilder::with_id(TRAY)
                .menu(&menu)
                .tooltip("Topcoat");
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            tray.on_menu_event(|app, event| match event.id.as_ref() {
                "overlay" => on_key(app, true),
                "open" => toggle_selector(app),
                "arrange" => arrange(app),
                "quit" => app.exit(0),
                _ => {}
            })
            .build(app)?;
            if let Some(sel) = app.get_webview_window("selector") {
                let s = sel.clone();
                sel.on_window_event(move |e| {
                    if let WindowEvent::Focused(false) = e {
                        let _ = s.hide(); // the selector goes away when one clicks elsewhere
                    }
                });
                if load_config(&handle).is_none() {
                    let _ = sel.show(); // first start: ask for the hub's address
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the Topcoat client could not start");
    app.run(|_app, event| {
        // closing the last program window keeps the client in the tray; "Beenden" ends it
        if let RunEvent::ExitRequested { api, code, .. } = event {
            if code.is_none() {
                api.prevent_exit();
            }
        }
    });
}
