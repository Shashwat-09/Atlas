//! Atlas's notch shell.
//!
//! One transparent, always-on-top window covers the top-centre of the primary
//! display. Only the visible island takes the mouse: a watcher thread compares
//! the cursor with the island's rectangle (reported by the web UI) and toggles
//! click-through. Resting the pointer on the island opens it (hover.rs); passing
//! over it doesn't. The window never steals focus unless a text field asks for it.
//! All features live in the Python core, which this shell starts if needed.
//! Settings, Agents Office and Atlas Chat open in ordinary windows of their own (settings.html, office.html,
//! chat.html): see open_window and open_chat.
//! An installed copy (Atlas) sets itself up on first run in a window of its own (setup.html):
//! see install.rs and start_setup.

mod hover;
mod install;

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use hover::{KeyWatch, OpenMode, Rect, RestRule, Sample};

use install::{Layout, Snapshot};

use serde::Serialize;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::window::Color;
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, State, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const WIN_W: f64 = 760.0;
const LABEL: &str = "island";
const DEFAULT_LISTEN: &str = "Ctrl+Alt+Space";
const SETTINGS_LABEL: &str = "settings";
const OFFICE_LABEL: &str = "office";
const CHAT_LABEL: &str = "chat";
const SETUP_LABEL: &str = "setup";
/// Same as the notch's additionalBrowserArgs in tauri.conf.json (WebView2 needs them to match).
const BROWSER_ARGS: &str =
    "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required";

/// How the pointer opens the notch (notch.hover_open, notch.hover_delay_ms), and closes the UI reported.
struct HoverOpen {
    mode: OpenMode,
    delay_ms: u64,
    /// The panel closed since the watcher last looked.
    closed: bool,
}

struct Shared {
    hit: Mutex<Rect>,
    hover_open: Mutex<HoverOpen>,
    /// Click-through must be set again (a text field turned it off for the whole window).
    click_through_dirty: AtomicBool,
    core: Mutex<Option<Child>>,
    /// The listen shortcut (press to listen, press again to send). It's a setting, so it can
    /// change while Atlas runs.
    listen: Mutex<Option<Shortcut>>,
    /// Dev (repo) or installed (Atlas): where the core, data and runtime are.
    layout: Layout,
    /// First-run setup of an installed copy: what the setup window shows.
    setup: Mutex<Snapshot>,
    setup_running: Mutex<bool>,
    /// The setup step's process, so closing the setup window can stop it.
    setup_pid: install::Running,
    /// The conversation the chat window should show once its page has loaded (chat_take_pending).
    chat_pending: Mutex<Option<String>>,
}

impl Shared {
    fn new(layout: Layout) -> Self {
        Shared {
            hit: Mutex::default(),
            hover_open: Mutex::new(HoverOpen { mode: OpenMode::Rest, delay_ms: hover::DEFAULT_DELAY_MS, closed: false }),
            click_through_dirty: AtomicBool::new(false),
            core: Mutex::default(),
            listen: Mutex::default(),
            setup: Mutex::new(Snapshot::new(&layout)),
            setup_running: Mutex::new(false),
            setup_pid: Arc::new(Mutex::new(None)),
            chat_pending: Mutex::default(),
            layout,
        }
    }
}

#[derive(Serialize, Clone)]
struct HoverPayload {
    inside: bool,
    /// Where the pointer is across the window (logical px), so the eyes can glance at it.
    x: f64,
}

// ---------------------------------------------------------------- core process

fn core_running() -> bool {
    let addr: SocketAddr = ([127, 0, 0, 1], install::core_port()).into();
    TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok()
}

/// Start the core unless one already answers on the port. Refuses a port another program holds.
/// Dev runs the repo's core with uv; an installed copy runs runtime\venv (install::core_command).
fn spawn_core(shared: &Shared) -> Result<(), String> {
    if install::port_check(install::core_port())? {
        return Ok(());
    }
    let mut cmd = install::core_command(&shared.layout, &[])?;
    let child = cmd.spawn().map_err(|e| format!("couldn't start the core: {e}"))?;
    if shared.layout.installed {
        install::tie_to_app(&child);
    }
    *shared.core.lock().unwrap() = Some(child);
    Ok(())
}

fn token_path() -> PathBuf {
    install::token_path()
}

// ---------------------------------------------------------------- win32 bits

