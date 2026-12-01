//! Where the app's parts live, and the first run of an installed copy.
//!
//! Two layouts:
//! - Dev: the notch runs from the repo (src-tauri\target\...). The core is the repo's core\ folder,
//!   run with the developer's uv (`uv run python -m buddy`), as before.
//! - Installed (Atlas): the installer puts atlas-install.json next to Atlas.exe, with core\, models\
//!   (the small wake word and voice detection models), bin\uv.exe and apps\ beside it. On first run
//!   Python, the core's libraries and the big models go into <data folder>\runtime (`run_setup`),
//!   and the core then runs from runtime\venv.
//!
//! The installed copy has a data folder and a port of its own (INSTALLED_DATA_FOLDER, INSTALLED_PORT), so it
//! can never share the dev copy's database or core on the same PC; the installer's hooks.nsh repeats the
//! folder's name. BUDDY_DATA_DIR / BUDDY_PORT override both (tests). The app refuses a port held by another
//! program. The installed data folder carries DATA_MARKER, the only folder the uninstaller ever deletes.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::json;

/// %LOCALAPPDATA%\<folder> holds the database, token, logs and (installed) the runtime. The dev notch keeps
/// the dev copy's folder and port; the installed Atlas has its own (not %LOCALAPPDATA%\Atlas, which is where
/// the per-user installer puts the app itself). The names come from core/buddy/folders.json (build.rs), which
/// the core reads too. The dev folder was %LOCALAPPDATA%\Buddy before the rename: the core copies it over on
/// its first start (core/buddy/datadir.py).
pub const DATA_FOLDER: &str = env!("ATLAS_DEV_FOLDER");
pub const LEGACY_DATA_FOLDER: &str = env!("ATLAS_LEGACY_FOLDER");
pub const DEFAULT_PORT: u16 = 47600;
pub const INSTALLED_DATA_FOLDER: &str = env!("ATLAS_INSTALLED_FOLDER");
/// Where the per-user installer puts the app itself; never a data folder (checked in the tests).
#[allow(dead_code)]
pub const INSTALL_FOLDER: &str = env!("ATLAS_INSTALL_FOLDER");
pub const INSTALLED_PORT: u16 = 47620;
/// Written into the installed copy's data folder: the uninstaller deletes only a folder that has it.
pub const DATA_MARKER: &str = "atlas-data.json";
/// Written by the installer build next to Atlas.exe; its presence means "installed".
pub const MARKER: &str = "atlas-install.json";
/// Bump when the setup steps change, so an upgraded app sets itself up again.
const SETUP_FORMAT: u32 = 1;

fn env_path(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// True for the installed Atlas.exe (the marker next to it), false for the dev notch.
pub fn is_installed() -> bool {
    static INSTALLED: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *INSTALLED.get_or_init(|| {
        let exe = std::env::current_exe().unwrap_or_default();
        installed_exe(&exe)
    })
}

fn installed_exe(exe: &Path) -> bool {
    let dev_exe = exe.file_stem().is_some_and(|s| s.eq_ignore_ascii_case(DEV_EXE));
    !dev_exe && exe.parent().is_some_and(|d| d.join(MARKER).exists())
}

pub fn default_data_dir(installed: bool) -> PathBuf {
    let folder = if installed { INSTALLED_DATA_FOLDER } else { DATA_FOLDER };
    PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_default()).join(folder)
}

pub fn data_dir() -> PathBuf {
    env_path("BUDDY_DATA_DIR").unwrap_or_else(|| default_data_dir(is_installed()))
}

/// The core's key. While the dev folder hasn't been moved yet (the old core still running, before its first
/// restart after the rename), the old folder's key, so the notch can still talk to it.
pub fn token_path() -> PathBuf {
    let dir = data_dir();
    let token = dir.join("token");
    let dev_default = !is_installed() && dir == default_data_dir(false);
    if dev_default && !dir.join(env!("ATLAS_MOVED_MARKER")).exists() {
        let old = PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_default()).join(LEGACY_DATA_FOLDER).join("token");
        if old.exists() {
            return old;
        }
    }
    token
}

pub fn default_port(installed: bool) -> u16 {
    if installed {
        INSTALLED_PORT
    } else {
        DEFAULT_PORT
    }
}

pub fn core_port() -> u16 {
    std::env::var("BUDDY_PORT")
        .ok()
        .and_then(|v| v.trim().parse::<u16>().ok())
        .filter(|p| *p > 0)
        .unwrap_or_else(|| default_port(is_installed()))
}

/// Mark the installed copy's data folder as Atlas's (the uninstaller checks for it before deleting).
pub fn mark_data_dir(layout: &Layout) -> std::io::Result<()> {
    if !layout.installed {
        return Ok(());
    }
    std::fs::create_dir_all(&layout.data_dir)?;
    let path = layout.data_dir.join(DATA_MARKER);
    if !path.exists() {
        let body = json!({"product": layout.product(), "made": unix_now()});
        std::fs::write(path, serde_json::to_vec_pretty(&body).unwrap_or_default())?;
    }
    Ok(())
}

/// What first-run setup downloads, in GB. Measured 1 Dec 2026 with an NVIDIA GPU: libraries 2.8, Whisper
/// large-v3-turbo 1.6, models 0.36, Python 0.07 (4.8 in all). Without one the libraries are about 1 GB and
/// Whisper small 0.5.
pub fn download_gb(gpu: bool) -> f64 {
    if gpu {
        5.0
    } else {
        2.0
    }
}