#[cfg(windows)]
mod win {
    use windows::Win32::Foundation::{POINT, RECT};
    use windows::Win32::Graphics::Gdi::{GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST};
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        GetAsyncKeyState, GetLastInputInfo, LASTINPUTINFO, VK_LBUTTON, VK_MBUTTON, VK_RBUTTON,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        GetClassNameW, GetCursorPos, GetForegroundWindow, GetGUIThreadInfo, GetWindowLongW, GetWindowRect,
        SystemParametersInfoW, GUITHREADINFO, GUI_INMOVESIZE, GWL_STYLE, SPI_GETMOUSEHOVERHEIGHT,
        SPI_GETMOUSEHOVERWIDTH, SYSTEM_PARAMETERS_INFO_ACTION, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, WS_CAPTION,
    };

    pub fn cursor() -> Option<(i32, i32)> {
        let mut p = POINT::default();
        unsafe { GetCursorPos(&mut p).ok()? };
        Some((p.x, p.y))
    }

    /// A mouse button (left, right or middle) is down, or was pressed since the last look.
    pub fn any_button() -> bool {
        [VK_LBUTTON, VK_RBUTTON, VK_MBUTTON].iter().any(|vk| {
            let s = unsafe { GetAsyncKeyState(vk.0 as i32) } as u16;
            s & 0x8000 != 0 || s & 1 != 0
        })
    }

    /// When the last keyboard or mouse input came (GetLastInputInfo's tick). 0 when it can't be read.
    pub fn last_input() -> u32 {
        let mut li = LASTINPUTINFO { cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32, dwTime: 0 };
        if unsafe { GetLastInputInfo(&mut li) }.as_bool() { li.dwTime } else { 0 }
    }

    /// The foreground window is being dragged or resized (its thread is in the move/size loop).
    pub fn moving_window() -> bool {
        let mut gi = GUITHREADINFO { cbSize: std::mem::size_of::<GUITHREADINFO>() as u32, ..Default::default() };
        unsafe { GetGUIThreadInfo(0, &mut gi).is_ok() && gi.flags.0 & GUI_INMOVESIZE.0 != 0 }
    }

    fn spi_u32(action: SYSTEM_PARAMETERS_INFO_ACTION) -> Option<u32> {
        let mut v: u32 = 0;
        unsafe {
            SystemParametersInfoW(action, 0, Some(&mut v as *mut u32 as *mut _), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0))
                .ok()?
        };
        Some(v)
    }

    /// The system hover box in pixels (4x4 unless changed): moving less than this is still resting.
    pub fn hover_box() -> (i32, i32) {
        let w = spi_u32(SPI_GETMOUSEHOVERWIDTH).unwrap_or(0) as i32;
        let h = spi_u32(SPI_GETMOUSEHOVERHEIGHT).unwrap_or(0) as i32;
        (w, h)
    }


    /// True when another app covers its whole monitor (video, game, slides).
    pub fn foreground_is_fullscreen(own: isize) -> bool {
        unsafe {
            let fg = GetForegroundWindow();
            if fg.0.is_null() || fg.0 as isize == own {
                return false;
            }
            let mut buf = [0u16; 64];
            let n = GetClassNameW(fg, &mut buf);
            let class = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
            if class == "Progman" || class == "WorkerW" || class == "Shell_TrayWnd" {
                return false;
            }
            let mut r = RECT::default();
            if GetWindowRect(fg, &mut r).is_err() {
                return false;
            }
            let mon = MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST);
            let mut mi = MONITORINFO { cbSize: std::mem::size_of::<MONITORINFO>() as u32, ..Default::default() };
            if !GetMonitorInfoW(mon, &mut mi).as_bool() {
                return false;
            }
            let m = mi.rcMonitor;
            let covers = r.left <= m.left && r.top <= m.top && r.right >= m.right && r.bottom >= m.bottom;
            // With an auto-hiding taskbar, an ordinary maximized window also covers the whole
            // monitor. Real fullscreen (video, game, F11) drops the title bar; a maximized
            // window keeps it, and the notch should stay put over it.
            let style = GetWindowLongW(fg, GWL_STYLE) as u32;
            let has_title_bar = style & WS_CAPTION.0 == WS_CAPTION.0;
            covers && !has_title_bar
        }
    }
}

fn raw_hwnd(w: &WebviewWindow) -> isize {
    w.hwnd().map(|h| h.0 as isize).unwrap_or(0)
}

// ---------------------------------------------------------------- commands