/// Free space on the drive that holds `path` (or its nearest existing parent), in GB.
#[cfg(windows)]
pub fn free_gb(path: &Path) -> Option<f64> {
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::Storage::FileSystem::GetDiskFreeSpaceExW;

    let mut p = path.to_path_buf();
    while !p.exists() {
        p = p.parent()?.to_path_buf();
    }
    let wide: Vec<u16> = p.as_os_str().encode_wide().chain(std::iter::once(0)).collect();
    let mut free: u64 = 0;
    unsafe { GetDiskFreeSpaceExW(PCWSTR(wide.as_ptr()), Some(&mut free), None, None).ok()? };
    Some(free as f64 / 1e9)
}
#[cfg(not(windows))]
pub fn free_gb(_path: &Path) -> Option<f64> {
    None
}

#[cfg(windows)]
pub fn hide(cmd: &mut Command) {
    use std::os::windows::process::CommandExt;
    cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
}
#[cfg(not(windows))]
pub fn hide(_cmd: &mut Command) {}

// ---------------------------------------------------------------- layout

#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct Manifest {
    #[serde(default)]
    pub product: String,
    #[serde(default)]
    pub version: String,
    #[serde(default)]
    pub python: String,
    #[serde(default)]
    pub uv: String,
    #[serde(default)]
    pub whisper_gpu: String,
    #[serde(default)]
    pub whisper_cpu: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct Layout {
    pub installed: bool,
    pub app_dir: PathBuf,
    pub core_dir: Option<PathBuf>,
    pub uv: PathBuf,
    pub data_dir: PathBuf,
    pub runtime: PathBuf,
    pub manifest: Manifest,
}

impl Layout {
    pub fn venv(&self) -> PathBuf {
        self.runtime.join("venv")
    }
    pub fn python(&self) -> PathBuf {
        self.venv().join("Scripts").join("python.exe")
    }
    pub fn models(&self) -> PathBuf {
        env_path("BUDDY_MODELS_DIR").unwrap_or_else(|| self.runtime.join("models"))
    }
    pub fn hf_home(&self) -> PathBuf {
        env_path("HF_HOME").unwrap_or_else(|| self.runtime.join("hf"))
    }
    pub fn uv_cache(&self) -> PathBuf {
        env_path("UV_CACHE_DIR").unwrap_or_else(|| self.runtime.join("uv-cache"))
    }
    pub fn bundled_models(&self) -> PathBuf {
        self.app_dir.join("models")
    }
    fn state_path(&self) -> PathBuf {
        self.runtime.join("setup.json")
    }
    pub fn log_path(&self) -> PathBuf {
        self.runtime.join("setup.log")
    }
    fn python_version(&self) -> String {
        non_empty(&self.manifest.python, "3.12")
    }
    pub fn whisper_model(&self, gpu: bool) -> String {
        if gpu {
            non_empty(&self.manifest.whisper_gpu, "large-v3-turbo")
        } else {
            non_empty(&self.manifest.whisper_cpu, "small")
        }
    }
    /// The HKCU Run value name. The uninstaller removes the one named after the product.
    /// The dev copy keeps the value name it had before the rename ("Buddy"): it is how an existing autostart
    /// entry is found and removed, and it must differ from the installed copy's ("Atlas").
    pub fn autostart_name(&self) -> String {
        if self.installed {
            non_empty(&self.manifest.product, "Atlas")
        } else {
            "Buddy".into()
        }
    }
    pub fn product(&self) -> String {
        if self.installed {
            non_empty(&self.manifest.product, "Atlas")
        } else {
            "Atlas".into()
        }
    }
}

fn non_empty(s: &str, default: &str) -> String {
    if s.trim().is_empty() {
        default.to_string()
    } else {
        s.trim().to_string()
    }
}

/// The dev build's exe name (Cargo package buddy-island). The installer's build names it Atlas.exe.
const DEV_EXE: &str = "buddy-island";

pub fn detect() -> Layout {
    let exe = std::env::current_exe().unwrap_or_default();
    let app_dir = exe.parent().map(Path::to_path_buf).unwrap_or_default();
    let data = data_dir();
    let runtime = data.join("runtime");
    let marker = app_dir.join(MARKER);
    // An installer build leaves atlas-install.json in target\release too: the dev exe there ignores it.
    if installed_exe(&exe) {
        let manifest = std::fs::read_to_string(&marker)
            .ok()
            .and_then(|s| serde_json::from_str(s.trim_start_matches('\u{feff}')).ok())
            .unwrap_or_default();
        let core = app_dir.join("core");
        return Layout {
            installed: true,
            core_dir: core.join("pyproject.toml").exists().then_some(core),
            uv: app_dir.join("bin").join("uv.exe"),
            data_dir: data,
            runtime,
            manifest,
            app_dir,
        };
    }
    Layout {
        installed: false,
        core_dir: find_dev_core_dir(&app_dir),
        uv: dev_uv(),
        data_dir: data,
        runtime,
        manifest: Manifest::default(),
        app_dir,
    }
}

/// Dev only: BUDDY_CORE_DIR, else a core\ folder above the exe, else the repo it was built from.
fn find_dev_core_dir(app_dir: &Path) -> Option<PathBuf> {
    if let Some(p) = env_path("BUDDY_CORE_DIR") {
        if p.join("pyproject.toml").exists() {
            return Some(p);
        }
    }
    let mut cur = app_dir.to_path_buf();
    for _ in 0..8 {
        let cand = cur.join("core");
        if cand.join("pyproject.toml").exists() && cand.join("buddy").exists() {
            return Some(cand);
        }
        let Some(parent) = cur.parent() else { break };
        cur = parent.to_path_buf();
    }
    let built_from = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..").join("..").join("core");
    built_from.join("pyproject.toml").exists().then_some(built_from)
}

fn dev_uv() -> PathBuf {
    if let Some(home) = env_path("USERPROFILE") {
        let p = home.join(".local").join("bin").join("uv.exe");
        if p.exists() {
            return p;
        }
    }
    PathBuf::from("uv")
}