#[tauri::command]
fn get_token() -> Result<String, String> {
    std::fs::read_to_string(token_path()).map(|s| s.trim().to_string()).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_hit_rect(x: f64, y: f64, w: f64, h: f64, shared: State<'_, Arc<Shared>>) {
    *shared.hit.lock().unwrap() = Rect { x, y, w, h };
}

/// Let a text field take keyboard focus (and give it back afterwards).
#[tauri::command]
fn set_focusable(focusable: bool, app: AppHandle) {
    if let Some(w) = app.get_webview_window(LABEL) {
        // Tauri's own flag (WS_EX_NOACTIVATE underneath) survives its style rewrites.
        let _ = w.set_focusable(focusable);
        if focusable {
            let _ = w.set_ignore_cursor_events(false);
            let _ = w.set_focus();
            // That made the whole transparent window catch clicks. The watcher puts click-through back on its
            // next look, so only the island keeps taking the mouse (keyboard focus stays).
            if let Some(shared) = app.try_state::<Arc<Shared>>() {
                shared.click_through_dirty.store(true, Ordering::Relaxed);
            }
        }
    }
}

/// How the pointer opens the notch (Settings: notch.hover_open, notch.hover_delay_ms).
/// "rest": resting on the island for delay_ms opens it; "click": only a click does.
#[tauri::command(rename_all = "snake_case")]
fn set_hover_open(mode: String, delay_ms: f64, shared: State<'_, Arc<Shared>>) -> Result<(), String> {
    let mode = OpenMode::parse(&mode).ok_or_else(|| format!("unknown hover mode \"{mode}\""))?;
    let mut h = shared.hover_open.lock().unwrap();
    h.mode = mode;
    h.delay_ms = hover::clamp_delay(delay_ms);
    Ok(())
}

/// The UI opened or closed the panel. A rest doesn't open it again right after it closed.
#[tauri::command]
fn set_panel_open(open: bool, shared: State<'_, Arc<Shared>>) {
    if !open {
        shared.hover_open.lock().unwrap().closed = true;
    }
}

/// Ctrl+Alt+Y / Ctrl+Alt+N answer an approval card. Registered only while one is showing,
/// so the keys stay free for other apps the rest of the time.
#[tauri::command]
fn set_answer_shortcuts(on: bool, app: AppHandle) {
    let gs = app.global_shortcut();
    for code in [Code::KeyY, Code::KeyN] {
        let sc = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), code);
        let registered = gs.is_registered(sc);
        if on && !registered {
            let _ = gs.register(sc);
        } else if !on && registered {
            let _ = gs.unregister(sc);
        }
    }
}

/// Swap the listen shortcut for the one chosen in Settings. On failure the old one stays.
#[tauri::command]
fn set_listen_shortcut(accel: String, app: AppHandle, shared: State<'_, Arc<Shared>>) -> Result<(), String> {
    apply_listen_shortcut(&app, &shared, &accel)
}

fn command_bar_shortcut() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::Space)
}

/// Atlas's fixed Ctrl+Alt keys (talk, chat, dictate, mute, the approval answers): never the listen key.
fn reserved(sc: &Shortcut) -> bool {
    sc.mods == Modifiers::CONTROL | Modifiers::ALT
        && matches!(sc.key, Code::KeyB | Code::KeyC | Code::KeyD | Code::KeyM | Code::KeyY | Code::KeyN)
}

fn apply_listen_shortcut(app: &AppHandle, shared: &Shared, accel: &str) -> Result<(), String> {
    let sc: Shortcut = accel.trim().parse().map_err(|_| format!("Atlas doesn't understand the shortcut \"{accel}\"."))?;
    if sc.mods.is_empty() {
        // A bare key would be swallowed everywhere and break typing.
        return Err("A shortcut needs Ctrl, Alt, Shift or Win.".into());
    }
    if reserved(&sc) {
        return Err(format!("{accel} is already one of Atlas's shortcuts."));
    }
    // Read and release the lock before touching the OS: the shortcut handler takes it too.
    let old = *shared.listen.lock().unwrap();
    if old == Some(sc) {
        return Ok(());
    }
    let gs = app.global_shortcut();
    // The command bar's key is always registered; choosing it makes it listen instead
    // (the handler checks the listen shortcut first), so there's nothing to register.
    if sc != command_bar_shortcut() {
        gs.register(sc).map_err(|e| format!("Couldn't use {accel}; another app may have it. ({e})"))?;
    }
    if let Some(prev) = old {
        if prev != command_bar_shortcut() {
            let _ = gs.unregister(prev);
        }
    }
    *shared.listen.lock().unwrap() = Some(sc);
    Ok(())
}

/// Open the Settings window, or bring it to the front if it's already open.
/// Async because creating a window from a synchronous command deadlocks on Windows.
/// `page` opens a page ("connections", or "brain/brain.backups" for a row on it): an open window gets a
/// "settings.page" event; a new one takes it once with settings_page_take when it loads.
#[tauri::command]
async fn open_settings(app: AppHandle, page: Option<String>) -> Result<(), String> {
    let page = page.filter(|p| settings_page_ok(p));
    if let Some(p) = &page {
        if app.get_webview_window(SETTINGS_LABEL).is_some() {
            let _ = app.emit_to(SETTINGS_LABEL, "settings.page", p.clone());
        } else {
            *SETTINGS_PAGE.lock().unwrap() = Some(p.clone());
        }
    }
    open_window(&app, SETTINGS_LABEL, "settings.html", "Atlas Settings", (920.0, 680.0), (720.0, 480.0))
}

/// The page a new Settings window was opened for, given once.
static SETTINGS_PAGE: Mutex<Option<String>> = Mutex::new(None);

#[tauri::command]
fn settings_page_take() -> Option<String> {
    SETTINGS_PAGE.lock().unwrap().take()
}

/// A page id with an optional row anchor: lowercase letters, digits, '-', '.', one '/'; nothing else reaches the page.
fn settings_page_ok(p: &str) -> bool {
    !p.is_empty()
        && p.len() <= 64
        && p.matches('/').count() <= 1
        && p.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '-' | '.' | '/'))
}

#[cfg(test)]
mod settings_page_tests {
    use super::settings_page_ok;

    #[test]
    fn only_page_ids_and_anchors_pass() {
        assert!(settings_page_ok("connections"));
        assert!(settings_page_ok("brain/brain.backups"));
        assert!(settings_page_ok("free-ai"));
        assert!(!settings_page_ok(""));
        assert!(!settings_page_ok("a/b/c"));
        assert!(!settings_page_ok("Brain"));
        assert!(!settings_page_ok("x\"><script>"));
        assert!(!settings_page_ok(&"a".repeat(65)));
    }
}

/// Whether the Run key starts Atlas with Windows (read back, so Settings shows the truth, not the last choice).
#[tauri::command]
fn get_autostart() -> Result<bool, String> {
    let name = install::detect().autostart_name();
    let mut cmd = Command::new("reg");
    cmd.args(["query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", "/v", &name]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let out = cmd.output().map_err(|e| e.to_string())?;
    Ok(out.status.success())
}

/// Open Agents Office (who is working on what), or bring it to the front.
#[tauri::command]
async fn open_office(app: AppHandle) -> Result<(), String> {
    open_window(&app, OFFICE_LABEL, "office.html", "CODIFY LABS.", (1280.0, 800.0), (420.0, 480.0))
}

/// A conversation id from the page or the core, as the chat window may be asked to show it: the core's own
/// ids ('c' and digits, "default") and nothing that could be anything else.
fn valid_conv(conv: &str) -> bool {
    !conv.is_empty() && conv.len() <= 64 && conv.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

/// Open Atlas Chat, or bring it to the front. With a conversation ("Continue in chat", a research notice), the
/// window shows it: a window already open gets a "chat_open" event; a new one asks with chat_take_pending once
/// its page is ready.
#[tauri::command]
async fn open_chat(app: AppHandle, conv: Option<String>, shared: State<'_, Arc<Shared>>) -> Result<(), String> {
    open_chat_window(&app, &shared, conv)
}

fn open_chat_window(app: &AppHandle, shared: &Shared, conv: Option<String>) -> Result<(), String> {
    let conv = conv.filter(|c| valid_conv(c));
    if app.get_webview_window(CHAT_LABEL).is_some() {
        open_window(app, CHAT_LABEL, "chat.html", "Atlas Chat", CHAT_SIZE, CHAT_MIN)?;
        let _ = app.emit_to(CHAT_LABEL, "chat_open", conv);
        return Ok(());
    }
    *shared.chat_pending.lock().unwrap() = conv;
    open_window(app, CHAT_LABEL, "chat.html", "Atlas Chat", CHAT_SIZE, CHAT_MIN)
}

const CHAT_SIZE: (f64, f64) = (1000.0, 720.0);
const CHAT_MIN: (f64, f64) = (560.0, 480.0);

/// The conversation the chat window was opened at, once (the page asks when it starts).
#[tauri::command]
fn chat_take_pending(shared: State<'_, Arc<Shared>>) -> Option<String> {
    shared.chat_pending.lock().unwrap().take()
}

/// Open the chat window from the shell itself (tray, Ctrl+Alt+C), off the event loop's thread.
fn spawn_open_chat(app: &AppHandle) {
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        if let Some(shared) = app.try_state::<Arc<Shared>>() {
            if let Err(e) = open_chat_window(&app, &shared, None) {
                eprintln!("{e}");
            }
        }
    });
}