// ---------------------------------------------------------------- the core's port

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum PortState {
    /// Nothing listens there.
    Free,
    /// An Atlas core answers there (the dev copy's or the installed one's).
    Ours,
    /// Something listens but didn't answer in time (a busy core): treated as ours.
    Busy,
    /// Another program holds the port.
    Other,
}

pub fn probe_port(port: u16) -> PortState {
    let addr: SocketAddr = ([127, 0, 0, 1], port).into();
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_millis(250)) else {
        return PortState::Free;
    };
    let _ = s.set_read_timeout(Some(Duration::from_millis(2000)));
    let _ = s.set_write_timeout(Some(Duration::from_millis(500)));
    if s
        .write_all(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .is_err()
    {
        return PortState::Busy;
    }
    let mut buf = Vec::new();
    let mut chunk = [0u8; 2048];
    loop {
        match s.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                buf.extend_from_slice(&chunk[..n]);
                if buf.len() > 8192 {
                    break;
                }
            }
            Err(_) if buf.is_empty() => return PortState::Busy,
            Err(_) => break,
        }
    }
    classify_health(&String::from_utf8_lossy(&buf))
}

fn classify_health(reply: &str) -> PortState {
    let compact: String = reply.chars().filter(|c| !c.is_whitespace()).collect::<String>().to_lowercase();
    if compact.contains("\"app\":\"buddy\"") || compact.contains("\"app\":\"atlas\"") {
        PortState::Ours
    } else {
        PortState::Other
    }
}

/// Ok(true): a core already runs there. Ok(false): the port is free. Err: someone else has it.
pub fn port_check(port: u16) -> Result<bool, String> {
    match probe_port(port) {
        PortState::Free => Ok(false),
        PortState::Ours | PortState::Busy => Ok(true),
        PortState::Other => Err(format!(
            "Port {port} is used by another program, so the assistant can't start there. \
             Close that program, or set BUDDY_PORT to another port."
        )),
    }
}

// ---------------------------------------------------------------- starting the core

/// Environment for anything that runs Python in an installed copy (the core and the model step).
pub fn core_env(layout: &Layout) -> Vec<(String, String)> {
    let mut env = vec![
        ("BUDDY_DATA_DIR".to_string(), layout.data_dir.display().to_string()),
        ("BUDDY_MODELS_DIR".to_string(), layout.models().display().to_string()),
        ("BUDDY_PORT".to_string(), core_port().to_string()),
        ("HF_HOME".to_string(), layout.hf_home().display().to_string()),
        ("HF_HUB_DISABLE_TELEMETRY".to_string(), "1".to_string()),
        ("PYTHONUTF8".to_string(), "1".to_string()),
        // Keep __pycache__ out of the install folder, so uninstalling leaves nothing behind.
        ("PYTHONPYCACHEPREFIX".to_string(), layout.runtime.join("pycache").display().to_string()),
    ];
    if let Some(core) = &layout.core_dir {
        env.push(("PYTHONPATH".to_string(), core.display().to_string()));
    }
    env
}

/// Environment for the bundled uv: everything it makes goes into the runtime folder.
fn uv_env(layout: &Layout) -> Vec<(String, String)> {
    vec![
        ("UV_PYTHON_INSTALL_DIR".to_string(), layout.runtime.join("python").display().to_string()),
        ("UV_CACHE_DIR".to_string(), layout.uv_cache().display().to_string()),
        ("UV_PROJECT_ENVIRONMENT".to_string(), layout.venv().display().to_string()),
        ("UV_PYTHON_PREFERENCE".to_string(), "only-managed".to_string()),
        ("UV_NO_CONFIG".to_string(), "1".to_string()),
        ("UV_NO_PROGRESS".to_string(), "1".to_string()),
        ("NO_COLOR".to_string(), "1".to_string()),
    ]
}

pub fn core_command(layout: &Layout, extra_args: &[&str]) -> Result<Command, String> {
    let mut cmd = if layout.installed {
        let core = layout.core_dir.as_ref().ok_or("Some of Atlas's files are missing. Reinstall Atlas.")?;
        let py = layout.python();
        if !py.exists() {
            return Err("Atlas isn't set up yet.".into());
        }
        std::fs::create_dir_all(&layout.runtime).map_err(|e| e.to_string())?;
        let mut c = Command::new(py);
        c.args(["-m", "buddy"]).args(extra_args).current_dir(&layout.runtime);
        for (k, v) in core_env(layout) {
            c.env(k, v);
        }
        let _ = core; // PYTHONPATH (core_env) points at it
        c
    } else {
        let dir = layout
            .core_dir
            .as_ref()
            .ok_or("couldn't find Atlas's core folder (set BUDDY_CORE_DIR)")?;
        let mut c = Command::new(&layout.uv);
        c.args(["run", "python", "-m", "buddy"]).args(extra_args).current_dir(dir);
        c
    };
    hide(&mut cmd);
    Ok(cmd)
}

/// Installed copy: the core dies with the app (a Windows job object), even if the app is killed
/// (an upgrade closing it, Task Manager). Dev keeps the old behaviour.
#[cfg(windows)]
pub fn tie_to_app(child: &Child) {
    use std::os::windows::io::AsRawHandle;
    use std::sync::OnceLock;
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::HANDLE;
    use windows::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    static JOB: OnceLock<isize> = OnceLock::new();
    let job = *JOB.get_or_init(|| unsafe {
        let Ok(job) = CreateJobObjectW(None, PCWSTR::null()) else { return 0 };
        let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let _ = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const std::ffi::c_void,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        job.0 as isize // kept open for the app's lifetime on purpose
    });
    if job != 0 {
        unsafe {
            let _ = AssignProcessToJobObject(HANDLE(job as *mut _), HANDLE(child.as_raw_handle() as *mut _));
        }
    }
}
#[cfg(not(windows))]
pub fn tie_to_app(_child: &Child) {}