/// Unlike the notch, these are ordinary windows: framed, resizable, focusable, in the taskbar,
/// not always on top.
fn open_window(
    app: &AppHandle,
    label: &str,
    page: &str,
    title: &str,
    size: (f64, f64),
    min: (f64, f64),
) -> Result<(), String> {
    if let Some(w) = app.get_webview_window(label) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
        return Ok(());
    }
    // Paint the window in the system's colours from the start, so it doesn't flash white in dark mode.
    let dark = app
        .get_webview_window(LABEL)
        .and_then(|w| w.theme().ok())
        .map_or(true, |t| t == tauri::Theme::Dark);
    let bg = if dark { Color(28, 28, 30, 255) } else { Color(245, 245, 247, 255) };
    let w = WebviewWindowBuilder::new(app, label, WebviewUrl::App(page.into()))
        .title(title)
        .inner_size(size.0, size.1)
        .min_inner_size(min.0, min.1)
        .center()
        .resizable(true)
        .decorations(true)
        .transparent(false)
        .always_on_top(false)
        .skip_taskbar(false)
        .focused(true)
        .visible(true)
        .background_color(bg)
        // Every webview in the process must share the notch's WebView2 options, or creation fails.
        .additional_browser_args(BROWSER_ARGS)
        .build()
        .map_err(|e| format!("couldn't open {title}: {e}"))?;
    let _ = w.set_focus();
    Ok(())
}

#[tauri::command]
fn core_status() -> bool {
    core_running()
}

/// The core's port (BUDDY_PORT or 47600), for the pages' WebSocket and image URLs.
#[tauri::command]
fn core_port() -> u16 {
    install::core_port()
}

#[tauri::command]
fn setup_status(shared: State<'_, Arc<Shared>>) -> Snapshot {
    shared.setup.lock().unwrap().clone()
}

/// Start (or, after a failure, retry) the first-run setup. Does nothing while it runs.
#[tauri::command]
fn setup_start(app: AppHandle, shared: State<'_, Arc<Shared>>) {
    start_setup(app, shared.inner().clone());
}

/// Close the setup window once Atlas is ready.
#[tauri::command]
fn setup_close(app: AppHandle) {
    if let Some(w) = app.get_webview_window(SETUP_LABEL) {
        let _ = w.destroy();
    }
}

#[tauri::command]
fn start_core(shared: State<'_, Arc<Shared>>) -> Result<(), String> {
    spawn_core(&shared)
}

#[tauri::command]
fn set_autostart(enabled: bool) -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";
    // "Buddy" from the repo (the name it had before the rename, so an existing entry is still found), "Atlas"
    // when installed (the uninstaller removes that one).
    let name = install::detect().autostart_name();
    let mut cmd = Command::new("reg");
    if enabled {
        cmd.args(["add", key, "/v", &name, "/t", "REG_SZ", "/d", &format!("\"{}\"", exe.display()), "/f"]);
    } else {
        cmd.args(["delete", key, "/v", &name, "/f"]);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let out = cmd.output().map_err(|e| e.to_string())?;
    if out.status.success() || !enabled {
        Ok(())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).to_string())
    }
}

#[tauri::command]
fn quit_app(app: AppHandle, shared: State<'_, Arc<Shared>>) {
    stop_core(&shared);
    app.exit(0);
}

fn stop_core(shared: &Shared) {
    if let Some(pid) = shared.setup_pid.lock().unwrap().take() {
        install::kill_tree(pid);
    }
    if let Some(mut child) = shared.core.lock().unwrap().take() {
        // `uv run` (and the venv's python.exe) start python as a child; kill the whole tree.
        install::kill_tree(child.id());
        let _ = child.wait();
    }
}

// ---------------------------------------------------------------- first-run setup (installed copy)

/// Run the setup on a thread, then start the core and show the notch. The setup window follows
/// along through "setup" events (and setup_status when it loads).
fn start_setup(app: AppHandle, shared: Arc<Shared>) {
    {
        let mut running = shared.setup_running.lock().unwrap();
        if *running || shared.setup.lock().unwrap().phase == "done" {
            return;
        }
        *running = true;
    }
    thread::spawn(move || {
        let emit = |s: &Snapshot| {
            *shared.setup.lock().unwrap() = s.clone();
            let _ = app.emit("setup", s);
        };
        let mut snap = match install::run_setup(&shared.layout, &shared.setup_pid, &mut |s| emit(s)) {
            Ok(s) => s,
            Err(_) => {
                *shared.setup_running.lock().unwrap() = false;
                return;
            }
        };
        snap.set("start", "active", 0.2, "Starting Atlas");
        emit(&snap);
        let port = install::core_port();
        let started = spawn_core(&shared).and_then(|_| {
            install::wait_for_core(port, Duration::from_secs(180), &mut || {
                let mut guard = shared.core.lock().unwrap();
                guard.as_mut().and_then(|c| c.try_wait().ok().flatten()).map(|st| st.to_string())
            })
        });
        match started {
            Ok(()) => {
                snap.set("start", "done", 1.0, "");
                snap.phase = "done".into();
                snap.detail = "Atlas is ready".into();
                emit(&snap);
                if let Some(w) = app.get_webview_window(LABEL) {
                    let _ = w.show();
                }
                let _ = app.emit("core_restarted", ());
            }
            Err(e) => {
                snap.set("start", "failed", 0.0, "");
                snap.phase = "failed".into();
                snap.error = Some(format!("Atlas's engine didn't start.\n{e}"));
                emit(&snap);
            }
        }
        *shared.setup_running.lock().unwrap() = false;
    });
}

/// The setup window. Closing it before Atlas is ready stops the setup and quits; the next start
/// carries on where it stopped (uv keeps what it downloaded, model downloads resume).
fn open_setup_window(app: &AppHandle, shared: Arc<Shared>) -> Result<(), String> {
    open_window(app, SETUP_LABEL, "setup.html", "Setting up Atlas", (520.0, 470.0), (460.0, 440.0))?;
    if let Some(w) = app.get_webview_window(SETUP_LABEL) {
        let app2 = app.clone();
        w.on_window_event(move |e| {
            if let tauri::WindowEvent::CloseRequested { .. } = e {
                if shared.setup.lock().unwrap().phase != "done" {
                    stop_core(&shared);
                    app2.exit(0);
                }
            }
        });
    }
    Ok(())
}

// ---------------------------------------------------------------- window setup

fn place_window(w: &WebviewWindow) {
    if let Ok(Some(mon)) = w.primary_monitor() {
        let scale = mon.scale_factor();
        let size = mon.size();
        let pos = mon.position();
        let x = pos.x + ((size.width as f64 - WIN_W * scale) / 2.0).round() as i32;
        let _ = w.set_position(PhysicalPosition::new(x, pos.y));
    }
}