pub fn kill_tree(pid: u32) {
    let mut k = Command::new("taskkill");
    k.args(["/PID", &pid.to_string(), "/T", "/F"]);
    hide(&mut k);
    let _ = k.output();
}

// ---------------------------------------------------------------- first run

#[derive(Serialize, Deserialize, Default, Debug)]
struct SetupState {
    #[serde(default)]
    format: u32,
    #[serde(default)]
    app_version: String,
    #[serde(default)]
    lock_hash: String,
    #[serde(default)]
    extra: String,
    #[serde(default)]
    models_done: bool,
}

fn fnv1a(bytes: &[u8], mut h: u64) -> u64 {
    for b in bytes {
        h ^= *b as u64;
        h = h.wrapping_mul(0x100_0000_01b3);
    }
    h
}

fn lock_hash(layout: &Layout) -> String {
    let mut h = 0xcbf2_9ce4_8422_2325u64;
    if let Some(core) = &layout.core_dir {
        for f in ["uv.lock", "pyproject.toml"] {
            h = fnv1a(&std::fs::read(core.join(f)).unwrap_or_default(), h);
        }
    }
    format!("{h:016x}")
}

fn read_state(layout: &Layout) -> Option<SetupState> {
    serde_json::from_str(&std::fs::read_to_string(layout.state_path()).ok()?).ok()
}

/// Why an installed copy must (re)run setup; empty when it's ready. Dev never needs it.
pub fn setup_reasons(layout: &Layout) -> Vec<String> {
    let mut why = Vec::new();
    if !layout.installed {
        return why;
    }
    if layout.core_dir.is_none() {
        why.push("the core files are missing".into());
    }
    if !layout.python().exists() {
        why.push("Python and the libraries aren't installed".into());
    }
    match read_state(layout) {
        None => why.push("first run".into()),
        Some(s) => {
            if s.format != SETUP_FORMAT {
                why.push("the setup steps changed".into());
            }
            if s.lock_hash != lock_hash(layout) {
                why.push("the libraries changed".into());
            }
            if !s.models_done {
                why.push("the models aren't downloaded".into());
            }
        }
    }
    if !layout.models().join("silero_vad.onnx").exists() {
        why.push("the voice detection model is missing".into());
    }
    why
}

pub fn has_nvidia_gpu() -> bool {
    match std::env::var("ATLAS_GPU").as_deref() {
        Ok("1") => return true,
        Ok("0") => return false,
        _ => {}
    }
    let mut c = Command::new("nvidia-smi");
    c.arg("-L").stdout(Stdio::piped()).stderr(Stdio::null());
    hide(&mut c);
    c.output()
        .map(|o| o.status.success() && String::from_utf8_lossy(&o.stdout).contains("GPU"))
        .unwrap_or(false)
}

#[derive(Serialize, Clone, Debug)]
pub struct PlannedStep {
    pub id: &'static str,
    pub label: &'static str,
    pub program: String,
    pub args: Vec<String>,
    pub cwd: String,
}

pub const STEPS: [(&str, &str, f64); 4] = [
    ("python", "Python", 0.08),
    ("engine", "Atlas's engine", 0.50),
    ("models", "Voice and speech models", 0.37),
    ("start", "Starting Atlas", 0.05),
];

pub fn plan(layout: &Layout, gpu: bool) -> Vec<PlannedStep> {
    let uv = layout.uv.display().to_string();
    let core = layout.core_dir.as_ref().map(|p| p.display().to_string()).unwrap_or_default();
    let mut sync = vec!["sync", "--frozen", "--no-dev"];
    if gpu {
        sync.extend(["--extra", "gpu"]);
    }
    vec![
        PlannedStep {
            id: "python",
            label: STEPS[0].1,
            program: uv.clone(),
            args: vec!["python".into(), "install".into(), layout.python_version()],
            cwd: layout.runtime.display().to_string(),
        },
        PlannedStep {
            id: "engine",
            label: STEPS[1].1,
            program: uv,
            args: sync.into_iter().map(String::from).collect(),
            cwd: core,
        },
        PlannedStep {
            id: "models",
            label: STEPS[2].1,
            program: layout.python().display().to_string(),
            args: vec![
                "-u".into(),
                "-m".into(),
                "buddy.setup_models".into(),
                "--bundled".into(),
                layout.bundled_models().display().to_string(),
                "--whisper".into(),
                layout.whisper_model(gpu),
            ],
            cwd: layout.runtime.display().to_string(),
        },
    ]
}

#[derive(Serialize, Clone, Debug)]
pub struct StepView {
    pub id: String,
    pub label: String,
    /// pending | active | done | failed
    pub state: String,
}

#[derive(Serialize, Clone, Debug)]
pub struct Snapshot {
    /// idle | running | done | failed
    pub phase: String,
    pub steps: Vec<StepView>,
    /// 0..1 across all steps
    pub overall: f64,
    pub detail: String,
    pub error: Option<String>,
    pub gpu: bool,
    pub log: String,
    /// About how much setup downloads (GB), and the free space on the data folder's drive.
    pub download_gb: f64,
    pub free_gb: Option<f64>,
}

impl Snapshot {
    pub fn new(layout: &Layout) -> Self {
        Snapshot {
            phase: "idle".into(),
            steps: STEPS
                .iter()
                .map(|(id, label, _)| StepView { id: id.to_string(), label: label.to_string(), state: "pending".into() })
                .collect(),
            overall: 0.0,
            detail: String::new(),
            error: None,
            gpu: false,
            log: layout.log_path().display().to_string(),
            download_gb: download_gb(false),
            free_gb: None,
        }
    }