/// Watches the cursor and the foreground app. Toggles click-through and tells the UI: 'hover' {inside} as the
/// pointer enters or leaves the island, 'hover_rest' once it has come to rest on it (hover.rs), and 'fullscreen'.
fn spawn_watchers(app: AppHandle, shared: Arc<Shared>) {
    thread::spawn(move || {
        let start = Instant::now();
        let mut inside_prev = false;
        let mut fs_prev = false;
        let mut last_fs = start;
        let mut last_core = start;
        let mut last_click_through = start;
        #[cfg(windows)]
        let (box_w, box_h) = win::hover_box();
        #[cfg(not(windows))]
        let (box_w, box_h) = (hover::DEFAULT_BOX, hover::DEFAULT_BOX);
        let mut rule = RestRule::new(box_w, box_h);
        let mut key_watch = KeyWatch::default();
        loop {
            // About one look per frame, so a rest is noticed within 16 ms.
            thread::sleep(Duration::from_millis(16));
            let now = Instant::now();
            let at_ms = now.duration_since(start).as_millis() as u64;
            let Some(w) = app.get_webview_window(LABEL) else { continue };
            let scale = w.scale_factor().unwrap_or(1.0);
            let Ok(origin) = w.outer_position() else { continue };
            let r = *shared.hit.lock().unwrap();
            #[cfg(windows)]
            let cursor = win::cursor();
            #[cfg(not(windows))]
            let cursor: Option<(i32, i32)> = None;
            let (cx, cy) = cursor.unwrap_or((i32::MIN, i32::MIN));
            let (lx, ly) = ((cx as f64 - origin.x as f64) / scale, (cy as f64 - origin.y as f64) / scale);
            let inside = cursor.is_some() && r.contains(lx, ly);

            // Click-through follows the pointer. It is also put back after a text field turned it off for the
            // whole window (set_focusable), and twice a second in case a window style rewrite dropped it.
            let dirty = shared.click_through_dirty.swap(false, Ordering::Relaxed);
            if inside != inside_prev || dirty || now.duration_since(last_click_through) >= Duration::from_millis(500) {
                let _ = w.set_ignore_cursor_events(!inside);
                last_click_through = now;
            }
            if inside != inside_prev {
                inside_prev = inside;
                let _ = app.emit("hover", HoverPayload { inside, x: if inside { lx } else { -1.0 } });
            }

            // About every half second: is another app fullscreen?
            #[cfg(windows)]
            if now.duration_since(last_fs) >= Duration::from_millis(480) {
                last_fs = now;
                let fs = win::foreground_is_fullscreen(raw_hwnd(&w));
                if fs != fs_prev {
                    fs_prev = fs;
                    let _ = app.emit("fullscreen", fs);
                }
            }
            #[cfg(not(windows))]
            let _ = (&mut last_fs, &mut fs_prev);

            // Resting on the island opens it (the UI decides whether what it shows now may open).
            {
                let mut h = shared.hover_open.lock().unwrap();
                rule.mode = h.mode;
                rule.delay_ms = h.delay_ms;
                if std::mem::take(&mut h.closed) {
                    rule.panel_closed(at_ms);
                }
            }
            // Buttons and window moves are read only while the pointer is on the island.
            #[cfg(windows)]
            let (button, moving_window) = if inside { (win::any_button(), win::moving_window()) } else { (false, false) };
            #[cfg(not(windows))]
            let (button, moving_window) = (false, false);
            // Input that wasn't the pointer moving (a key, the wheel) is watched all the time, so the first key typed
            // after the pointer arrives counts; it matters only while the pointer is on the island.
            #[cfg(windows)]
            let typed = key_watch.typed(win::last_input(), cx, cy);
            #[cfg(not(windows))]
            let typed = { let _ = &mut key_watch; false };
            let typing = inside && typed && !button;
            if rule.step(Sample { at_ms, x: cx, y: cy, inside, button, moving_window, fullscreen: fs_prev, typing }) {
                let _ = app.emit("hover_rest", ());
            }

            // Every ~6 s: if the core we started has exited, start it again.
            if now.duration_since(last_core) >= Duration::from_secs(6) {
                last_core = now;
                let mut guard = shared.core.lock().unwrap();
                let exited = match guard.as_mut() {
                    Some(child) => matches!(child.try_wait(), Ok(Some(_))),
                    None => false,
                };
                if exited {
                    *guard = None;
                    drop(guard);
                    if !core_running() {
                        let _ = spawn_core(&shared);
                        let _ = app.emit("core_restarted", ());
                    }
                }
            }
        }
    });
}

fn register_shortcuts(app: &AppHandle, shared: &Shared) -> tauri::Result<()> {
    let gs = app.global_shortcut();
    for sc in [
        command_bar_shortcut(),                                                  // command bar
        Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyB),    // push to talk (hold)
        Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyM),    // mute the mic
        Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyD),    // dictate (hold)
        chat_shortcut(),                                                         // open Atlas Chat
    ] {
        if let Err(e) = gs.register(sc) {
            eprintln!("shortcut {sc:?} unavailable: {e}");
        }
    }
    // The default, so listening works before the notch has read the setting (it swaps it then).
    if let Err(e) = apply_listen_shortcut(app, shared, DEFAULT_LISTEN) {
        eprintln!("listen shortcut unavailable: {e}");
    }
    Ok(())
}

fn chat_shortcut() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyC)
}

fn shortcut_name(sc: &Shortcut) -> &'static str {
    match sc.key {
        Code::KeyC => "open_chat",
        Code::Space => "command_bar",
        Code::KeyB => "push_to_talk",
        Code::KeyM => "mute_toggle",
        Code::KeyD => "dictate",
        Code::KeyY => "answer_yes",
        Code::KeyN => "answer_no",
        _ => "unknown",
    }
}