    pub fn set(&mut self, id: &str, state: &str, fraction: f64, detail: &str) {
        let mut overall = 0.0;
        for (i, (sid, _, w)) in STEPS.iter().enumerate() {
            if *sid == id {
                self.steps[i].state = state.to_string();
            }
            overall += match self.steps[i].state.as_str() {
                "done" => *w,
                "active" | "failed" if *sid == id => *w * fraction.clamp(0.0, 1.0),
                _ => 0.0,
            };
        }
        // The bar never moves backwards while running (a retried step starts again from zero).
        self.overall = if state == "failed" { overall } else { self.overall.max(overall) }.min(1.0);
        if !detail.is_empty() || state == "done" {
            self.detail = detail.to_string();
        }
    }
}

struct Log(Option<std::fs::File>);
impl Log {
    fn open(path: &Path) -> Log {
        Log(std::fs::OpenOptions::new().create(true).append(true).open(path).ok())
    }
    fn line(&mut self, s: &str) {
        if let Some(f) = self.0.as_mut() {
            let _ = writeln!(f, "{s}");
        }
    }
}

/// What a step's output line says about its progress: (fraction of the step, text for the user).
type Parser = dyn FnMut(&str) -> Option<(Option<f64>, String)>;

fn python_parser() -> Box<Parser> {
    Box::new(|line: &str| {
        let l = line.trim();
        if l.starts_with("Installed Python") {
            Some((Some(1.0), "Python is ready".into()))
        } else if l.contains("cpython-") && l.to_lowercase().contains("download") {
            Some((Some(0.3), "Downloading Python".into()))
        } else {
            None
        }
    })
}

fn engine_parser(lock_packages: usize) -> Box<Parser> {
    let mut total = lock_packages.max(1) as f64;
    let mut downloaded = 0.0;
    Box::new(move |line: &str| {
        let l = line.trim();
        if let Some(rest) = l.strip_prefix("Resolved ") {
            if let Some(n) = rest.split_whitespace().next().and_then(|n| n.parse::<f64>().ok()) {
                total = n.max(1.0);
            }
            return Some((Some(0.03), "Checking what Atlas needs".into()));
        }
        if let Some(rest) = l.strip_prefix("Downloading ") {
            return Some((None, format!("Downloading {}", rest.trim())));
        }
        if l.starts_with("Downloaded ") || l.starts_with("Built ") {
            downloaded += 1.0;
            return Some((Some(0.05 + 0.8 * (downloaded / total).min(1.0)), String::new()));
        }
        if l.starts_with("Prepared ") {
            return Some((Some(0.88), "Installing".into()));
        }
        if l.starts_with("Installed ") || l.starts_with("Audited ") || l.starts_with("Uninstalled ") {
            return Some((Some(1.0), String::new()));
        }
        None
    })
}

fn models_parser() -> Box<Parser> {
    Box::new(|line: &str| {
        let v: serde_json::Value = serde_json::from_str(line.trim()).ok()?;
        let f = v.get("fraction").and_then(|x| x.as_f64());
        let d = v.get("detail").and_then(|x| x.as_str()).unwrap_or("").to_string();
        Some((f, d))
    })
}

/// The process the setup is waiting on, so closing the setup window can stop it.
pub type Running = Arc<Mutex<Option<u32>>>;

/// Run one step's program; every output line goes to the log and through `parse`.
fn run_step(
    step: &PlannedStep,
    env: &[(String, String)],
    log: &mut Log,
    running: &Running,
    parse: &mut Parser,
    on_line: &mut dyn FnMut(Option<f64>, &str),
) -> Result<(), String> {
    log.line(&format!("$ {} {}", step.program, step.args.join(" ")));
    let mut cmd = Command::new(&step.program);
    cmd.args(&step.args).stdout(Stdio::piped()).stderr(Stdio::piped()).stdin(Stdio::null());
    if !step.cwd.is_empty() {
        cmd.current_dir(&step.cwd);
    }
    for (k, v) in env {
        cmd.env(k, v);
    }
    hide(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| format!("couldn't run {}: {e}", step.program))?;
    *running.lock().unwrap() = Some(child.id());
    let (tx, rx) = mpsc::channel::<String>();
    let mut readers = Vec::new();
    if let Some(out) = child.stdout.take() {
        let tx = tx.clone();
        readers.push(thread::spawn(move || {
            for line in BufReader::new(out).lines().map_while(Result::ok) {
                let _ = tx.send(line);
            }
        }));
    }
    if let Some(err) = child.stderr.take() {
        let tx = tx.clone();
        readers.push(thread::spawn(move || {
            for line in BufReader::new(err).lines().map_while(Result::ok) {
                let _ = tx.send(line);
            }
        }));
    }
    drop(tx);
    let mut tail: Vec<String> = Vec::new();
    for line in rx {
        log.line(&line);
        if !line.trim().is_empty() {
            tail.push(line.trim().to_string());
            if tail.len() > 4 {
                tail.remove(0);
            }
        }
        if let Some((f, detail)) = parse(&line) {
            on_line(f, &detail);
        }
    }
    for r in readers {
        let _ = r.join();
    }
    let status = child.wait().map_err(|e| e.to_string())?;
    *running.lock().unwrap() = None;
    if status.success() {
        Ok(())
    } else {
        let last = tail
            .iter()
            .rev()
            .find_map(|l| {
                // The models step ends with a JSON line that carries the reason.
                serde_json::from_str::<serde_json::Value>(l)
                    .ok()
                    .and_then(|v| v.get("error").and_then(|e| e.as_str()).map(String::from))
                    .or_else(|| (!l.starts_with('{')).then(|| l.clone()))
            })
            .unwrap_or_default();
        Err(last)
    }
}