pub fn run() {
    // Command-line checks of an installed copy, with no window: see install::cli.
    let args: Vec<String> = std::env::args().collect();
    if let Some(code) = install::cli(&args) {
        std::process::exit(code);
    }
    let layout = install::detect();
    let needs_setup = !install::setup_reasons(&layout).is_empty();
    let product = layout.product();
    let shared = Arc::new(Shared::new(layout));
    let shared_for_exit = shared.clone();

    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, sc, event| {
                    let pressed = event.state() == ShortcutState::Pressed;
                    // The listen shortcut is checked first: it may be any key, the command bar's included.
                    let listen = app.try_state::<Arc<Shared>>().and_then(|s| *s.listen.lock().unwrap());
                    let name = if listen == Some(*sc) { "listen" } else { shortcut_name(sc) };
                    if name == "open_chat" && pressed {
                        spawn_open_chat(app);
                    }
                    let _ = app.emit("shortcut", serde_json::json!({"name": name, "pressed": pressed}));
                })
                .build(),
        )
        .manage(shared.clone())
        .invoke_handler(tauri::generate_handler![
            get_token,
            set_hit_rect,
            set_focusable,
            set_hover_open,
            set_panel_open,
            set_answer_shortcuts,
            set_listen_shortcut,
            core_status,
            core_port,
            setup_status,
            setup_start,
            setup_close,
            start_core,
            set_autostart,
            quit_app,
            open_settings,
            settings_page_take,
            get_autostart,
            open_office,
            open_chat,
            chat_take_pending
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            let w = app.get_webview_window(LABEL).expect("island window");
            place_window(&w);
            w.set_ignore_cursor_events(true)?;
            if needs_setup {
                // First run of an installed copy: the notch shows once the setup has started the core.
                if let Err(e) = open_setup_window(&handle, shared.clone()) {
                    eprintln!("{e}");
                }
            } else {
                if let Err(e) = spawn_core(&shared) {
                    eprintln!("{e}");
                }
                w.show()?;
            }
            spawn_watchers(handle.clone(), shared.clone());
            register_shortcuts(&handle, &shared)?;

            // Tray: a way to reach Atlas (and quit) even when the notch is hidden.
            let chat = MenuItem::with_id(app, "chat", "Open chat", true, None::<&str>)?;
            let show = MenuItem::with_id(app, "toggle", "Show or hide the notch", true, None::<&str>)?;
            let mute = MenuItem::with_id(app, "mute", "Mute microphone", true, None::<&str>)?;
            let settings_item = MenuItem::with_id(app, "settings", "Settings…", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", format!("Quit {product}"), true, None::<&str>)?;
            let sep = PredefinedMenuItem::separator(app)?;
            let menu = Menu::with_items(app, &[&chat, &settings_item, &show, &mute, &sep, &quit])?;
            let shared_tray = shared.clone();
            TrayIconBuilder::with_id("buddy")
                .icon(app.default_window_icon().cloned().expect("icon"))
                .tooltip(product.as_str())
                .menu(&menu)
                .on_menu_event(move |app, ev| match ev.id().as_ref() {
                    "chat" => spawn_open_chat(app),
                    "toggle" => {
                        if let Some(w) = app.get_webview_window(LABEL) {
                            if w.is_visible().unwrap_or(true) {
                                let _ = w.hide();
                            } else {
                                let _ = w.show();
                            }
                        }
                    }
                    "mute" => {
                        let _ = app.emit("shortcut", serde_json::json!({"name": "mute_toggle", "pressed": true}));
                    }
                    "settings" => {
                        // Off the menu's thread: building a window there can deadlock (see open_settings).
                        let app = app.clone();
                        tauri::async_runtime::spawn(async move {
                            if let Err(e) = open_settings(app, None).await {
                                eprintln!("{e}");
                            }
                        });
                    }
                    "quit" => {
                        stop_core(&shared_tray);
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;

            // Re-centre if the display setup changes.
            let w2 = w.clone();
            w.on_window_event(move |e| {
                if let tauri::WindowEvent::ScaleFactorChanged { .. } = e {
                    place_window(&w2);
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Atlas")
        .run(move |_app, event| {
            if let tauri::RunEvent::Exit = event {
                stop_core(&shared_for_exit);
            }
        });
}

#[cfg(test)]
mod chat_tests {
    use super::*;

    #[test]
    fn only_the_cores_conversation_ids_open_the_chat_at_a_conversation() {
        assert!(valid_conv("c1733050000"));
        assert!(valid_conv("default"));
        assert!(valid_conv("c17_33-1"));
        assert!(!valid_conv(""));
        assert!(!valid_conv("../settings.html"));
        assert!(!valid_conv("c1?x=1"));
        assert!(!valid_conv("c1 2"));
        assert!(!valid_conv(&"c".repeat(65)));
    }

    #[test]
    fn ctrl_alt_c_is_atlas_chat_and_reserved_from_the_listen_key() {
        assert_eq!(shortcut_name(&chat_shortcut()), "open_chat");
        let sc: Shortcut = "Ctrl+Alt+C".parse().unwrap();
        assert_eq!(sc, chat_shortcut());
        assert!(reserved(&sc));
        assert!(!reserved(&"Ctrl+Alt+L".parse::<Shortcut>().unwrap()));
    }
}