fn plain_error(step: &str) -> &'static str {
    match step {
        "python" => "Atlas couldn't download Python.",
        "engine" => "Atlas couldn't install its engine.",
        "models" => "Atlas couldn't download its voice and speech models.",
        _ => "Atlas couldn't finish setting up.",
    }
}

/// Install Python, the core's libraries and the models into the runtime folder.
/// Every step can be run again: uv skips what is there, downloads resume.
pub fn run_setup(layout: &Layout, running: &Running, report: &mut dyn FnMut(&Snapshot)) -> Result<Snapshot, Snapshot> {
    let mut snap = Snapshot::new(layout);
    snap.phase = "running".into();
    if let Err(e) = std::fs::create_dir_all(&layout.runtime) {
        snap.phase = "failed".into();
        snap.error = Some(format!("Atlas can't write to {}: {e}", layout.runtime.display()));
        report(&snap);
        return Err(snap);
    }
    if let Err(e) = mark_data_dir(layout) {
        snap.phase = "failed".into();
        snap.error = Some(format!("Atlas can't write to {}: {e}", layout.data_dir.display()));
        report(&snap);
        return Err(snap);
    }
    let mut log = Log::open(&layout.log_path());
    log.line(&format!("--- setup {} (app {})", unix_now(), layout.manifest.version));
    if layout.core_dir.is_none() || !layout.uv.exists() {
        snap.phase = "failed".into();
        snap.error = Some("Some of Atlas's files are missing. Reinstall Atlas.".into());
        report(&snap);
        return Err(snap);
    }
    snap.detail = "Checking this PC".into();
    report(&snap);
    let gpu = has_nvidia_gpu();
    snap.gpu = gpu;
    snap.download_gb = download_gb(gpu);
    snap.free_gb = free_gb(&layout.data_dir);
    log.line(&format!("NVIDIA GPU: {gpu}, free space: {:?} GB", snap.free_gb));
    if let Some(free) = snap.free_gb {
        // Room for the download, plus 1 GB for unpacking.
        if free < snap.download_gb + 1.0 {
            snap.phase = "failed".into();
            snap.error = Some(format!(
                "Not enough free space. Setting up needs about {:.0} GB on the drive with {}, and {:.1} GB is free.\nFree up some space, then try again.",
                snap.download_gb + 1.0,
                layout.data_dir.display(),
                free
            ));
            report(&snap);
            return Err(snap);
        }
    }
    let lock_packages = layout
        .core_dir
        .as_ref()
        .and_then(|c| std::fs::read_to_string(c.join("uv.lock")).ok())
        .map(|s| s.matches("[[package]]").count())
        .unwrap_or(100);

    let mut env = uv_env(layout);
    env.extend(core_env(layout));
    for step in plan(layout, gpu) {
        let first = match step.id {
            "python" => "Getting Python",
            "engine" => "Installing Atlas's engine",
            _ => "Getting the voice and speech models",
        };
        snap.set(step.id, "active", 0.0, first);
        report(&snap);
        let attempts = if step.id == "models" { 1 } else { 2 }; // the model step retries itself
        let mut result = Ok(());
        for attempt in 0..attempts {
            let mut parse: Box<Parser> = match step.id {
                "python" => python_parser(),
                "engine" => engine_parser(lock_packages),
                _ => models_parser(),
            };
            let mut last_f = 0.0f64;
            result = run_step(&step, &env, &mut log, running, &mut *parse, &mut |f, detail| {
                if let Some(f) = f {
                    last_f = last_f.max(f);
                }
                snap.set(step.id, "active", last_f, detail);
                report(&snap);
            });
            if result.is_ok() {
                break;
            }
            log.line(&format!("step {} failed (attempt {}): {:?}", step.id, attempt + 1, result));
            if attempt + 1 < attempts {
                snap.set(step.id, "active", 0.0, "Trying again");
                report(&snap);
                thread::sleep(Duration::from_secs(3));
            }
        }
        if let Err(reason) = result {
            snap.set(step.id, "failed", 0.0, "");
            snap.phase = "failed".into();
            let mut msg = format!("{} Check the internet connection and try again.", plain_error(step.id));
            if !reason.trim().is_empty() {
                msg.push_str(&format!("\n{}", reason.trim()));
            }
            snap.error = Some(msg);
            report(&snap);
            return Err(snap);
        }
        snap.set(step.id, "done", 1.0, "");
        report(&snap);
    }
    let state = SetupState {
        format: SETUP_FORMAT,
        app_version: layout.manifest.version.clone(),
        lock_hash: lock_hash(layout),
        extra: if gpu { "gpu".into() } else { "cpu".into() },
        models_done: true,
    };
    let _ = std::fs::write(layout.state_path(), serde_json::to_string_pretty(&state).unwrap_or_default());
    log.line("setup done");
    Ok(snap)
}

fn unix_now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Wait for our core to answer on the port. `exited` says why the core stopped, if it did.
pub fn wait_for_core(port: u16, timeout: Duration, exited: &mut dyn FnMut() -> Option<String>) -> Result<(), String> {
    let start = Instant::now();
    while start.elapsed() < timeout {
        match probe_port(port) {
            PortState::Ours => return Ok(()),
            PortState::Other => return Err(format!("Port {port} is used by another program.")),
            _ => {}
        }
        if let Some(why) = exited() {
            return Err(format!("the engine stopped right after starting ({why})"));
        }
        thread::sleep(Duration::from_millis(500));
    }
    Err("the engine didn't answer in time".into())
}

// ---------------------------------------------------------------- command line (for testing an install)

/// `Atlas.exe --setup-dry-run [--out FILE]`: what first run would do, without doing it.
/// `Atlas.exe --setup-only [--out FILE]`: run the setup without a window (progress as JSON lines).
/// `Atlas.exe --check-core [--out FILE]`: start the core (voice and clipboard off) on BUDDY_PORT,
///   wait for it to answer, stop it. Refuses a port another program holds; never touches a core already running.
/// Returns the exit code when one of these was asked for.
pub fn cli(args: &[String]) -> Option<i32> {
    let mode = args.iter().find(|a| matches!(a.as_str(), "--setup-dry-run" | "--setup-only" | "--check-core"))?;
    let out_path = args.iter().position(|a| a == "--out").and_then(|i| args.get(i + 1)).map(PathBuf::from);
    let mut out: Box<dyn Write> = match &out_path {
        Some(p) => match std::fs::File::create(p) {
            Ok(f) => Box::new(f),
            Err(_) => return Some(2),
        },
        None => Box::new(std::io::stdout()),
    };
    let layout = detect();
    let code = match mode.as_str() {
        "--setup-dry-run" => {
            let v = dry_run(&layout);
            let _ = writeln!(out, "{}", serde_json::to_string_pretty(&v).unwrap_or_default());
            0
        }
        "--setup-only" => {
            if !layout.installed {
                let _ = writeln!(out, "{}", json!({"error": "not an installed copy (no atlas-install.json)"}));
                return Some(1);
            }
            let running: Running = Arc::new(Mutex::new(None));
            let res = run_setup(&layout, &running, &mut |s| {
                let _ = writeln!(out, "{}", serde_json::to_string(s).unwrap_or_default());
                let _ = out.flush();
            });
            i32::from(res.is_err())
        }
        _ => check_core(&layout, &mut out),
    };
    let _ = out.flush();
    Some(code)
}

fn check_core(layout: &Layout, out: &mut Box<dyn Write>) -> i32 {
    let port = core_port();
    match port_check(port) {
        Err(e) => {
            let _ = writeln!(out, "{}", json!({"ok": false, "port": port, "error": e}));
            return 1;
        }
        Ok(true) => {
            let _ = writeln!(out, "{}", json!({"ok": false, "port": port,
                "error": "a core already runs on this port; not starting another (set BUDDY_PORT)"}));
            return 1;
        }
        Ok(false) => {}
    }
    let mut cmd = match core_command(layout, &["--no-voice", "--no-clipboard"]) {
        Ok(c) => c,
        Err(e) => {
            let _ = writeln!(out, "{}", json!({"ok": false, "error": e}));
            return 1;
        }
    };
    cmd.stdout(Stdio::null()).stderr(Stdio::null());
    let started = Instant::now();
    let mut child = match cmd.spawn() {
        Ok(c) => Some(c),
        Err(e) => {
            let _ = writeln!(out, "{}", json!({"ok": false, "error": e.to_string()}));
            return 1;
        }
    };
    if let Some(c) = &child {
        tie_to_app(c);
    }
    let res = wait_for_core(port, Duration::from_secs(180), &mut || {
        child.as_mut().and_then(|c| c.try_wait().ok().flatten()).map(|st| st.to_string())
    });
    let secs = started.elapsed().as_secs_f64();
    if let Some(c) = child.as_mut() {
        kill_tree(c.id());
        let _ = c.wait();
    }
    let token = layout.data_dir.join("token").exists();
    let _ = writeln!(out, "{}", json!({
        "ok": res.is_ok(), "port": port, "seconds_to_answer": (secs * 10.0).round() / 10.0,
        "token_written": token, "error": res.err(),
    }));
    i32::from(!token)
}

pub fn dry_run(layout: &Layout) -> serde_json::Value {
    let gpu = has_nvidia_gpu();
    let port = core_port();
    let uv_version = if layout.uv.exists() || !layout.installed {
        let mut c = Command::new(&layout.uv);
        c.arg("--version");
        hide(&mut c);
        c.output().ok().map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
    } else {
        None
    };
    let bundled = layout.bundled_models();
    let core_cmd = core_command(layout, &[]).ok().map(|c| {
        json!({
            "program": c.get_program().to_string_lossy(),
            "args": c.get_args().map(|a| a.to_string_lossy().to_string()).collect::<Vec<_>>(),
            "cwd": c.get_current_dir().map(|d| d.display().to_string()),
        })
    });
    let mut env = uv_env(layout);
    env.extend(core_env(layout));
    json!({
        "installed": layout.installed,
        "product": layout.product(),
        "manifest": layout.manifest,
        "app_dir": layout.app_dir,
        "core_dir": layout.core_dir,
        "core_files_ok": layout.core_dir.as_ref().map(|c| c.join("buddy").join("__main__.py").exists() && c.join("uv.lock").exists()),
        "uv": layout.uv,
        "uv_present": layout.uv.exists(),
        "uv_version": uv_version,
        "data_dir": layout.data_dir,
        "runtime": layout.runtime,
        "models_dir": layout.models(),
        "hf_home": layout.hf_home(),
        "bundled_models": {
            "silero_vad": bundled.join("silero_vad.onnx").exists(),
            "wake_word": bundled.join("sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01").join("tokens.txt").exists(),
        },
        "web_app": layout.app_dir.join("apps").join("island").join("dist").join("phone.html").exists(),
        "port": port,
        "port_state": probe_port(port),
        "gpu": gpu,
        "extra": if gpu { "gpu" } else { "cpu" },
        "whisper_model": layout.whisper_model(gpu),
        "setup_needed": setup_reasons(layout),
        "steps": plan(layout, gpu),
        "env": env.into_iter().collect::<std::collections::BTreeMap<_, _>>(),
        "core_command": core_cmd,
        "autostart_name": layout.autostart_name(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn health_reply_is_classified() {
        let ok = "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{\"ok\":true,\"app\":\"buddy\",\"version\":\"0.1\"}";
        assert_eq!(classify_health(ok), PortState::Ours);
        assert_eq!(classify_health("HTTP/1.1 200 OK\r\n\r\n{\"app\": \"atlas\"}"), PortState::Ours);
        assert_eq!(classify_health("HTTP/1.1 404 Not Found\r\n\r\nnope"), PortState::Other);
        assert_eq!(classify_health("SSH-2.0-OpenSSH"), PortState::Other);
    }

    #[test]
    fn engine_progress_moves_forward() {
        let mut p = engine_parser(10);
        assert_eq!(p("Resolved 10 packages in 3ms").unwrap().0, Some(0.03));
        assert!(p("Downloading numpy (15.1MiB)").unwrap().1.contains("numpy"));
        let a = p(" Downloaded numpy").unwrap().0.unwrap();
        let b = p(" Downloaded av").unwrap().0.unwrap();
        assert!(b > a && b < 0.88);
        assert_eq!(p("Installed 10 packages in 2s").unwrap().0, Some(1.0));
        assert!(p("warning: something").is_none());
    }

    #[test]
    fn models_progress_reads_json_lines() {
        let mut p = models_parser();
        let (f, d) = p("{\"fraction\": 0.5, \"detail\": \"Speech model: 1 of 2 MB\"}").unwrap();
        assert_eq!(f, Some(0.5));
        assert!(d.starts_with("Speech model"));
        assert!(p("not json").is_none());
    }

    #[test]
    fn snapshot_overall_adds_up() {
        let layout = Layout {
            installed: true,
            app_dir: PathBuf::from("x"),
            core_dir: None,
            uv: PathBuf::from("uv"),
            data_dir: PathBuf::from("d"),
            runtime: PathBuf::from("d/runtime"),
            manifest: Manifest::default(),
        };
        let mut s = Snapshot::new(&layout);
        s.set("python", "done", 1.0, "");
        assert!((s.overall - 0.08).abs() < 1e-9);
        s.set("engine", "active", 0.5, "Installing");
        assert!((s.overall - 0.33).abs() < 1e-9);
        assert_eq!(s.detail, "Installing");
        s.set("engine", "done", 1.0, "");
        s.set("models", "done", 1.0, "");
        s.set("start", "done", 1.0, "");
        assert!((s.overall - 1.0).abs() < 1e-9);
    }

    #[test]
    fn plan_uses_gpu_extra_only_with_a_gpu() {
        let layout = Layout {
            installed: true,
            app_dir: PathBuf::from("app"),
            core_dir: Some(PathBuf::from("app/core")),
            uv: PathBuf::from("app/bin/uv.exe"),
            data_dir: PathBuf::from("d"),
            runtime: PathBuf::from("d/runtime"),
            manifest: Manifest::default(),
        };
        let cpu = plan(&layout, false);
        assert!(!cpu[1].args.contains(&"gpu".to_string()));
        assert!(cpu[2].args.contains(&"small".to_string()));
        let gpu = plan(&layout, true);
        assert!(gpu[1].args.ends_with(&["--extra".to_string(), "gpu".to_string()]));
        assert!(gpu[2].args.contains(&"large-v3-turbo".to_string()));
        assert_eq!(cpu[1].args[..3], ["sync", "--frozen", "--no-dev"]);
    }

    #[test]
    fn the_installed_copy_never_shares_the_dev_data_folder_or_port() {
        // The dev copy's database lives in %LOCALAPPDATA%\AtlasDev on 47600: an installed Atlas on the same PC
        // must neither use nor (on uninstall) delete it, and must not attach to the dev core.
        assert_ne!(default_data_dir(true), default_data_dir(false));
        assert!(default_data_dir(false).ends_with(DATA_FOLDER));
        assert!(default_data_dir(true).ends_with(INSTALLED_DATA_FOLDER));
        // Not the per-user install folder (%LOCALAPPDATA%\Atlas) either, nor the dev copy's old one.
        assert!(!INSTALLED_DATA_FOLDER.eq_ignore_ascii_case(INSTALL_FOLDER));
        assert!(!DATA_FOLDER.eq_ignore_ascii_case(INSTALL_FOLDER));
        assert_eq!(INSTALL_FOLDER, "Atlas");
        assert!(!DATA_FOLDER.eq_ignore_ascii_case(LEGACY_DATA_FOLDER));
        assert!(!INSTALLED_DATA_FOLDER.eq_ignore_ascii_case(LEGACY_DATA_FOLDER));
        assert_ne!(default_port(true), default_port(false));
        assert_eq!(default_port(false), 47600);
    }

    #[test]
    fn only_an_exe_next_to_the_marker_and_not_the_dev_exe_is_installed() {
        let dir = std::env::temp_dir().join(format!("atlas-installed-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert!(!installed_exe(&dir.join("Atlas.exe")));
        std::fs::write(dir.join(MARKER), "{}").unwrap();
        assert!(installed_exe(&dir.join("Atlas.exe")));
        assert!(!installed_exe(&dir.join("buddy-island.exe")));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_installed_data_folder_gets_the_uninstallers_marker() {
        let dir = std::env::temp_dir().join(format!("atlas-data-test-{}", std::process::id()));
        let mut layout = Layout {
            installed: false,
            app_dir: PathBuf::from("app"),
            core_dir: None,
            uv: PathBuf::from("uv"),
            data_dir: dir.clone(),
            runtime: dir.join("runtime"),
            manifest: Manifest::default(),
        };
        mark_data_dir(&layout).unwrap();
        assert!(!dir.join(DATA_MARKER).exists()); // the dev folder is never marked
        layout.installed = true;
        mark_data_dir(&layout).unwrap();
        assert!(dir.join(DATA_MARKER).exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn download_size_matches_what_was_measured() {
        assert!(download_gb(true) >= 4.8 && download_gb(false) >= 1.5);
        assert!(free_gb(&std::env::temp_dir()).map_or(true, |g| g > 0.0));
    }
}
